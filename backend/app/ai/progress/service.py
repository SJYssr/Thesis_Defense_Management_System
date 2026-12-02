"""教师 AI 毕设进度分析: 规则引擎结论 + 材料文本 → LLM 解释与建议(roadmap 四十九~五十一章).

进度/风险由确定性规则计算(ProgressService), LLM 只负责解释与材料质量分析.
"""
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.ai.llm.factory import LLMFactory, extract_json
from app.ai.prompts import progress_analysis_prompt, resolve_system_prompt
from app.core.exceptions import BusinessException
from app.models.ai import AIUsageLog
from app.models.business import (
    GraduationTopic,
)
from app.models.enums import ProcessStage
from app.models.system import ReviewRecord
from app.shared.progress import STAGE_LABELS, ProgressService
from app.shared.workflow import GraduationWorkflowService


class ProgressAnalysisService:
    def __init__(self, db: Session):
        self.db = db

    def analyse(self, student_id: int, user_id: int) -> dict:
        # 1. 先校验学生已进入有效毕设流程, 再重算规则引擎(避免无周期学生落出 cycle_id=None 脏行)
        process = GraduationWorkflowService.get_process(self.db, student_id)
        if process is None:
            raise BusinessException("该学生尚未开始毕业设计流程(未通过选题)")
        ProgressService.recompute(self.db, student_id, cycle_id=process.cycle_id)
        self.db.commit()
        self.db.refresh(process)

        stage_cn = STAGE_LABELS.get(ProcessStage(process.current_stage), process.current_stage)
        snapshot = {
            "current_stage": process.current_stage,
            "current_stage_cn": stage_cn,
            "progress_percent": process.progress_percent,
            "rule_risk": process.risk_level,
            "rule_reason": process.risk_reason,
            "deadline_info": ProgressService.stage_deadline_info(self.db, process.current_stage),
        }

        # 2. 聚合材料文本
        materials = self._collect_materials(student_id)
        topic = self.db.get(GraduationTopic, process.topic_id) if process.topic_id else None
        if topic:
            materials = f"题目: {topic.title}\n要求: {(topic.requirements or '')[:500]}\n\n" + materials

        # 3. LLM 解释
        llm = LLMFactory.get()
        started = datetime.now()
        raw = llm.complete(resolve_system_prompt(self.db, "PROGRESS_ANALYSIS"), progress_analysis_prompt(snapshot, materials[:6000]))
        try:
            data = extract_json(raw)
        except ValueError:
            data = {"risk_level": process.risk_level, "summary": raw[:500],
                    "problems": [], "suggestions": [], "recommended_reminder": ""}

        # 规则引擎结论覆盖 AI 风险等级, 防止 LLM 随意改判
        data["rule_snapshot"] = snapshot
        data["risk_level"] = process.risk_level if process.risk_level == "HIGH" else data.get("risk_level", process.risk_level)
        self.db.add(AIUsageLog(user_id=user_id, scene="PROGRESS_ANALYSIS", model=llm.name,
                               input_tokens=len(materials), output_tokens=len(raw),
                               latency_ms=int((datetime.now() - started).total_seconds() * 1000)))
        self.db.commit()
        return data

    def analyse_stream(self, student_id: int, user_id: int):
        """流式生成教师 AI 进度分析: stage -> snapshot -> delta* -> result -> done."""
        import logging

        logger = logging.getLogger(__name__)
        started = datetime.now()
        model_name = "unknown"
        materials = ""
        pieces: list[str] = []
        status = "FAILED"
        try:
            yield {"event": "stage", "data": {"step": "rules", "message": "正在核对规则引擎进度、截止时间与阶段材料…"}}
            process = GraduationWorkflowService.get_process(self.db, student_id)
            if process is None:
                raise BusinessException("该学生尚未开始毕业设计流程(未通过选题)")
            ProgressService.recompute(self.db, student_id, cycle_id=process.cycle_id)
            self.db.commit()
            self.db.refresh(process)

            stage_cn = STAGE_LABELS.get(ProcessStage(process.current_stage), process.current_stage)
            snapshot = {
                "current_stage": process.current_stage,
                "current_stage_cn": stage_cn,
                "progress_percent": process.progress_percent,
                "rule_risk": process.risk_level,
                "rule_reason": process.risk_reason,
                "deadline_info": ProgressService.stage_deadline_info(self.db, process.current_stage),
            }
            yield {"event": "snapshot", "data": snapshot}

            materials = self._collect_materials(student_id)
            topic = self.db.get(GraduationTopic, process.topic_id) if process.topic_id else None
            if topic:
                materials = f"题目: {topic.title}\n要求: {(topic.requirements or '')[:500]}\n\n" + materials

            yield {"event": "stage", "data": {"step": "generate", "message": "规则快照已就绪，正在流式生成 AI 风险诊断与行动建议…"}}
            llm = LLMFactory.get()
            model_name = llm.name
            system_prompt = resolve_system_prompt(self.db, "PROGRESS_ANALYSIS")
            user_prompt = progress_analysis_prompt(snapshot, materials[:6000])
            for piece in llm.stream(system_prompt, user_prompt):
                if piece:
                    pieces.append(piece)
                    yield {"event": "delta", "data": piece}

            raw = "".join(pieces)
            try:
                data = extract_json(raw)
            except ValueError:
                data = {"risk_level": process.risk_level, "summary": raw[:500],
                        "problems": [], "suggestions": [], "recommended_reminder": ""}
            data["rule_snapshot"] = snapshot
            data["risk_level"] = process.risk_level if process.risk_level == "HIGH" else data.get("risk_level", process.risk_level)
            status = "SUCCESS"
            yield {"event": "result", "data": data}
            yield {"event": "done", "data": {"status": "SUCCESS"}}
        except GeneratorExit:
            status = "CANCELLED"
            raise
        except Exception as exc:  # noqa: BLE001
            logger.exception("流式进度分析失败(student_id=%s)", student_id)
            yield {"event": "error", "data": {"message": str(exc) or "AI 进度分析失败，请稍后重试"}}
            yield {"event": "done", "data": {"status": "FAILED"}}
        finally:
            raw = "".join(pieces)
            try:
                self.db.add(AIUsageLog(
                    user_id=user_id,
                    scene="PROGRESS_ANALYSIS",
                    model=model_name,
                    input_tokens=len(materials),
                    output_tokens=len(raw),
                    latency_ms=int((datetime.now() - started).total_seconds() * 1000),
                ))
                self.db.commit()
            except Exception:  # noqa: BLE001
                self.db.rollback()
                logger.exception("流式进度分析用量记录写入失败(status=%s)", status)

    def _collect_materials(self, student_id: int) -> str:
        from app.shared.workflow import GraduationWorkflowService

        parts: list[str] = []
        snap = GraduationWorkflowService.get_stage_snapshot(self.db, student_id)
        if snap["opening"]:
            opening = snap["opening"]
            parts.append(f"[开题报告·{opening.status}]\n{opening.research_content or ''}\n{opening.technical_route or ''}")
        if snap["midterm"]:
            midterm = snap["midterm"]
            parts.append(f"[中期报告·{midterm.status}]\n{(midterm.completed_content or '')[:800]}\n问题: {(midterm.existing_problems or '')[:300]}")
        if snap["final"]:
            final = snap["final"]
            parts.append(f"[终期材料·{final.status}]\n{(final.summary or '')[:800]}\n测试: {(final.test_result or '')[:300]}")

        rejects = self.db.execute(
            select(ReviewRecord).where(ReviewRecord.student_id == student_id,
                                       ReviewRecord.action.in_(["REJECT", "RETURN"]))
            .order_by(ReviewRecord.id.desc()).limit(5)
        ).scalars().all()
        if rejects:
            parts.append("[近期驳回意见]\n" + "\n".join(f"- {r.comment}" for r in rejects if r.comment))
        return "\n\n".join(p for p in parts if p.strip()) or "(暂无任何已提交材料)"
