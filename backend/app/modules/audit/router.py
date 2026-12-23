"""Read-only audit trail for administrators: 操作日志 + AI 调用日志(roadmap 七十七章)."""
from datetime import date, datetime, time
from typing import Literal

from fastapi import APIRouter, Depends, Query
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.core.permissions import CurrentUser, require_admin
from app.core.response import ResponseUtil, page_dict
from app.db.session import get_db
from app.models.ai import AIUsageLog
from app.models.system import OperationLog
from app.models.user import SysUser
from app.shared.query import paginate

router = APIRouter(prefix="/admin/operation-logs", tags=["Audit"])
ai_router = APIRouter(prefix="/admin/ai-usage-logs", tags=["Audit-AI"])

AI_SCENE_LABELS = {
    "GENERATE_QUESTIONS": "生成问题",
    "DEFENSE_QA": "回答评价",
    "DEFENSE_REPORT": "练习报告",
    "FOLLOW_UP": "动态追问",
    "PROGRESS_ANALYSIS": "进度分析",
    "STAGE_PRECHECK": "提交前规范预审",
    "PPT_OUTLINE": "PPT大纲",
    "QA": "知识问答",
    "QUERY_REWRITE": "问题改写",
    "DASHBOARD_BRIEF": "工作台简报",
    "WF_TOPIC_AUDIT": "课题审核",
    "WF_TASK_BOOK_DRAFT": "任务书起草",
    "WF_OPENING_ASSIST": "开题辅助",
    "WF_GUIDANCE_POLISH": "周报润色",
    "WF_GUIDANCE_FEEDBACK": "周报反馈",
    "WF_STAGE_REVIEW_ASSIST": "阶段评阅",
    "WF_DEFENSE_QUESTIONS": "答辩提问",
    "WF_DEFENSE_MINUTES_POLISH": "答辩纪要润色",
    "WF_EXCELLENCE_REASON": "优秀论文推荐",
    "WF_SHOWCASE_DIGEST": "作品导读",
}

OP_MODULE_LABELS = {
    "AI_PROMPT": "提示词配置",
    "ARCHIVE": "成果归档",
    "DEFENSE": "正式答辩",
    "TOPIC": "题目管理",
    "SELECTION": "选题管理",
    "TASK_BOOK": "任务书管理",
    "GUIDANCE": "过程指导",
    "USER": "用户管理",
    "TASK": "阶段任务",
    "ANNOUNCEMENT": "系统公告",
    "SCHEDULE": "学年配置",
    "PROGRESS": "毕设进度",
    "FILE": "文件存储",
    "AUTH": "登录认证",
    "SYSCONFIG": "系统配置",
    "AI": "AI 服务",
}

OP_ACTION_LABELS = {
    "UPDATE_PROMPT": "更新提示词模板",
    "ENABLE_PROMPT": "启用自定义提示词",
    "DISABLE_PROMPT": "停用自定义提示词",
    "RESET_PROMPT": "恢复默认提示词",
    "CREATE_PACKAGE": "创建归档包",
    "SUBMIT_PACKAGE": "提交归档审核",
    "APPROVE_PACKAGE": "确认归档通过",
    "RETURN_PACKAGE": "退回归档修改",
    "REVOKE_PACKAGE": "撤回已归档记录",
    "GRANT_CONSENT": "授权成果公开",
    "REVOKE_CONSENT": "撤回成果公开授权",
    "EXPORT_ARCHIVE_ZIP": "打包导出归档ZIP",
    "CREATE_SESSION": "新建答辩场次",
    "UPDATE_SESSION": "修改答辩场次",
    "PUBLISH_SESSION": "发布答辩场次",
    "CANCEL_SESSION": "取消答辩场次",
    "START_SESSION": "开始答辩场次",
    "FINISH_SESSION": "结束答辩场次",
    "RESCHEDULE_SESSION": "调整答辩排期",
    "SUBMIT_SCORE": "提交答辩评分",
    "CALCULATE_RESULT": "复算答辩结论",
    "PUBLISH_RESULT": "发布答辩成绩",
    "WITHDRAW_RESULT": "撤回已发布成绩",
    "REOPEN_SCORE": "复核重开评分",
    "CREATE_RUBRIC": "新建评分细则",
    "UPDATE_RUBRIC": "更新评分细则",
    "ENABLE_RUBRIC": "启用评分细则",
    "CREATE_TOPIC": "新增题目",
    "UPDATE_TOPIC": "编辑题目",
    "PUBLISH_TOPIC": "发布题目",
    "CLOSE_TOPIC": "关闭/下架题目",
    "DELETE_TOPIC": "删除题目",
    "PROPOSE_TOPIC": "申报自拟题目",
    "APPROVE_PROPOSAL": "批准自拟题目",
    "REJECT_PROPOSAL": "驳回自拟题目",
    "ALLOCATE_SELECTION": "教务调剂选题",
    "SAVE_TASK_BOOK": "保存任务书草稿",
    "ISSUE_TASK_BOOK": "下发毕业设计任务书",
    "REVISE_TASK_BOOK": "撤回任务书修改",
    "ACK_TASK_BOOK": "签收毕业设计任务书",
    "SUBMIT_GUIDANCE": "提交过程指导周报",
    "CREATE_GUIDANCE": "登记过程指导记录",
    "CONFIRM_GUIDANCE": "确认指导记录并批阅",
    "CREATE_USER": "新增用户",
    "UPDATE_USER": "编辑用户",
    "DELETE_USER": "删除用户",
    "RESET_PASSWORD": "重置密码",
    "UPDATE_STATUS": "变更账号状态",
    "BATCH_IMPORT_USERS": "批量导入用户",
    "CREATE_TASK": "新建阶段任务",
    "UPDATE_TASK": "编辑阶段任务",
    "PUBLISH_TASK": "发布阶段任务",
    "CLOSE_TASK": "关闭阶段任务",
    "REMIND_TASK": "发送任务提醒",
    "CREATE_ANNOUNCEMENT": "新建公告",
    "UPDATE_ANNOUNCEMENT": "编辑公告",
    "PUBLISH_ANNOUNCEMENT": "发布公告",
    "OFFLINE_ANNOUNCEMENT": "下线公告",
    "CREATE_SCHEDULE": "新建学年配置",
    "UPDATE_SCHEDULE": "更新学年配置",
    "SEND_REMINDER": "发送进度提醒",
    "OVERDUE_SCAN": "执行逾期扫描",
    "GC": "清理孤儿文件",
}


@router.get("")
def list_operation_logs(
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    module: str | None = None,
    action: str | None = None,
    keyword: str | None = None,
    from_date: date | None = None,
    to_date: date | None = None,
    _: CurrentUser = Depends(require_admin),
    db: Session = Depends(get_db),
    result: Literal["SUCCESS", "FAIL", "UNKNOWN"] | None = None,
):
    conditions = []
    if result:
        conditions.append(func.coalesce(func.nullif(OperationLog.result, ""), "UNKNOWN") == result)
    if module:
        conditions.append(OperationLog.module == module)
    if action:
        conditions.append(OperationLog.action == action)
    if keyword:
        matched = [code for code, label in OP_ACTION_LABELS.items() if keyword in label]
        conditions.append(or_(OperationLog.username.icontains(keyword, autoescape=True),
                              SysUser.username.icontains(keyword, autoescape=True),
                              SysUser.real_name.icontains(keyword, autoescape=True),
                              OperationLog.action.icontains(keyword, autoescape=True),
                              OperationLog.action.in_(matched), OperationLog.detail.icontains(keyword, autoescape=True)))
    if from_date:
        conditions.append(OperationLog.created_at >= datetime.combine(from_date, time.min))
    if to_date:
        conditions.append(OperationLog.created_at <= datetime.combine(to_date, time.max))

    source = select(OperationLog).outerjoin(SysUser, SysUser.id == OperationLog.user_id)
    rows, total = paginate(db, source.order_by(OperationLog.id.desc()), filters=conditions, page=page, size=page_size)
    users = {u.id: u for u in db.execute(select(SysUser).where(SysUser.id.in_(
        [row.user_id for row in rows if row.user_id is not None]))).scalars().all()} if rows else {}
    data = page_dict([{
        "id": row.id,
        "user_id": row.user_id,
        "username": row.username or (users[row.user_id].username if row.user_id in users else None),
        "real_name": users[row.user_id].real_name if row.user_id in users else None,
        "current_role": users[row.user_id].role if row.user_id in users else None,
        "module": row.module,
        "module_label": OP_MODULE_LABELS.get(row.module or "", row.module or "其他模块"),
        "action": row.action,
        "action_label": OP_ACTION_LABELS.get(row.action or "", row.action or "其他操作"),
        "method": row.method,
        "path": row.path,
        "ip": row.ip,  # 新增可选字段: 便于前端/验收核对审计来源
        "detail": row.detail,
        # D23: 历史数据 result 可能为空, 统一显示 UNKNOWN 而不是伪造 SUCCESS
        "result": row.result or "UNKNOWN",
        "created_at": row.created_at.isoformat(timespec="seconds") if row.created_at else None,
    } for row in rows], total, page, page_size)
    return ResponseUtil.success({**data, "module_labels": OP_MODULE_LABELS})


def _ai_usage_conditions(scene: str | None, keyword: str | None, from_date: date | None, to_date: date | None):
    conditions = []
    if scene:
        conditions.append(AIUsageLog.scene == scene)
    if keyword:
        matched = [code for code, label in AI_SCENE_LABELS.items() if keyword in label]
        conditions.append(or_(AIUsageLog.scene.in_(matched), AIUsageLog.scene.icontains(keyword, autoescape=True),
                              SysUser.username.icontains(keyword, autoescape=True),
                              SysUser.real_name.icontains(keyword, autoescape=True),
                              AIUsageLog.model.icontains(keyword, autoescape=True)))
    if from_date:
        conditions.append(AIUsageLog.created_at >= datetime.combine(from_date, time.min))
    if to_date:
        conditions.append(AIUsageLog.created_at <= datetime.combine(to_date, time.max))
    return conditions


@ai_router.get("")
def list_ai_usage_logs(
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    scene: str | None = None,
    keyword: str | None = None,
    from_date: date | None = None,
    to_date: date | None = None,
    _: CurrentUser = Depends(require_admin),
    db: Session = Depends(get_db),
):
    """AI 调用明细分页查询 + 汇总(调用次数/Token/耗时), 供管理端"AI调用日志"页使用."""
    conditions = _ai_usage_conditions(scene, keyword, from_date, to_date)
    source = select(AIUsageLog).outerjoin(SysUser, SysUser.id == AIUsageLog.user_id)
    rows, total = paginate(db, source.order_by(AIUsageLog.id.desc()), filters=conditions, page=page, size=page_size)
    users = {u.id: u for u in db.execute(select(SysUser).where(SysUser.id.in_(
        [row.user_id for row in rows if row.user_id is not None]))).scalars().all()} if rows else {}

    summary_source = select(
        func.count(AIUsageLog.id),
        func.coalesce(func.sum(AIUsageLog.input_tokens), 0),
        func.coalesce(func.sum(AIUsageLog.output_tokens), 0),
        func.coalesce(func.avg(AIUsageLog.latency_ms), 0),
    ).outerjoin(SysUser, SysUser.id == AIUsageLog.user_id).where(*conditions)
    calls, in_tokens, out_tokens, avg_latency = db.execute(summary_source).one()
    today_start = datetime.now().replace(hour=0, minute=0, second=0, microsecond=0)
    today_calls = db.execute(select(func.count(AIUsageLog.id)).where(
        AIUsageLog.created_at >= today_start)).scalar_one()

    return ResponseUtil.success({
        "scene_labels": AI_SCENE_LABELS,
        "list": [{
            "id": row.id,
            "user_id": row.user_id,
            "username": users[row.user_id].username if row.user_id in users else None,
            "real_name": users[row.user_id].real_name if row.user_id in users else None,
            "scene": row.scene,
            "scene_label": AI_SCENE_LABELS.get(row.scene or "", row.scene),
            "model": row.model,
            "input_tokens": row.input_tokens or 0,
            "output_tokens": row.output_tokens or 0,
            "latency_ms": row.latency_ms or 0,
            "created_at": row.created_at.isoformat(timespec="seconds") if row.created_at else None,
        } for row in rows],
        "total": total,
        "page": page,
        "page_size": page_size,
        "summary": {
            "calls": calls,
            "input_tokens": int(in_tokens),
            "output_tokens": int(out_tokens),
            "avg_latency_ms": round(float(avg_latency)),
            "today_calls": today_calls,
        },
    })
