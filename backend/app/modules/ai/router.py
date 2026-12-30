"""AI 模块路由: 文档索引/RAG检索/AI模拟答辩/进度分析/SSE流式问答(roadmap 六十五章)."""
import asyncio
import json
import logging
from datetime import datetime
from functools import partial
from uuid import UUID

from fastapi import APIRouter, BackgroundTasks, Depends, Query, Request, UploadFile
from fastapi.responses import Response, StreamingResponse
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from app.ai.defense.oral import oral_question
from app.ai.defense.service import DefenseService
from app.ai.progress.service import ProgressAnalysisService
from app.ai.rag.index_diagnostics import public_index_error
from app.ai.rag.practice_sources import practice_states, practice_upload_filter
from app.ai.rag.rag_service import RAGService
from app.ai.rag.retriever import HybridRetriever
from app.ai.runtime_config import resolve_ai_config
from app.ai.speech import SpeechFactory
from app.core.config import settings
from app.core.exceptions import BusinessException, PermissionDeniedException, ResourceNotFoundException
from app.core.permissions import (
    CurrentUser,
    PermissionService,
    get_current_user,
    require_admin,
    require_student,
    require_teacher_or_admin,
)
from app.core.response import ResponseUtil
from app.db.redis import RedisKeys, redis_client
from app.db.session import get_db
from app.models.ai import AIConversation, AIDefenseSession, AIDefenseTurn, AIDocument, AIDocumentChunk, AIMessage
from app.models.enums import AIDocumentType
from app.modules.ai.layout_check import DOCUMENT_SCOPES, LayoutRequest, check_layout
from app.modules.stages.catalog import REPORT_STAGES
from app.modules.stages.engine import FIELD_LABELS_CN, StageEngine
from app.modules.stages.revisions import FOLLOWUP_PROMPT, revision_for
from app.shared.storage import pathlib_suffix, read_upload
from app.shared.upload_policy import (
    MAX_RECORDING_MB,
    MAX_RECORDING_SECONDS,
    RECORDING_SAMPLE_RATE,
    ensure_daily_quota,
    max_upload_size_mb,
)
from app.tasks.practice_reports import notify_pending_report

logger = logging.getLogger("app.ai.router")

router = APIRouter(prefix="/ai", tags=["AI"])

STATUS_CN = {"WAITING": "待处理", "PROCESSING": "处理中", "SUCCESS": "已完成", "PARTIAL": "向量待补建", "FAILED": "失败"}


def _check_ai_rate(user: CurrentUser, db: Session, *, bucket: str = "") -> None:
    """AI 总开关 + 每分钟限流, 阈值均来自系统配置(roadmap 七十七/八十五章).

    D41: 计数与过期时间放进同一事务型 pipeline 原子提交(SET NX EX 打底 + INCR),
    进程在两步之间崩溃不再留下没有 TTL 的裸 key(否则该用户永久 42901);
    Redis 任何异常都降级放行并记 warning, 不让缓存故障把 AI 打成全站 500。

    计数初值必须是 0: INCR 之后第一次请求才等于 1。若初值写 1, 每个窗口都多算一次,
    "每分钟限 N 次"实际只放行 N-1 次(上限填 1 时第一个请求即 429) —— 阈值就不再按填写值生效。
    """
    from app.shared.sysconfig import get_all

    cfg = get_all(db)
    if cfg.get("ai_defense_enabled") != "true":
        raise BusinessException("AI 功能已由管理员暂时关闭", 40300)
    try:
        limit = int(cfg.get("ai_rate_limit_per_minute") or settings.ai_rate_limit_per_minute)
    except (TypeError, ValueError):
        limit = settings.ai_rate_limit_per_minute
    key = RedisKeys.RATE_AI.format(user_id=user.id)
    if bucket:
        key += ":" + bucket  # 转写、合成、现场对话互不消耗对方额度。
    try:
        pipe = redis_client.pipeline(transaction=True)
        pipe.set(key, 0, nx=True, ex=60)  # 仅首次请求生效: 原子建立计数与 60s 过期
        pipe.incr(key)
        pipe.ttl(key)
        _, current, ttl = pipe.execute()
        current = int(current)
    except Exception as exc:  # noqa: BLE001 — Redis 故障只降级限流, 不阻断 AI 功能
        logger.warning("AI 限流计数失败, 本次放行: %s", exc)
        return
    if current > limit:
        raise BusinessException(f"AI 接口调用过于频繁(每分钟限 {limit} 次)", 42901,
                                headers={"Retry-After": str(max(1, ttl) if ttl >= 0 else 60)})


# ---------- 文档索引 ----------

@router.get("/documents")
def list_documents(page: int = Query(1, ge=1), size: int = Query(20, ge=1, le=100),
                   user: CurrentUser = Depends(require_student), db: Session = Depends(get_db)):
    """学生知识库文档列表(D50): 依赖只注入一次, 分页下推到 SQL, size 上限 100."""
    from sqlalchemy.orm import defer

    from app.models.system import SysFile
    from app.shared.query import paginate

    ids, total = paginate(db, select(AIDocument.id).order_by(AIDocument.id.desc()),
                          filters=[AIDocument.student_id == user.profile_id, AIDocument.scope == "STUDENT"],
                          page=page, size=size)
    if not ids:
        return ResponseUtil.page([], total, page, size)
    practice_upload = practice_upload_filter(user.id, AIDocument.cycle_id)
    rows = db.execute(
        select(AIDocument, SysFile.size, practice_upload).options(defer(AIDocument.content_text))
        .outerjoin(SysFile, AIDocument.file_id == SysFile.id)
        .where(AIDocument.id.in_(ids), AIDocument.student_id == user.profile_id, AIDocument.scope == "STUDENT")
        .order_by(AIDocument.id.desc())
    ).all()
    states = practice_states(db, user.profile_id, ids)
    items = [{
        "practice_eligible": states.get(d.id) == "READY", "practice_state": states.get(d.id),
        "practice_upload": bool(uploaded),
        "layout_available": bool(d.file_id and d.document_type in DOCUMENT_SCOPES and d.id in states),
        "id": d.id, "document_name": d.document_name, "document_type": d.document_type,
        "index_status": d.index_status, "status_cn": STATUS_CN.get(d.index_status, d.index_status),
        "index_retry_at": d.index_retry_at.isoformat() if d.index_status in ("FAILED", "PARTIAL") and d.index_retry_at else None,
        "chunk_count": d.chunk_count, "version": d.version, "error_message": public_index_error(d.error_message),
        "file_size": file_size, "file_id": d.file_id,
        "indexed_at": d.indexed_at.isoformat() if d.indexed_at and d.index_status == "SUCCESS" else None,
        "created_at": d.created_at.isoformat() if d.created_at else None,
    } for d, file_size, uploaded in rows]
    return ResponseUtil.page(items, total, page, size)


@router.get("/documents/{doc_id}/chunks")
def list_document_chunks(
    doc_id: int,
    page: int = Query(1, ge=1),
    size: int = Query(20, ge=1, le=100),
    keyword: str | None = None,
    user: CurrentUser = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """查看已索引知识库文档的切片(Chunk)明细(严格按角色与学生归属隔离)."""
    from app.shared.query import paginate

    doc = db.get(AIDocument, doc_id)
    if doc is None or (doc.scope, doc.student_id is None) not in {("GLOBAL", True), ("STUDENT", False)}:
        raise ResourceNotFoundException("文档不存在或无权访问")
    if user.role == "STUDENT":
        if doc.scope == "STUDENT" and doc.student_id != user.profile_id:
            raise ResourceNotFoundException("文档不存在或无权访问")
    elif user.role == "TEACHER":
        if doc.scope != "GLOBAL":
            raise ResourceNotFoundException("文档不存在或无权访问")
    elif user.role != "ADMIN":
        raise PermissionDeniedException("无权查看文档切片")

    rows, total = paginate(
        db,
        select(AIDocumentChunk).order_by(AIDocumentChunk.chunk_index.asc(), AIDocumentChunk.id.asc()),
        filters=[AIDocumentChunk.document_id == doc.id, AIDocumentChunk.student_id == doc.student_id,
                 AIDocumentChunk.scope == doc.scope, AIDocumentChunk.document_type == doc.document_type],
        page=page,
        size=size,
        keyword=keyword,
        keyword_fields=(AIDocumentChunk.content, AIDocumentChunk.section_title),
    )
    items = [
        {
            "id": c.id,
            "chunk_index": c.chunk_index,
            "section_title": c.section_title,
            "content": c.content,
            "token_count": c.token_count,
            "vector_indexed": bool(c.vector_key or c.embedding),
            "created_at": c.created_at.isoformat() if c.created_at else None,
        }
        for c in rows
    ]
    return ResponseUtil.success({
        "document": {
            "id": doc.id,
            "document_name": doc.document_name,
            "document_type": doc.document_type,
            "index_status": doc.index_status,
            "status_cn": STATUS_CN.get(doc.index_status, doc.index_status),
            "chunk_count": doc.chunk_count,
        },
        "items": items,
        "total": total,
        "page": page,
        "page_size": size,
    })


@router.post("/layout/check")
def layout_check(body: LayoutRequest, user: CurrentUser = Depends(require_student), db: Session = Depends(get_db)):
    """本地解析无需开启 AI 供应商，不改变报告、审核或材料状态。"""
    return ResponseUtil.success(check_layout(db, body, user))


@router.get("/rag/config")
def rag_config(_: CurrentUser = Depends(require_student)):
    """学生端知识准备页展示的检索配置(只读, 与 RAGService 实际行为一致)."""
    return ResponseUtil.success({
        "personal_scope": ["论文", "源代码（ZIP）", "毕业设计", "说明文档", "开题报告", "中期报告", "终期报告"],
        "global_scope": ["答辩规范", "专业知识文档"],
        "default_top_k": 6,
        "retrieval": "关键词、语义向量与意图扩展分别召回，再融合排序。向量不可用时保留关键词检索。",
        "query_rewrite": "多轮对话自动重写为独立问题",
    })


class StagePrecheckRequest(BaseModel):
    file_id: int | None = Field(default=None, gt=0)
    report_id: int | None = Field(default=None, gt=0)
    version: int | None = Field(default=None, ge=0)
    stage: str = Field(pattern="^(opening|midterm|final)$")
    content: dict[str, str] | None = None


# 预审与正式提交共用可见字段、必填项和学生当前学年的取数逻辑。
_PRECHECK_LABELS = {
    **FIELD_LABELS_CN,
    "title": "课题名称",
    "topic_source": "课题来源",
    "topic_category": "课题类型",
    "research_background": "研究（设计）的目的",
    "literature_review": "文献综述（或设计资料的准备情况）",
    "technical_route": "研究思路",
    "expected_results": "预期成果",
    "schedule_plan": "时间安排（进度安排）",
    "progress_description": "总体进度说明",
    "remaining_content": "剩余工作",
    "existing_problems": "存在问题",
    "next_plan": "下一步计划",
    "innovation": "创新点",
}
_FIELD_TIPS = {
    "title": "在课题名称中写清研究对象和拟解决的问题。",
    "research_background": "写出目前的具体困难，并说明本研究预期改善什么。",
    "research_method": "把每种研究方法对应到要回答的问题和验证步骤。",
    "research_content": "按研究任务分段，分别列出输入、方法与预期产出。",
    "schedule_plan": "给每个阶段补上起止时间和可检查的交付物。",
    "progress_description": "对照原定计划说明当前进度，列出偏差及原因。",
    "completed_content": "列出已完成的任务，并附上测试记录、图表或版本号等依据。",
    "next_plan": "按优先级写出下一步任务、预计完成时间和验收方式。",
    "summary": "对照研究目标概括实际完成的工作与尚存的局限。",
    "technical_solution": "说明关键技术的选型依据和实现过程。",
    "test_result": "列出测试条件、实际结果及其与预期指标的差异。",
}


def _local_precheck(stage: str, content: dict[str, str]) -> dict:
    cfg = REPORT_STAGES[stage]
    stage_cn = cfg.label
    missing: list[str] = []
    tips: list[str] = []
    filled_required = 0
    total_required = len(cfg.required_fields)
    total_chars = 0

    for key in cfg.fields:
        label = _PRECHECK_LABELS[key]
        req = key in cfg.required_fields
        val = str(content.get(key) or "").strip()
        total_chars += len(val)
        if req and not val:
            missing.append(f"必填项「{label}」尚未填写")
            if key in _FIELD_TIPS:
                tips.append(_FIELD_TIPS[key])
        elif req and len(val) < 20 and key != "title":
            suggestion = _FIELD_TIPS.get(key, "建议补充具体论据或细节。")
            tips.append(f"「{label}」目前有 {len(val)} 个字符。{suggestion}")
        if req and val:
            filled_required += 1

    coverage = round(filled_required / total_required * 100) if total_required else None
    if not tips:
        tips.append("请核对专业术语和各栏之间的逻辑衔接。")
    summary = (
        f"{stage_cn}共 {total_chars} 个字符，"
        + (f"还有 {len(missing)} 个必填项待补充。" if missing else "必填项已全部填写。")
    )
    return {
        "stage": stage,
        "stage_cn": stage_cn,
        "score": coverage,
        "level": "必填项填写率",
        "reviews": [],
        "source_notes": [{"label": "填写率与缺项", "source": f"{stage_cn} · 当前表单和提交必填项",
                          "detail": f"必填项已填写 {filled_required} / {total_required}。字符数按各栏去除首尾空白后相加。"}],
        "summary": summary,
        "missing_sections": missing,
        "format_issues": [],
        "actionable_tips": tips[:5],
        "degraded": True,
        "note": "仅作提交前辅助参考，不会阻断正式提交。",
    }


@router.post("/precheck")
def precheck_stage_report(
    body: StagePrecheckRequest,
    user: CurrentUser = Depends(require_student),
    db: Session = Depends(get_db),
):
    """学生提交阶段报告前的 AI 规范预审(纯辅助建议, AI 未配置时自动降级为本地完整性预检)."""
    import time

    from app.ai.document.standards import read_standard
    from app.ai.llm.factory import AIServiceUnavailable, LLMFactory, extract_json
    from app.ai.prompts import resolve_system_prompt
    from app.ai.review_evidence import REVIEW_CONTRACT, layout_issues, review_points
    from app.core.exceptions import ConflictException, FileException
    from app.models.ai import AIUsageLog

    _check_ai_rate(user, db, bucket="precheck")
    cfg = REPORT_STAGES[body.stage]
    engine = StageEngine(cfg)
    rep, draft_key = engine.review_input(db, user.profile_id)
    if ((body.report_id is not None and (rep is None or rep.id != body.report_id))
            or (body.version is not None and (rep is None or rep.current_version != body.version))
            or (body.file_id is not None and (rep is None or rep.file_id != body.file_id))):
        raise BusinessException("材料版本已变化，请重新打开当前阶段材料", 40900)
    # 仅省略 content 才读取已保存草稿，编辑中清空表单不能带回旧内容。
    is_file = bool(rep and rep.file_id)
    if is_file:
        content = {"file_text": (rep.file_text or "").strip()}
    elif body.content is None:
        content = {k: (getattr(rep, k, None) or "").strip() for k in cfg.fields}
    else:
        content = {k: body.content.get(k, "").strip() for k in cfg.fields}

    standard = read_standard(db, body.stage) if is_file else None
    if is_file:
        length = len(content["file_text"])
        local_result = {
            "stage": body.stage, "stage_cn": cfg.label, "degraded": True, "score": None, "level": "请核对原件",
            "summary": f"已提取 {length} 个字符，请对照原件检查排版、图表和签字。",
            "missing_sections": [], "format_issues": [], "actionable_tips": [], "reviews": [],
            "source_notes": [{"label": "正文提取", "source": f"{cfg.label} · 当前上传原件",
                              "detail": "按当前文件提取的可读正文统计，未识别的文字和图表不作缺失判断。"}],
            "layout_note": "学校尚未启用该材料的排版规范，不作合规判断。",
            "note": "本次未使用模型，预审不影响送审。",
        }
        if standard:
            try:
                measured = check_layout(db, LayoutRequest(source=body.stage, file_id=rep.file_id), user)
                issues, notes = layout_issues(measured)
                local_result["format_issues"] = issues
                local_result["source_notes"].extend(notes)
                local_result["layout_note"] = "这里只列出可以确认的差异。请打开排版分析核对全部条款和实测位置。"
                local_result["source_notes"].append({"label": "排版检查", "source": standard.source,
                                                     "detail": f"{standard.version} · {measured['file_name']}"})
            except FileException:
                # 排版解析失败不得把未验证的附件文字交给模型或阻断业务提交流程。
                local_result.update(summary="暂时无法核对当前原件，请重新打开文件确认。",
                                    layout_note="未作排版判断。", source_notes=[])
                return ResponseUtil.success(local_result)
        if not length:
            local_result["summary"] = "未提取到正文，请直接预览原件。"
            return ResponseUtil.success(local_result)
    else:
        local_result = _local_precheck(body.stage, content)
    revision = revision_for(db, cfg, rep, content=content) if rep and rep.status in (
        "REJECTED", "RESUBMIT_REQUIRED", "DRAFT",
    ) else None
    if revision:
        local_result["revision"] = revision.public()
        local_result["followups"] = []
    if not any(v for k, v in content.items() if k not in ("title", "topic_source", "topic_category")):
        local_result["note"] = "当前草稿正文为空，请先填写正文后再运行 AI 预审。"
        return ResponseUtil.success(local_result)

    facts = {
        "材料": cfg.label,
        "必填栏目": [] if is_file else [_PRECHECK_LABELS[k] for k in cfg.required_fields],
        "草稿": {_PRECHECK_LABELS[k]: v[:12000 if is_file else 1500] for k, v in content.items()},
    }
    if revision:
        facts["退回复查"] = revision.prompt(_PRECHECK_LABELS)
    prompt = json.dumps(facts, ensure_ascii=False)
    started = time.monotonic()
    try:
        llm = LLMFactory.get(db)
        if getattr(llm, "name", None) == "mock":
            if not is_file:
                local_result["note"] = "当前为离线演示模式，仅检查栏目完整性和字数。"
            return ResponseUtil.success(local_result)
        sys_prompt = resolve_system_prompt(db, "STAGE_PRECHECK") + "\n" + REVIEW_CONTRACT
        if is_file:
            sys_prompt += "\n仅核对上传原件的文字摘录，不按旧表单栏目检查必填项。未提取到的图表及文字不能断言缺失。"
        if revision:
            from app.ai.prompts import untrusted_note

            sys_prompt += "\n" + untrusted_note() + "\n" + FOLLOWUP_PROMPT
        raw = llm.complete(system=sys_prompt, user=prompt, temperature=0.2)
        latency_ms = int((time.monotonic() - started) * 1000)
        try:
            db.add(AIUsageLog(
                user_id=user.id, scene="STAGE_PRECHECK",
                model=str(getattr(llm, "name", getattr(llm, "model", "unknown")))[:64],
                input_tokens=len(prompt), output_tokens=len(raw or ""), latency_ms=latency_ms,
            ))
            db.commit()
        except Exception as exc:  # noqa: BLE001 — 用量日志失败不阻断预审
            db.rollback()
            logger.warning("预审用量记录写入失败: %s", type(exc).__name__)
        parsed = extract_json(raw or "")
        if not isinstance(parsed, dict):
            raise ValueError("预审输出不是结构化结果")
        verified = review_points(parsed, facts["草稿"])
        if revision:
            local_result["followups"] = revision.followups(parsed.get("followups"))
        if not verified and not local_result.get("followups"):
            raise ValueError("预审未找到可核对的建议")
        local_result.update(reviews=verified, degraded=False, note="建议依据当前材料的原句生成，不作评分，不影响送审。")
    except AIServiceUnavailable:
        if not is_file:
            local_result["note"] = "当前未配置会话模型，仅核对必填项与字符数，不影响提交。"
    except Exception as exc:  # noqa: BLE001
        # 模型解析异常可能包含学生草稿或供应商响应原文。
        logger.warning("提交前 AI 规范预审降级: %s", type(exc).__name__)
        local_result["note"] = "未取得有原文依据的建议，仅显示可核对的检查结果，不影响提交。"

    db.expire_all()
    _, current_key = engine.review_input(db, user.profile_id)
    if draft_key != current_key or (is_file and read_standard(db, body.stage) != standard):
        raise ConflictException("预审期间报告或学校规范已变化，请重新打开后核对")
    return ResponseUtil.success(local_result)


@router.post("/documents/{document_id}/index")
def index_document(document_id: int, user: CurrentUser = Depends(require_student), db: Session = Depends(get_db)):
    _check_ai_rate(user, db)
    doc = db.get(AIDocument, document_id)
    if doc is None or (user.role == "STUDENT" and (doc.student_id != user.profile_id or doc.scope != "STUDENT")):
        raise BusinessException("文档不存在")
    from app.tasks.dispatcher import dispatch_index_task

    # Record explicit rebuild requests before publishing: an unavailable broker
    # leaves committed work discoverable by the scheduler.
    if doc.index_status != "PROCESSING":
        doc.index_status = "WAITING"
        doc.index_retry_at = None
        doc.index_attempts = 0
        doc.error_message = None
        db.commit()
    try:
        result = dispatch_index_task(document_id)
    except ValueError as exc:
        raise BusinessException(str(exc)) from exc
    if result is None:  # 已进入 Celery 队列
        return ResponseUtil.success({"document_id": document_id, "status": "PROCESSING",
                                     "message": "已提交后台索引任务"}, message="索引任务已提交")
    return ResponseUtil.success(result)


@router.get("/documents/{document_id}/status")
def document_status(document_id: int, user: CurrentUser = Depends(require_student), db: Session = Depends(get_db)):
    doc = db.get(AIDocument, document_id)
    if doc is None or (user.role == "STUDENT" and (doc.student_id != user.profile_id or doc.scope != "STUDENT")):
        raise BusinessException("文档不存在")
    return ResponseUtil.success({"id": doc.id, "index_status": doc.index_status,
                                 "status_cn": STATUS_CN.get(doc.index_status, doc.index_status),
                                 "index_retry_at": doc.index_retry_at.isoformat() if doc.index_status in ("FAILED", "PARTIAL") and doc.index_retry_at else None,
                                 "chunk_count": doc.chunk_count, "error_message": public_index_error(doc.error_message)})


@router.delete("/documents/{document_id}")
def delete_document(document_id: int, user: CurrentUser = Depends(require_student), db: Session = Depends(get_db)):
    """删除学生本人知识库文档, 同步清理 PostgreSQL 分块与 RediSearch 向量索引(不影响正式毕业材料)."""
    from sqlalchemy import delete as sql_delete

    from app.ai.rag.vector_projection import apply_projection, record_projection
    from app.models.ai import AIDocumentChunk
    from app.models.system import SysFile

    doc = db.execute(
        select(AIDocument).where(AIDocument.id == document_id).with_for_update()
    ).scalar_one_or_none()
    if doc is None or doc.scope != "STUDENT" or doc.student_id != user.profile_id:
        raise BusinessException("文档不存在")
    if doc.index_status == "PROCESSING":
        raise BusinessException("该文档正在建立索引中，请稍后再删除", 40900)

    chunk_ids = list(db.scalars(select(AIDocumentChunk.id).where(AIDocumentChunk.document_id == doc.id)))
    job_id = None
    if chunk_ids:
        db.execute(sql_delete(AIDocumentChunk).where(AIDocumentChunk.document_id == doc.id))
        job_id = record_projection(db, doc.id, chunk_ids)

    file_id = doc.file_id
    db.delete(doc)
    db.flush()

    # 仅解除纯练习上传文件的业务归属以便后续 GC 回收, 绝不触碰正式提交的毕业材料文件
    if file_id is not None:
        sf = db.get(SysFile, file_id)
        if sf is not None and sf.business_type == "AI_PRACTICE":
            still_used = db.scalar(select(AIDocument.id).where(AIDocument.file_id == file_id).limit(1))
            if still_used is None:
                sf.business_type = None
                sf.business_id = None

    db.commit()
    if job_id is not None:
        try:
            apply_projection(db, job_id)
        except Exception as exc:  # noqa: BLE001 — Redis 不可用时保留持久投影任务待后台重试
            logger.warning("删除文档 %d 后立即清理 RediSearch 向量失败(已留后台重试): %s", document_id, exc)
    return ResponseUtil.success({"document_id": document_id, "deleted_chunks": len(chunk_ids)},
                                message="已删除知识库文档")


@router.post("/documents/index-reports")
def index_stage_reports(user: CurrentUser = Depends(require_student), db: Session = Depends(get_db)):
    """同步本期已通过的开题、中期与终期报告原件，兼容历史表单正文。"""
    _check_ai_rate(user, db)
    rag = RAGService(db)
    result = rag.index_stage_reports(user.profile_id)
    failed = len(result["failed_document_ids"])
    message = f"已同步 {result['indexed']} 份材料"
    if result.get("queued_document_ids"):
        message += f"，{len(result['queued_document_ids'])} 份已提交后台索引"
    if result.get("partial_document_ids"):
        message += f"，{len(result['partial_document_ids'])} 份向量等待后台补建"
    if failed:
        message += f"，{failed} 份索引失败，请查看文档状态后重试"
    return ResponseUtil.success(result, message=message)


# ---------- RAG 检索测试 ----------

class RAGQueryRequest(BaseModel):
    query: str = Field(min_length=2, max_length=500)
    # D50: 文档类型枚举强校验, 非法值在入口即 422, 不再有机会拼进 RediSearch TAG 表达式
    document_types: list[AIDocumentType] | None = None
    top_k: int = Field(default=6, ge=1, le=20)


@router.post("/rag/query")
def rag_query(body: RAGQueryRequest, user: CurrentUser = Depends(require_student), db: Session = Depends(get_db)):
    _check_ai_rate(user, db)
    rag = HybridRetriever(db, current_only=True)
    doc_types = [t.value for t in body.document_types] if body.document_types is not None else None
    chunks = rag.retrieve(body.query, user.profile_id, doc_types, top_k=body.top_k)
    return ResponseUtil.success({
        "query": body.query, **rag.details,
        "chunks": [{"chunk_id": c.chunk_id, "document_id": c.document_id, "document_type": c.document_type,
                    "section": c.section_title, "content": c.content, "score": c.score, "source": c.source,
                    "stage": c.stage, "rerank_score": c.rerank_score, **c.extra}
                   for c in chunks],
    })


class ChatRequest(BaseModel):
    query: str = Field(min_length=2, max_length=2000)
    history: list[dict] | None = Field(default=None, max_length=20, description='[{"role":"user","content":"..."}]')
    # None = 跟随系统配置 agent_enabled; True/False 显式覆盖(灰度/排障用)
    agent: bool | None = Field(default=None, description="是否使用多步 Agent 问答")
    conversation_id: int | None = Field(default=None, ge=1, description="持久化会话 ID(可选)")
    persist: bool = Field(default=False, description="未传 conversation_id 时是否自动创建持久化会话")


class ConversationCreateRequest(BaseModel):
    title: str | None = Field(default=None, max_length=120)
    type: str = Field(default="QA", max_length=32)


class ConversationRenameRequest(BaseModel):
    title: str = Field(min_length=1, max_length=120)


def _conv_item(db: Session, conv: AIConversation) -> dict:
    msg_count = db.scalar(
        select(func.count(AIMessage.id)).where(AIMessage.conversation_id == conv.id)
    ) or 0
    return {
        "id": conv.id,
        "title": conv.title or "新对话",
        "type": conv.type,
        "message_count": msg_count,
        "created_at": conv.created_at.isoformat() if conv.created_at else None,
        "updated_at": conv.updated_at.isoformat() if conv.updated_at else None,
    }


def _own_conversation_or_404(db: Session, conv_id: int, user: CurrentUser) -> AIConversation:
    conv = db.get(AIConversation, conv_id)
    if conv is None or conv.user_id != user.id:
        raise ResourceNotFoundException("会话不存在或无权访问")
    return conv


def _safe_json_loads(raw: str | None, fallback):
    if not raw:
        return fallback
    try:
        return json.loads(raw)
    except (TypeError, ValueError):
        return fallback


def _open_or_create_conversation(
    db: Session, user: CurrentUser, conversation_id: int | None, query: str, conv_type: str = "QA"
) -> AIConversation:
    now_ts = datetime.now()
    if conversation_id is not None:
        conv = _own_conversation_or_404(db, conversation_id, user)
        if not conv.title or conv.title == "新对话":
            conv.title = query.strip()[:28] or "新对话"
        conv.updated_at = now_ts
        db.flush()
        return conv
    conv = AIConversation(
        user_id=user.id,
        student_id=user.profile_id if user.role == "STUDENT" else None,
        type=conv_type,
        title=query.strip()[:28] or "新对话",
    )
    conv.created_at = now_ts
    conv.updated_at = now_ts
    db.add(conv)
    db.flush()
    return conv


def _persist_stream_events(
    local_db: Session,
    user: CurrentUser,
    query: str,
    conversation_id: int | None,
    persist: bool,
    conv_type: str,
    events_iter,
):
    """流式输出透明持久化包装: 开启持久化时先落 USER 消息并发送 conversation 事件, 结束后落 ASSISTANT 完整消息."""
    should_persist = bool(persist or conversation_id is not None)
    conv: AIConversation | None = None
    if should_persist:
        try:
            conv = _open_or_create_conversation(local_db, user, conversation_id, query, conv_type=conv_type)
            local_db.add(AIMessage(
                conversation_id=conv.id,
                role="USER",
                content=query,
                created_at=datetime.now(),
            ))
            local_db.commit()
            yield f"event: conversation\ndata: {json.dumps({'id': conv.id, 'title': conv.title}, ensure_ascii=False)}\n\n"
        except Exception as exc:  # noqa: BLE001 — 持久化异常不阻断流式回答
            logger.warning("会话初始化持久化跳过: %s", exc)
            local_db.rollback()
            conv = None

    chunks: list[str] = []
    steps: list[dict] = []
    sources: list[dict] = []
    citations: dict | None = None
    specialist_label: str | None = None
    degraded = False

    try:
        for event in events_iter:
            ename = event.get("event")
            edata = event.get("data")
            if ename == "delta":
                chunks.append(edata if isinstance(edata, str) else str((edata or {}).get("content", "")))
            elif ename == "step" and isinstance(edata, dict):
                steps.append(edata)
            elif ename == "meta" and isinstance(edata, dict):
                if isinstance(edata.get("sources"), list):
                    sources = edata["sources"]
                if edata.get("specialist_label"):
                    specialist_label = str(edata["specialist_label"])
            elif ename == "citations" and isinstance(edata, dict):
                citations = edata
                if isinstance(edata.get("sources"), list):
                    sources = edata["sources"]
            elif ename == "done" and isinstance(edata, dict):
                if edata.get("degraded"):
                    degraded = True
                if edata.get("specialist_label") and not specialist_label:
                    specialist_label = str(edata["specialist_label"])
            yield f"event: {ename}\ndata: {json.dumps(edata, ensure_ascii=False)}\n\n"
    finally:
        if conv is not None and (chunks or steps):
            try:
                final_text = "".join(chunks).strip() or "（已中断或未生成正文）"
                local_db.add(AIMessage(
                    conversation_id=conv.id,
                    role="ASSISTANT",
                    content=final_text,
                    sources_json=json.dumps(sources, ensure_ascii=False) if sources else None,
                    steps_json=json.dumps(steps, ensure_ascii=False) if steps else None,
                    citations_json=json.dumps(citations, ensure_ascii=False) if citations else None,
                    specialist_label=specialist_label,
                    degraded=degraded,
                    created_at=datetime.now(),
                ))
                conv_row = local_db.get(AIConversation, conv.id)
                if conv_row is not None:
                    conv_row.updated_at = datetime.now()
                local_db.commit()
            except Exception as exc:  # noqa: BLE001
                logger.warning("助手消息持久化失败 conv_id=%s: %s", conv.id, exc)
                local_db.rollback()


@router.get("/conversations")
def list_conversations(user: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)):
    rows = db.execute(
        select(AIConversation)
        .where(AIConversation.user_id == user.id)
        .order_by(AIConversation.updated_at.desc(), AIConversation.id.desc())
        .limit(50)
    ).scalars().all()
    return ResponseUtil.success([_conv_item(db, c) for c in rows])


@router.post("/conversations")
def create_conversation(
    body: ConversationCreateRequest,
    user: CurrentUser = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    now_ts = datetime.now()
    conv = AIConversation(
        user_id=user.id,
        student_id=user.profile_id if user.role == "STUDENT" else None,
        type=body.type or "QA",
        title=(body.title or "").strip() or "新对话",
    )
    conv.created_at = now_ts
    conv.updated_at = now_ts
    db.add(conv)
    db.commit()
    return ResponseUtil.success(_conv_item(db, conv))


@router.patch("/conversations/{conversation_id}")
def rename_conversation(
    conversation_id: int,
    body: ConversationRenameRequest,
    user: CurrentUser = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    conv = _own_conversation_or_404(db, conversation_id, user)
    conv.title = body.title.strip()
    conv.updated_at = datetime.now()
    db.commit()
    return ResponseUtil.success(_conv_item(db, conv), message="会话标题已更新")


@router.delete("/conversations/{conversation_id}")
def delete_conversation(
    conversation_id: int,
    user: CurrentUser = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    conv = _own_conversation_or_404(db, conversation_id, user)
    db.execute(delete(AIMessage).where(AIMessage.conversation_id == conv.id))
    db.delete(conv)
    db.commit()
    return ResponseUtil.success(message="会话已删除")


@router.get("/conversations/{conversation_id}/messages")
def get_conversation_messages(
    conversation_id: int,
    user: CurrentUser = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    conv = _own_conversation_or_404(db, conversation_id, user)
    rows = db.execute(
        select(AIMessage).where(AIMessage.conversation_id == conv.id).order_by(AIMessage.id.asc())
    ).scalars().all()
    items = [
        {
            "id": m.id,
            "role": m.role.lower(),
            "content": m.content,
            "sources": _safe_json_loads(m.sources_json, []),
            "steps": _safe_json_loads(m.steps_json, []),
            "citations": _safe_json_loads(m.citations_json, None),
            "specialist_label": m.specialist_label,
            "degraded": bool(getattr(m, "degraded", False)),
            "created_at": m.created_at.isoformat() if m.created_at else None,
        }
        for m in rows
    ]
    return ResponseUtil.success({"conversation": _conv_item(db, conv), "messages": items})


@router.post("/chat/stream")
def chat_stream(body: ChatRequest, user: CurrentUser = Depends(require_student), db: Session = Depends(get_db)):
    """RAG 问答 SSE 流式输出(roadmap 七十二章).

    agent=True(或未显式指定时运维开关 AGENT_ENABLED=settings.agent_enabled 为真)走多步 Agent 路径:
    注意该开关是部署级环境变量, 不在「系统设置」里, 只能在 .env / compose 里改并重启:
    事件名只在 meta/delta/error/done 之外新增 step/citations/conversation, 旧事件语义不变;
    确认原文后先发 citations，随后按完整结论发 delta。核验失败的草稿不进入响应或会话历史。
    """
    _check_ai_rate(user, db)
    if body.conversation_id is not None:
        _own_conversation_or_404(db, body.conversation_id, user)
    use_agent = bool(settings.agent_enabled) if body.agent is None else bool(body.agent)

    def event_stream():
        # 独立会话: 流式生成中不做数据库写入的依赖
        from app.db.session import SessionLocal

        local_db = SessionLocal()
        try:
            local_rag = RAGService(local_db)
            if use_agent:
                events = local_rag.answer_agent_stream(
                    body.query, user.profile_id, body.history, user_id=user.id)
            else:
                events = local_rag.answer_stream(
                    body.query, user.profile_id, body.history, user_id=user.id)
            yield from _persist_stream_events(
                local_db, user, body.query, body.conversation_id, body.persist, "QA", events,
            )
        finally:
            local_db.close()

    return StreamingResponse(event_stream(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


class SuperAgentRequest(BaseModel):
    query: str = Field(min_length=2, max_length=2000)
    history: list[dict] | None = Field(default=None, max_length=20, description='[{"role":"user","content":"..."}]')
    conversation_id: int | None = Field(default=None, ge=1, description="持久化会话 ID(可选)")
    persist: bool = Field(default=False, description="未传 conversation_id 时是否自动创建持久化会话")
    page_context: dict[str, str] | None = Field(default=None, description="当前前端页面上下文(path/title/stage/entity_label)")


@router.get("/super-agent/capabilities")
def super_agent_capabilities(user: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)):
    """返回当前登录角色可用的 Super-Agent 专家、隔离工具集与 RediSearch 索引状态."""
    from app.ai.agent.super_agent import SuperAgentOrchestrator

    return ResponseUtil.success(SuperAgentOrchestrator(db).capabilities(user.role))


class TerminologyCheckRequest(BaseModel):
    fields: dict[str, str] = Field(default_factory=dict)
    field_labels: dict[str, str] | None = None


@router.get("/terminology-spec")
def get_terminology_spec(_: CurrentUser = Depends(get_current_user)):
    """返回学校《毕业设计专业术语及英文大小写规范》速查结构与默认模板常量(零延迟, 不耗模型额度)."""
    from app.shared.terminology import (
        DEFAULT_OPENING_SCHEDULE_TEXT,
        DEFAULT_TASK_BOOK_SCHEDULE_ITEMS,
        OPENING_TOPIC_CATEGORIES,
        OPENING_TOPIC_SOURCES,
        TERMINOLOGY_SPEC,
    )

    return ResponseUtil.success({
        "spec": TERMINOLOGY_SPEC,
        "opening_topic_sources": list(OPENING_TOPIC_SOURCES),
        "opening_topic_categories": list(OPENING_TOPIC_CATEGORIES),
        "default_opening_schedule": DEFAULT_OPENING_SCHEDULE_TEXT,
        "default_task_book_schedule_items": DEFAULT_TASK_BOOK_SCHEDULE_ITEMS,
    })


@router.post("/terminology-check")
def check_terminology(
    body: TerminologyCheckRequest,
    _: CurrentUser = Depends(get_current_user),
):
    """对开题/中期/终期/任务书文本执行《毕业设计专业术语及英文大小写规范》即时校验与一键纠错(不依赖 LLM)."""
    from app.shared.terminology import lint_terminology

    return ResponseUtil.success(lint_terminology(body.fields, body.field_labels))


@router.post("/super-agent/stream")
def super_agent_stream(body: SuperAgentRequest, user: CurrentUser = Depends(get_current_user),
                       db: Session = Depends(get_db)):
    """三角色 Super-Agent + Agent-RAG 统一流式问答入口(严格按角色隔离工具与数据)."""
    from app.ai.agent.super_agent import SuperAgentOrchestrator

    _check_ai_rate(user, db)
    if body.conversation_id is not None:
        _own_conversation_or_404(db, body.conversation_id, user)

    def event_stream():
        from app.db.session import SessionLocal

        local_db = SessionLocal()
        try:
            orchestrator = SuperAgentOrchestrator(local_db)
            events = orchestrator.stream(body.query, user=user, history=body.history, page_context=body.page_context)
            yield from _persist_stream_events(
                local_db, user, body.query, body.conversation_id, body.persist, "SUPER_AGENT", events,
            )
        finally:
            local_db.close()

    return StreamingResponse(event_stream(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


class WorkflowAssistRequest(BaseModel):
    scene: str = Field(min_length=2, max_length=40)
    payload: dict = Field(default_factory=dict)


@router.post("/workflow-assist/stream")
def workflow_assist_stream(
    body: WorkflowAssistRequest,
    user: CurrentUser = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """全流程嵌入式 AI 辅助统一流式端点(SSE): stage -> meta? -> delta* -> result -> done."""
    from app.ai.workflow_assist import WorkflowAssistService

    _check_ai_rate(user, db, bucket="workflow-assist")
    prepared = WorkflowAssistService(db).preflight(scene=body.scene, payload=body.payload, user=user)

    def event_stream():
        from app.db.session import SessionLocal

        local_db = SessionLocal()
        try:
            for event in WorkflowAssistService(local_db).stream(
                scene=body.scene, payload=body.payload, user=user, prepared=prepared
            ):
                yield f"event: {event['event']}\ndata: {json.dumps(event['data'], ensure_ascii=False)}\n\n"
        finally:
            local_db.close()

    return StreamingResponse(event_stream(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


class DashboardBriefRequest(BaseModel):
    force: bool = Field(default=False, description="是否跳过 5 分钟缓存强制流式重算")


@router.post("/dashboard-brief/stream")
def dashboard_brief_stream(
    body: DashboardBriefRequest = DashboardBriefRequest(),
    user: CurrentUser = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """三端首页「AI 今日行动简报」流式端点(SSE, 支持 Redis 5 分钟短缓存)."""
    from app.ai.workflow_assist import DashboardBriefService

    _check_ai_rate(user, db, bucket="dashboard-brief")

    def event_stream():
        from app.db.session import SessionLocal

        local_db = SessionLocal()
        try:
            for event in DashboardBriefService(local_db).stream(user, force=body.force):
                yield f"event: {event['event']}\ndata: {json.dumps(event['data'], ensure_ascii=False)}\n\n"
        finally:
            local_db.close()

    return StreamingResponse(event_stream(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@router.get("/agent/trace")
def agent_trace_recent(limit: int = Query(default=20, ge=1, le=200),
                       user: CurrentUser = Depends(get_current_user),
                       db: Session = Depends(get_db)):
    """Agent 问答轨迹(只读, 进程内环形缓冲 P10-C).

    权限理由: 轨迹含 query 原文与 student_id, 属学生学习数据, 不是运维公共信息。
    - ADMIN: 可看全部, 用于排障(步数/耗时/是否降级);
    - STUDENT: 只能看到自己的记录(按 profile_id 过滤), 看不到别人的提问内容;
    - 教师与其他角色: 不开放 —— 教师已有专门的学情接口, 此处不做学生提问内容的二次暴露。
    数据来源是进程内 deque(settings.agent_trace_keep), 重启清空、多 worker 各自独立,
    所以这里显式返回 scope 说明, 避免前端误以为是完整审计日志。
    """
    from app.ai.agent.trace import agent_trace
    from app.models.enums import Role

    role = str(getattr(user, "role", "") or "")
    if role == Role.ADMIN.value:
        rows = agent_trace.recent(limit)
    elif role == Role.STUDENT.value:
        rows = [item for item in agent_trace.recent(10000)
                if item.get("student_id") == user.profile_id][-limit:]
    else:
        raise PermissionDeniedException("仅管理员或学生本人可查看 Agent 轨迹")
    rows = list(reversed(rows))  # 最新在前
    return ResponseUtil.success({
        "items": rows,
        "total": len(rows),
        "scope": agent_trace.backend_scope,
        "keep": int(getattr(settings, "agent_trace_keep", 50) or 50),
    })


# ---------- AI 模拟答辩 ----------

defense = APIRouter(prefix="/ai/defense", tags=["AI-Defense"])


class PracticeMaterials(BaseModel):
    document_ids: list[int] | None = Field(default=None, min_length=1, max_length=30)
    question_count: int | None = Field(default=None, ge=3, le=22)


class PracticeQuestionBank(BaseModel):
    question_ids: list[int] = Field(min_length=1, max_length=22)


@defense.post("/questions/generate")
def generate_questions(body: PracticeMaterials | None = None, user: CurrentUser = Depends(require_student), db: Session = Depends(get_db)):
    _check_ai_rate(user, db)
    service = DefenseService(db)
    items = service.generate_questions(user.profile_id, user.id, body.document_ids if body else None,
                                       body.question_count if body else None)
    return ResponseUtil.success({"questions": items, "count": len(items)}, message="问题库已生成")


@defense.post("/sessions")
def create_session(body: PracticeQuestionBank | None = None, question_count: int = Query(8, ge=3, le=22),
                   user: CurrentUser = Depends(require_student),
                   db: Session = Depends(get_db)):
    _check_ai_rate(user, db)
    return ResponseUtil.success(DefenseService(db).create_session(
        user.profile_id, question_count, body.question_ids if body else None))


@defense.post("/sessions/{session_id}/start")
def start_session(session_id: int, user: CurrentUser = Depends(require_student), db: Session = Depends(get_db)):
    _check_ai_rate(user, db)
    return ResponseUtil.success(DefenseService(db).start_session(user.profile_id, session_id))


class AnswerRequest(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    question: str = Field(min_length=2)
    answer: str = Field(min_length=1, max_length=8000)


class LiveStart(BaseModel):
    request_id: UUID
    question_count: int = Field(default=8, ge=3, le=8)


class LiveAnswer(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    turn_no: int = Field(ge=1, le=16)
    answer: str = Field(min_length=1, max_length=8000)


@defense.post("/live/start")
def start_live(body: LiveStart, user: CurrentUser = Depends(require_student), db: Session = Depends(get_db)):
    _check_ai_rate(user, db, bucket="live-start")
    return ResponseUtil.success(DefenseService(db).start_live(user.profile_id, str(body.request_id), body.question_count))


@defense.post("/sessions/{session_id}/live/advance")
def advance_live(session_id: int, body: LiveAnswer, background: BackgroundTasks, user: CurrentUser = Depends(require_student),
                 db: Session = Depends(get_db)):
    _check_ai_rate(user, db, bucket="live-advance")
    result = DefenseService(db).advance_live(user.profile_id, session_id, body.turn_no, body.answer,
                                             on_report_pending=partial(background.add_task, notify_pending_report))
    return ResponseUtil.success(result)


class PracticeObservations(BaseModel):
    model_config = ConfigDict(extra="forbid")

    run_id: UUID
    no_face: int = Field(ge=0, le=65535, strict=True)
    multiple_faces: int = Field(ge=0, le=65535, strict=True)
    tab_hidden: int = Field(ge=0, le=65535, strict=True)


@defense.put("/sessions/{session_id}/observations")
def save_observations(session_id: int, body: PracticeObservations, user: CurrentUser = Depends(require_student),
                      db: Session = Depends(get_db)):
    DefenseService(db).record_observations(user.profile_id, session_id, str(body.run_id),
                                           body.no_face, body.multiple_faces, body.tab_hidden)
    return ResponseUtil.success()


@defense.get("/speech-capabilities")
def speech_capabilities(_: CurrentUser = Depends(require_student), db: Session = Depends(get_db)):
    config = resolve_ai_config(db)
    max_bytes = min(MAX_RECORDING_MB, max_upload_size_mb(db)) * 1024 * 1024
    return ResponseUtil.success({
        "speech": config.speech_slot.enabled and config.speech_slot.configured,
        "transcription": config.transcription_slot.enabled and config.transcription_slot.configured,
        "max_recording_seconds": min(MAX_RECORDING_SECONDS, (max_bytes - 44) // (RECORDING_SAMPLE_RATE * 2)),
    })


def _authorized_recording(session_id: int, turn_no: int, file: UploadFile,
                          user: CurrentUser = Depends(require_student), db: Session = Depends(get_db)):
    turn = db.execute(select(AIDefenseTurn.turn_no, AIDefenseTurn.student_answer, AIDefenseSession.status)
                      .join(AIDefenseSession).where(AIDefenseSession.id == session_id,
                                                    AIDefenseSession.student_id == user.profile_id)
                      .order_by(AIDefenseTurn.id.desc()).limit(1)).first()
    if turn is None:
        raise ResourceNotFoundException("未找到可作答的答辩题目")
    if turn.turn_no != turn_no or turn.student_answer is not None or turn.status != "RUNNING":
        raise BusinessException("仅当前尚未作答的题目可以转写录音，请刷新练习", 40900)
    _check_ai_rate(user, db, bucket="transcription")
    voice = SpeechFactory.get(db, "transcription")
    if pathlib_suffix(file.filename) != ".wav":
        raise BusinessException("回答录音需要使用 WAV 格式", 42200)
    audio, _, _, size, _ = read_upload(file, min(MAX_RECORDING_MB, max_upload_size_mb(db)))
    ensure_daily_quota(db, user.id, size)
    db.rollback()
    return voice, audio


@defense.post("/sessions/{session_id}/turns/{turn_no}/transcription")
async def transcribe_answer(recording=Depends(_authorized_recording)):
    voice, audio = recording
    return ResponseUtil.success({"text": await voice.transcribe(audio)})


def _authorized_question(session_id: int, turn_no: int, user: CurrentUser = Depends(require_student),
                         db: Session = Depends(get_db)):
    question = db.scalar(select(AIDefenseTurn.question).join(AIDefenseSession).where(
        AIDefenseSession.id == session_id, AIDefenseSession.student_id == user.profile_id,
        AIDefenseTurn.turn_no == turn_no))
    if question is None:
        raise ResourceNotFoundException("未找到可朗读的答辩题目")
    if not oral_question(question):
        raise BusinessException("这道旧题需要更新，请继续练习以获取口头问题", 40900)
    _check_ai_rate(user, db, bucket="synthesis")
    voice = SpeechFactory.get(db)
    db.rollback()  # 读事务结束后再等待模型合成。
    return voice, question


async def _wait_for_speech_disconnect(request: Request) -> None:
    # The request-context middleware wraps ASGI receive. Keep listening across
    # its async checkpoints so that an actual disconnect reaches the route.
    while True:
        message = await request.receive()
        if message["type"] == "http.disconnect":
            return


@defense.get("/sessions/{session_id}/turns/{turn_no}/speech", response_class=Response,
             responses={200: {"content": {"audio/wav": {}}}})
async def read_question_aloud(request: Request, authorized=Depends(_authorized_question)):
    voice, question = authorized
    work = asyncio.create_task(voice.synthesize(question))
    disconnect = asyncio.create_task(_wait_for_speech_disconnect(request))
    try:
        done, _ = await asyncio.wait({work, disconnect}, return_when=asyncio.FIRST_COMPLETED)
        if disconnect in done:
            disconnect.result()
            return Response(status_code=499)
        return Response(work.result(), media_type="audio/wav", headers={"Cache-Control": "private, no-store"})
    finally:
        work.cancel()
        disconnect.cancel()
        await asyncio.gather(work, disconnect, return_exceptions=True)


@defense.post("/sessions/{session_id}/answer")
def answer_question(session_id: int, body: AnswerRequest, user: CurrentUser = Depends(require_student),
                    db: Session = Depends(get_db)):
    _check_ai_rate(user, db)
    service = DefenseService(db)
    result = service.evaluate_answer(user.profile_id, session_id, body.question, body.answer, user.id)
    return ResponseUtil.success(result)


@defense.post("/sessions/{session_id}/next")
def next_question(session_id: int, user: CurrentUser = Depends(require_student), db: Session = Depends(get_db)):
    _check_ai_rate(user, db)
    return ResponseUtil.success(DefenseService(db).next_question(user.profile_id, session_id))


@defense.get("/sessions")
def list_sessions(user: CurrentUser = Depends(require_student), db: Session = Depends(get_db)):
    return ResponseUtil.success(DefenseService(db).list_sessions(user.profile_id))


@defense.get("/sessions/{session_id}")
def session_detail(session_id: int, user: CurrentUser = Depends(require_student), db: Session = Depends(get_db)):
    return ResponseUtil.success(DefenseService(db).session_detail(user.profile_id, session_id))


@defense.get("/sessions/{session_id}/report")
def get_report(session_id: int, user: CurrentUser = Depends(require_student), db: Session = Depends(get_db)):
    return ResponseUtil.success(DefenseService(db).get_report(user.profile_id, session_id))


@defense.post("/sessions/{session_id}/report/retry")
def retry_live_report(session_id: int, background: BackgroundTasks, user: CurrentUser = Depends(require_student),
                      db: Session = Depends(get_db)):
    _check_ai_rate(user, db, bucket="live-report")
    result = DefenseService(db).retry_live_report(user.profile_id, session_id,
                                                  on_report_pending=partial(background.add_task, notify_pending_report))
    return ResponseUtil.success(result)


# ---------- 教师进度分析 ----------

@router.post("/progress/student/{student_id}/analyse")
def analyse_progress(student_id: int, user: CurrentUser = Depends(require_teacher_or_admin),
                     db: Session = Depends(get_db)):
    PermissionService.ensure_teacher_can_access_student(db, user, student_id)
    _check_ai_rate(user, db)
    return ResponseUtil.success(ProgressAnalysisService(db, user).analyse(student_id, user.id))


@router.post("/progress/student/{student_id}/analyse/stream")
def analyse_progress_stream(student_id: int, user: CurrentUser = Depends(require_teacher_or_admin),
                            db: Session = Depends(get_db)):
    """进度分析中 delta 只含新增字符数，重新校验权限与输入后通过 result 返回建议。"""
    PermissionService.ensure_teacher_can_access_student(db, user, student_id)
    _check_ai_rate(user, db)

    def event_stream():
        from app.db.session import SessionLocal

        local_db = SessionLocal()
        try:
            for event in ProgressAnalysisService(local_db, user).analyse_stream(student_id, user.id):
                yield f"event: {event['event']}\ndata: {json.dumps(event['data'], ensure_ascii=False)}\n\n"
        finally:
            local_db.close()

    return StreamingResponse(event_stream(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


# ---------- RAG 检索质量评测(roadmap 九十一/九十二章, 管理员) ----------

class RagEvalRequest(BaseModel):
    dataset_name: str | None = Field(default=None, description="内置数据集名, 目前提供 demo_thesis")
    dataset: dict | None = Field(default=None, description="自定义数据集(与 dataset_name 二选一)")
    top_k: int = Field(default=5, ge=1, le=20)
    strategies: list[str] = Field(default_factory=lambda: ["vector", "keyword", "hybrid"])


@router.post("/admin/rag/evaluate")
def admin_rag_evaluate(body: RagEvalRequest, _: CurrentUser = Depends(require_admin),
                       db: Session = Depends(get_db)):
    import re
    from pathlib import Path

    from app.ai.rag.evaluation import STRATEGIES, evaluate_dataset, load_dataset_file

    if body.dataset:
        dataset = {**body.dataset, "top_k": body.top_k}
    elif body.dataset_name:
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", body.dataset_name):
            raise BusinessException("评测数据集名称不合法", 40002)
        base_dir = (Path(__file__).resolve().parents[3] / "eval_datasets").resolve()
        path = (base_dir / f"{body.dataset_name}.json").resolve()
        try:
            path.relative_to(base_dir)
        except ValueError as exc:
            raise BusinessException("评测数据集名称不合法", 40002) from exc
        if not path.is_file():
            raise BusinessException(f"内置评测数据集不存在: {body.dataset_name}")
        dataset = {**load_dataset_file(str(path)), "top_k": body.top_k}
    else:
        raise BusinessException("请提供 dataset 或 dataset_name")
    strategies = tuple(s for s in body.strategies if s in STRATEGIES) or STRATEGIES
    return ResponseUtil.success(evaluate_dataset(db, dataset, strategies))
