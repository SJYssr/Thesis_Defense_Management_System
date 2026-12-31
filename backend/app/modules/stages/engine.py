"""阶段材料统一状态机引擎.

开题/中期/终期报告遵循完全一致的生命周期(docs/refactor-plan.md §4):

    NOT_SUBMITTED → DRAFT → SUBMITTED → APPROVED
                                   ↘ REJECTED / RESUBMIT_REQUIRED → (修改) → SUBMITTED(v+1)

本批(P1-A)改造要点:

- 状态列一律经 `shared.state_machine.transition()` 修改, 引擎内不再赋值 `report.status`(§3 原则 1);
- 审核通过不再写 `FinalDefense.score`, 分数唯一真源是 `DefenseResult.score`(§6, 缺陷 D6);
- 驳回 / 退回修改拆成 `reject` / `request_revision` 两个显式动作, 由请求参数 `decision` 选择,
  不再用"comment 是否为空"推断(缺陷 D7);
- 审核读路径加行锁 + 条件更新, 并发双审只会成功一次(A2);
- 推进流程与重算进度都带 `cycle_id`, 不会把历史学年材料写到当前学年(A3);
- 列表查询全部走 `shared.query.paginate`, 关键字过滤下推 SQL(§9, 缺陷 D10)。
"""
from __future__ import annotations

import hashlib
import json
import logging
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.exceptions import (
    BusinessException,
    ConflictException,
    PermissionDeniedException,
    ResourceNotFoundException,
    StageValidationException,
)
from app.models.enums import BusinessType, ProcessStage
from app.models.system import ReviewRecord, SysFile
from app.models.user import StudentProfile, SysUser, TeacherProfile
from app.modules.stages.files import verify_file
from app.modules.stages.revisions import revision_for
from app.shared import state_machine as sm
from app.shared.progress import ProgressService
from app.shared.report_files import comparison_text, describe
from app.shared.review_list import review_page
from app.shared.version_diff import compare_fields, compare_files
from app.shared.workflow import GraduationWorkflowService

log = logging.getLogger("app.stages")

# 可编辑状态集合直接由转移表派生, 避免"状态机说能改、引擎说不能改"的双真源
EDITABLE_STATUSES = frozenset().union(*(sm.TRANSITIONS[entity]["save"] for entity in sm.STAGE_ENTITIES))

STAGE_CN = {
    ProcessStage.OPENING: "开题报告",
    ProcessStage.MIDTERM: "中期报告",
    ProcessStage.FINAL: "终期答辩材料",
    ProcessStage.MATERIAL: "毕业材料",
}

# 审核动作(显式决策), 供 router 参数校验复用
REVIEW_DECISIONS = {"approve": "approve", "reject": "reject", "request_revision": "request_revision"}
# 决策 → 学生侧提示语
_DECISION_CN = {"approve": "通过", "reject": "驳回", "request_revision": "退回修改"}


@dataclass(frozen=True)
class Actor:
    """状态机要求的操作人身份: 仅角色 + 账号 id + 业务档案 id."""

    id: int | None
    role: str
    profile_id: int | None = None

    @classmethod
    def student(cls, student_id: int, user_id: int | None = None) -> Actor:
        return cls(id=user_id, role="STUDENT", profile_id=student_id)

    @classmethod
    def reviewer(cls, user_id: int | None, role: str, teacher_profile_id: int | None = None) -> Actor:
        return cls(id=user_id, role=role, profile_id=teacher_profile_id)


@dataclass
class ReviewView:
    """审核读视图: 导师/管理员拿到可写视图, 该场次评委拿到只读视图(§8)."""

    report: Any
    can_edit: bool
    is_examiner: bool = False


@dataclass
class StageConfig:
    stage: ProcessStage
    business_type: BusinessType
    model: type
    version_model: type
    version_fk: str
    label: str
    fields: list[str]
    required_fields: list[str] = field(default_factory=list)

    @property
    def require_check(self):
        return GraduationWorkflowService.stage_check(self.stage)


STATUS_CN = {
    "NOT_SUBMITTED": "未提交", "DRAFT": "草稿", "SUBMITTED": "已提交待审核",
    "APPROVED": "已通过", "REJECTED": "已驳回", "RESUBMIT_REQUIRED": "需重新提交",
}

FIELD_LABELS_CN: dict[str, str] = {
    "file_text": "原件正文",
    "file_name": "原件名称",
    "title": "题目名称",
    "topic_source": "课题来源",
    "topic_category": "课题类型",
    "literature_review": "文献综述",
    "expected_results": "预期成果",
    "research_background": "研究背景",
    "research_significance": "研究意义",
    "research_content": "研究内容",
    "research_method": "研究方法",
    "technical_route": "技术路线",
    "schedule_plan": "进度计划",
    "references": "参考文献",
    "progress_description": "总体进展说明",
    "completed_content": "已完成内容",
    "remaining_content": "待完成内容",
    "existing_problems": "存在问题与风险",
    "next_plan": "下阶段工作计划",
    "defense_title": "答辩题目",
    "summary": "工作总结",
    "innovation": "主要创新点",
    "technical_solution": "技术方案",
    "test_result": "测试结果",
    "self_evaluation": "自我评价",
}


class StageEngine:
    # 管理员/导师列表的关键字可搜索字段(§9 下推 SQL)
    KEYWORD_FIELDS = (SysUser.real_name, SysUser.username, StudentProfile.student_no)

    def __init__(self, cfg: StageConfig):
        self.cfg = cfg

    @property
    def entity(self) -> str:
        """阶段 → 状态机实体名(OPENING/MIDTERM/FINAL/MATERIAL)."""
        return sm.entity_for_stage(self.cfg.stage)

    # ---------- 学生 ----------

    def _active_cycle(self, db: Session, student_id: int):
        from app.shared.cycle import get_active_cycle

        return get_active_cycle(db, student_id)

    def require_cycle(self, db: Session, student_id: int):
        """当前学年流程实例缺失时抛业务异常, 而不是让 cycle.id 触发 AttributeError(D8)."""
        cycle = self._active_cycle(db, student_id)
        if cycle is None:
            raise BusinessException("当前没有进行中的毕业设计流程实例, 请先完成选题")
        return cycle

    def _cycle_report(self, db: Session, student_id: int, *, lock: bool = False):
        if lock:
            # 首次保存尚无材料行可锁。先按学生串行化，再读取当前学年和最新材料。
            db.scalar(select(StudentProfile.id).where(StudentProfile.id == student_id).with_for_update())
        cycle = self._active_cycle(db, student_id)
        if cycle is None:
            return None, None
        stmt = select(self.cfg.model).where(self.cfg.model.cycle_id == cycle.id)
        if lock:
            stmt = stmt.with_for_update().execution_options(populate_existing=True)
        report = db.execute(stmt).scalar_one_or_none()
        if report is not None and report.student_id != student_id:
            raise ConflictException("阶段材料与当前学生不一致，请联系管理员核对")
        return cycle, report

    def get_report(self, db: Session, student_id: int):
        return self._cycle_report(db, student_id)[1]

    def review_input(self, db: Session, student_id: int):
        """预审期间允许继续编辑。复用保存时的校验值防止旧版结论回填。"""
        cycle, report = self._cycle_report(db, student_id)
        return report, self._draft_key(student_id, cycle, report)

    def _draft_key(self, student_id: int, cycle, report) -> str:
        """版本号只在提交时增长。草稿内容、归属和状态也参与校验，覆盖首次保存和撤回。"""
        data = [
            student_id, self.cfg.stage.value,
            (cycle.id, cycle.teacher_id, cycle.topic_id) if cycle else None,
            (report.id, report.status, report.current_version, report.teacher_id, report.topic_id, report.file_id,
             [getattr(report, key) for key in self.cfg.fields]) if report else None,
        ]
        return hashlib.sha256(json.dumps(data).encode()).hexdigest()

    def _student_write(self, db: Session, student_id: int, expected_draft: str | None):
        cycle, report = self._cycle_report(db, student_id, lock=True)
        if report and report.file_id and not expected_draft:
            raise ConflictException("请刷新后核对当前报告原件")
        if expected_draft is not None and self._draft_key(student_id, cycle, report) != expected_draft:
            raise ConflictException("阶段材料已发生变化，本次操作未生效。请核对最新内容。")
        return cycle, report

    def _save_result(self, db: Session, student_id: int) -> dict:
        # 仍持锁时读取本次实际写入的内容，防止相邻窗口的草稿混入随后提交的校验值。
        db.flush()
        result = self.student_view(db, student_id)
        result["review_history"] = self.review_history(db, student_id, result["id"])
        db.commit()
        return result

    def _previous_draft(self, db: Session, report) -> SysFile | None:
        if (not report or report.status != "DRAFT" or report.current_version or
                not report.previous_draft_file_id or not report.file_id):
            return None
        return db.scalar(
            select(SysFile).join(StudentProfile, StudentProfile.user_id == SysFile.uploader_id)
            .where(StudentProfile.id == report.student_id, SysFile.id == report.previous_draft_file_id,
                   SysFile.id < report.file_id, SysFile.deleted_at.is_(None), SysFile.business_type.is_(None),
                   SysFile.business_id.is_(None))
        )

    def student_draft_diff(self, db: Session, student_id: int, expected_draft: str) -> dict:
        cycle, report = self._cycle_report(db, student_id)
        if not report or self._draft_key(student_id, cycle, report) != expected_draft:
            raise ConflictException("材料已更新，请刷新后重新选择版本")
        before = self._previous_draft(db, report)
        if not before:
            raise ResourceNotFoundException("上一份未送审草稿已不可用，请刷新页面")
        after = db.get(SysFile, report.file_id)
        if (not after or after.deleted_at or after.uploader_id != before.uploader_id or
                after.business_type != "STAGE_" + self.cfg.stage.value or after.business_id != report.id):
            raise ResourceNotFoundException("当前草稿不可用，请刷新页面")
        return compare_files(before, after)

    def student_view(self, db: Session, student_id: int) -> dict:
        cycle, report = self._cycle_report(db, student_id)
        status = report.status if report is not None else "NOT_SUBMITTED"
        editable = status in EDITABLE_STATUSES
        access = GraduationWorkflowService.stage_access(db, student_id, self.cfg.stage) if editable else {}
        reason = access.get("edit_block_reason")
        actions = [] if reason else sm.allowed_actions(self.entity, status)
        if access.get("submission_block"):
            actions = [action for action in actions if action != "submit"]
        permissions = {
            **access,
            "draft_key": self._draft_key(student_id, cycle, report),
            "cycle_id": report.cycle_id if report is not None else (cycle.id if cycle else None),
            "can_edit": editable and reason is None,
            "can_withdraw": status == "SUBMITTED",
            "edit_block_reason": reason,
            "allowed_actions": actions,
            "deadline_info": ProgressService.stage_deadline_info(db, self.cfg.stage.value),
        }
        if report is None:
            return {"status": status, "status_cn": STATUS_CN[status], "can_submit": False, "content": {}, "file": None, **permissions}
        data = {f: getattr(report, f) for f in self.cfg.fields}
        data["id"] = report.id
        data["title"] = getattr(report, "title", None)
        revision = revision_for(db, self.cfg, report) if editable else None
        return {
            "previous_draft": describe(self._previous_draft(db, report)),
            "file": describe(db.get(SysFile, report.file_id)) if report.file_id else None,
            "has_file_text": bool(report.file_text),
            "revision": revision.public() if revision else None,
            "id": report.id, "status": report.status, "status_cn": STATUS_CN.get(report.status, report.status),
            **permissions, "can_submit": bool(report.file_id) and permissions["can_edit"] and "submit" in actions,
            "review_comment": report.review_comment,
            "submitted_at": report.submitted_at.isoformat() if report.submitted_at else None,
            "reviewed_at": report.reviewed_at.isoformat() if report.reviewed_at else None,
            "current_version": report.current_version,
            "content": data,
        }

    def _ensure_editable(self, report) -> None:
        if report is not None and report.status not in EDITABLE_STATUSES:
            raise BusinessException(f"当前状态为「{STATUS_CN.get(report.status)}」，无法替换文件")

    def student_save(self, db: Session, student_id: int, payload: dict, as_draft: bool = True,
                     *, expected_draft: str | None = None):
        """保存草稿. 阶段前置校验在后端强制执行, 状态变更一律走 transition()."""
        cycle, report = self._student_write(db, student_id, expected_draft)
        self.cfg.require_check(db, student_id)
        if cycle is None:
            raise ConflictException("毕业流程已切换，请核对当前学年的阶段材料")
        self._ensure_editable(report)
        if report and report.file_id:
            raise ConflictException("文件报告请通过上传原件更新")
        clean = {k: v for k, v in payload.items() if k in self.cfg.fields and v is not None}
        actor = Actor.student(student_id)
        if report is None:
            sel = self._selection(db, student_id)
            # A1: 新建对象必须显式给初始状态; 依赖列默认值要等 flush 之后才可见,
            # 旧代码在此判断 status in ("NOT_SUBMITTED",) 永远不成立, 草稿态不可达。
            report = self.cfg.model(student_id=student_id, cycle_id=cycle.id,
                                    topic_id=sel.topic_id, teacher_id=sel.teacher_id,
                                    status="NOT_SUBMITTED", **clean)
            db.add(report)
            db.flush()
        else:
            for k, v in clean.items():
                setattr(report, k, v)
        if as_draft:
            sm.transition(db, self.entity, report, "save", actor)
        return self._save_result(db, student_id)

    def submission_version(self, report):
        """已提交报告的版本快照。正常提交与初始化演示历史均使用该阶段的字段清单。"""
        content = {f: getattr(report, f) for f in self.cfg.fields}
        if hasattr(report, "title"):
            content["title"] = report.title
        if report.file_id:
            content = {"file_text": report.file_text or ""}
        return self.cfg.version_model(
            **{self.cfg.version_fk: report.id}, file_id=report.file_id,
            version_no=report.current_version,
            content_json=json.dumps(content, ensure_ascii=False),
            submitted_at=report.submitted_at,
        )

    def student_submit(self, db: Session, student_id: int, user_id: int, *, expected_draft: str | None = None,
                       require_file: bool = False):
        from app.shared.events import push_notification
        from app.shared.task_policy import ensure_task_submission_open

        cycle, report = self._student_write(db, student_id, expected_draft)
        self.cfg.require_check(db, student_id)
        ensure_task_submission_open(db, student_id, self.cfg.stage.value)
        if cycle is None:
            raise ConflictException("毕业流程已切换，请核对当前学年的阶段材料")
        if report is None or (require_file and not report.file_id):
            raise StageValidationException(f"请先上传{self.cfg.label}原件")
        self._ensure_editable(report)
        if report.file_id:
            verify_file(db, self.cfg, report, user_id=user_id)
        else:
            # 仅兼容历史表单的内部操作。学生送审接口必须携带已上传的原件。
            missing = [f for f in self.cfg.required_fields if not (getattr(report, f) or "").strip()]
            if missing:
                raise BusinessException(f"以下必填项为空: {', '.join(missing)}")

        # 状态 / 版本号 / submitted_at / 留痕统一由状态机处理(§3 原则 1)
        sm.transition(db, self.entity, report, "submit", Actor.student(student_id, user_id))

        report.previous_draft_file_id = None
        # 版本快照: 不覆盖历史材料
        db.add(self.submission_version(report))
        db.flush()
        ProgressService.recompute(db, student_id, cycle_id=report.cycle_id)

        teacher_user_id = db.execute(
            select(TeacherProfile.user_id).where(TeacherProfile.id == report.teacher_id)
        ).scalar()
        student_name = db.execute(
            select(SysUser.real_name).join(StudentProfile, StudentProfile.user_id == SysUser.id)
            .where(StudentProfile.id == student_id)
        ).scalar()
        push_notification(db, user_id=teacher_user_id, type="REVIEW_RESULT",
                          title=f"{self.cfg.label}待审核: {student_name}",
                          content=f"学生 {student_name} 提交了{self.cfg.label} v{report.current_version}, 请及时审核",
                          business_type=self.cfg.business_type.value, business_id=report.id)
        return self._save_result(db, student_id)

    def student_withdraw(self, db: Session, student_id: int, user_id: int, *, expected_draft: str | None = None):
        """学生撤回待审核的阶段材料为草稿，便于修改后重新提交."""

        _, report = self._student_write(db, student_id, expected_draft)
        if report is None:
            raise BusinessException(f"尚未提交{self.cfg.label}，无需撤回")
        sm.transition(db, self.entity, report, "withdraw", Actor.student(student_id, user_id))
        ProgressService.recompute(db, student_id, cycle_id=getattr(report, "cycle_id", None))
        return self._save_result(db, student_id)

    def student_versions(self, db: Session, student_id: int) -> list[dict]:
        report = self.get_report(db, student_id)
        if report is None:
            return []
        return self.report_versions(db, report.id)

    def report_versions(self, db: Session, report_id: int) -> list[dict]:
        """读取指定阶段报告的全部历史提交版本(按版本号倒序)."""
        rows = db.execute(
            select(self.cfg.version_model)
            .where(getattr(self.cfg.version_model, self.cfg.version_fk) == report_id)
            .order_by(self.cfg.version_model.version_no.desc())
        ).scalars().all()
        files = self._files(db, rows)
        return [
            {
                "id": v.id, "file": files.get(v.file_id),
                "version_no": v.version_no,
                "content": json.loads(v.content_json) if v.content_json and not v.file_id else {},
                "submitted_at": v.submitted_at.isoformat() if v.submitted_at else None,
            }
            for v in rows
        ]

    def student_diff(self, db: Session, student_id: int, from_v: int, to_v: int, *,
                     expected_draft: str | None, aligned: bool) -> dict:
        cycle, report = self._cycle_report(db, student_id)
        if report is None and not aligned and not expected_draft and to_v:
            return {"fields": [], "changed_fields_count": 0}
        if report is None or (expected_draft and self._draft_key(student_id, cycle, report) != expected_draft):
            raise ConflictException("材料已更新，请刷新后重新选择版本")
        if to_v == 0:
            # 0 只在学生读接口代表未提交的新原件，不生成版本，也不让审核接口读取草稿。
            if not expected_draft or report.status not in EDITABLE_STATUSES or not report.file_id:
                raise BusinessException("请选择当前学生的未提交原件")
            return self.diff_versions(db, report.id, from_v, 0, aligned=True, draft=report)
        return self.diff_versions(db, report.id, from_v, to_v, aligned=aligned)

    def diff_versions(self, db: Session, report_id: int, from_v: int, to_v: int, *,
                      aligned: bool = False, draft=None) -> dict:
        """两版都按同一报告主键读取，草稿仅由学生本人带当前校验值请求。"""
        if from_v == to_v:
            raise BusinessException("请选择两个不同的版本")
        rows = db.execute(
            select(self.cfg.version_model)
            .where(
                getattr(self.cfg.version_model, self.cfg.version_fk) == report_id,
                self.cfg.version_model.version_no.in_((from_v, to_v)),
            )
        ).scalars().all()
        by_no = {v.version_no: v for v in rows}
        if draft is not None and draft.id == report_id and to_v == 0:
            by_no[0] = self.submission_version(draft)
            by_no[0].submitted_at = None
            rows.append(by_no[0])
        if from_v not in by_no or to_v not in by_no:
            raise ResourceNotFoundException(f"版本 v{from_v} 或 v{to_v} 不存在")
        old_data = json.loads(by_no[from_v].content_json or "{}")
        new_data = json.loads(by_no[to_v].content_json or "{}")

        truncated = False
        if any(v.file_id for v in rows):
            files = {f.id: f for f in db.scalars(select(SysFile).where(
                SysFile.id.in_([v.file_id for v in rows if v.file_id]), SysFile.deleted_at.is_(None)))}
            for snapshot, data in ((by_no[from_v], old_data), (by_no[to_v], new_data)):
                if not snapshot.file_id:
                    continue
                file = files.get(snapshot.file_id)
                data["file_name"] = file.original_name if file else "原件不可用"
                if aligned and file and file.business_type == "STAGE_" + self.cfg.stage.value and file.business_id == report_id:
                    data["file_text"], limited = comparison_text(file, data.get("file_text"))
                    truncated |= limited
        fields = [] if all(v.file_id for v in rows) else self.cfg.fields
        return {
            **compare_fields(old_data, new_data, labels=FIELD_LABELS_CN, fields=fields, aligned=aligned,
                             truncated=truncated),
            "from_version": from_v,
            "to_version": to_v,
            "from_submitted_at": by_no[from_v].submitted_at.isoformat() if by_no[from_v].submitted_at else None,
            "to_submitted_at": by_no[to_v].submitted_at.isoformat() if by_no[to_v].submitted_at else None,
        }

    def _selection(self, db: Session, student_id: int):

        return GraduationWorkflowService.require_selection_approved(db, student_id)

    # ---------- 教师/管理员 ----------

    @staticmethod
    def _files(db: Session, rows: list) -> dict:
        ids = {r.file_id for r in rows if r.file_id}
        return {f.id: describe(f) for f in db.scalars(select(SysFile).where(SysFile.id.in_(ids)))} if ids else {}

    def _list_items(self, db: Session, reports: list) -> list[dict]:
        if not reports:
            return []
        students = {sid: (name, number) for sid, name, number in db.execute(
            select(StudentProfile.id, SysUser.real_name, StudentProfile.student_no)
            .join(SysUser, SysUser.id == StudentProfile.user_id)
            .where(StudentProfile.id.in_({r.student_id for r in reports}))
        )}
        teachers = {tid: name for tid, name in db.execute(
            select(TeacherProfile.id, SysUser.real_name).join(SysUser, SysUser.id == TeacherProfile.user_id)
            .where(TeacherProfile.id.in_({r.teacher_id for r in reports if r.teacher_id}))
        )}
        files = self._files(db, [r for r in reports if r.status != "DRAFT"])
        return [{**self._list_item(r, *students.get(r.student_id, (None, None)), teachers.get(r.teacher_id)),
                 "file": files.get(r.file_id), "file_draft": bool(r.file_id and r.status == "DRAFT"),
                 "has_file_text": bool(r.file_id and r.status != "DRAFT" and r.file_text)}
                for r in reports]

    def _list_item(self, report, student_name, student_no, teacher_name) -> dict:
        content = {f: getattr(report, f) for f in self.cfg.fields}
        if hasattr(report, "title"):
            content["title"] = report.title
        return {
            "id": report.id, "student_id": report.student_id,
            "student_name": student_name,
            "student_no": student_no,
            "teacher_id": report.teacher_id, "teacher_name": teacher_name,
            "cycle_id": getattr(report, "cycle_id", None),
            "score": None,  # 兼容旧字段，审核页不暴露历史终期表中的成绩。
            "status": report.status,
            "status_cn": STATUS_CN.get(report.status, report.status),
            "current_version": report.current_version,
            "submitted_at": report.submitted_at.isoformat() if report.submitted_at else None,
            "reviewed_at": report.reviewed_at.isoformat() if report.reviewed_at else None,
            "review_comment": report.review_comment,
            "content": content,
        }

    def review_detail(self, db: Session, view: ReviewView) -> dict:
        report = view.report
        item = self._list_items(db, [report])[0]
        item["can_edit"] = view.can_edit
        item["is_examiner"] = view.is_examiner
        item["review_history"] = self.review_history(db, report.student_id, report_id=report.id)
        if view.can_edit and not view.is_examiner and report.status == "SUBMITTED":
            revision = revision_for(db, self.cfg, report)
            item["revision"] = revision.public() if revision else None
        return item

    def _list_stmt(self):
        """列表基础语句: 学生/教师姓名用于关键字过滤与展示(§9 全部下推 SQL)."""
        return (
            select(self.cfg.model)
            .outerjoin(StudentProfile, StudentProfile.id == self.cfg.model.student_id)
            .outerjoin(SysUser, SysUser.id == StudentProfile.user_id)
            .order_by(self.cfg.model.id.desc())
        )

    def review_page(self, db: Session, status: str | None, page: int, page_size: int, keyword: str | None,
                    *, filters: list, date_from: str | None = None, date_to: str | None = None,
                    include_summary: bool = False, pending_first: bool = False) -> dict:
        return review_page(
            db, self._list_stmt(), self.cfg.model, self._list_items, filters=filters,
            page=page, page_size=page_size, status=status, keyword=keyword, keyword_fields=self.KEYWORD_FIELDS,
            timestamp=self.cfg.model.submitted_at, date_from=date_from, date_to=date_to,
            include_summary=include_summary, pending_first=pending_first,
        )

    def teacher_list(self, db: Session, teacher_profile_id: int, status: str | None,
                     page: int, page_size: int, keyword: str | None = None):
        data = self.review_page(db, status, page, page_size, keyword,
                                filters=[self.cfg.model.teacher_id == teacher_profile_id])
        return data["items"], data["total"]

    def admin_list(self, db: Session, status: str | None, page: int, page_size: int,
                   keyword: str | None = None):
        data = self.review_page(db, status, page, page_size, keyword, filters=[])
        return data["items"], data["total"]

    # ---------- 审核读/写 ----------

    def _is_examiner(self, db: Session, cycle_id: int | None, teacher_profile_id: int | None) -> bool:
        """该 cycle 存在答辩场次的评委记录 → 允许只读查看(§8 STAGE_READ)."""
        if cycle_id is None or teacher_profile_id is None:
            return False
        from app.models.defense import DefenseAssignment, DefenseExaminer

        row = db.execute(
            select(DefenseExaminer.id)
            .join(DefenseAssignment, DefenseAssignment.session_id == DefenseExaminer.session_id)
            .where(DefenseAssignment.cycle_id == cycle_id,
                   DefenseExaminer.teacher_id == teacher_profile_id)
        ).first()
        return row is not None

    def get_for_review(self, db: Session, report_id: int, teacher_profile_id: int | None,
                       *, for_update: bool = False) -> ReviewView:
        """审核读视图.

        - 导师本人 / 管理员: can_edit=True;
        - 该 cycle 场次的答辩评委(非导师): can_edit=False 的只读视图;
        - 其他人: 记录不存在(对象级权限, 不泄露存在性)。
        for_update=True 时走 SELECT ... FOR UPDATE, 用于审核写路径(A2)。
        """
        stmt = select(self.cfg.model).where(self.cfg.model.id == report_id)
        if for_update:
            stmt = stmt.with_for_update()
        report = db.execute(stmt.execution_options(populate_existing=True)).scalar_one_or_none()
        if report is None:
            raise ResourceNotFoundException(f"{self.cfg.label}记录不存在")
        own = teacher_profile_id is not None and report.teacher_id == teacher_profile_id
        examiner = (not own) and self._is_examiner(db, getattr(report, "cycle_id", None), teacher_profile_id)
        if examiner and report.file_id:
            from app.shared.fileperm import _can_read_stage_as_examiner

            examiner = _can_read_stage_as_examiner(db, report.cycle_id, teacher_profile_id)
        if teacher_profile_id is not None and not own and not examiner:
            # 对象级权限: 教师 A 绝不能访问教师 B 学生的材料(roadmap 场景5)
            raise ResourceNotFoundException(f"{self.cfg.label}记录不存在")
        return ReviewView(report=report, can_edit=own or teacher_profile_id is None, is_examiner=examiner)

    def _resolve_action(self, approve: bool | None, comment: str | None, decision: str | None) -> str:
        """显式决策优先; 仅为旧调用方保留 approve 布尔兼容(不再靠 comment 推断新请求)."""
        if decision is not None:
            key = str(decision).strip().lower()
            if key not in REVIEW_DECISIONS:
                raise BusinessException(f"未知审核结论「{decision}」")
            return REVIEW_DECISIONS[key]
        if approve is None:
            raise BusinessException("缺少审核结论(approve/reject/request_revision)")
        if approve:
            return "approve"
        return "request_revision" if comment else "reject"

    def review(self, db: Session, report_id: int, reviewer_user_id: int, reviewer_role: str,
               approve: bool | None = None, comment: str | None = None,
               teacher_profile_id: int | None = None, score: int | None = None,
               decision: str | None = None, expected_version: int | None = None):
        """审核: approve / reject / request_revision 三个显式动作(D7).

        score 参数保留只为向后兼容, 本批起不再写入 FinalDefense.score(D6, §6 单轨评分)。
        """
        from app.shared.events import push_notification
        action = self._resolve_action(approve, comment, decision)
        view = self.get_for_review(db, report_id, teacher_profile_id, for_update=True)
        if not view.can_edit:
            raise PermissionDeniedException(f"无权审核该{self.cfg.label}")
        report = view.report
        if expected_version is not None and report.current_version != expected_version:
            raise ConflictException("学生已提交新版本，请核对修改后再审核")
        if expected_version is not None and report.status != "SUBMITTED":
            raise ConflictException("材料已撤回或已完成审核，请核对最新状态")
        if report.file_id and action == "approve":
            verify_file(db, self.cfg, report)
        if score is not None:
            log.debug("%s 审核忽略 score 参数(分数唯一真源 DefenseResult.score)", self.cfg.label)

        # 状态校验 + 条件更新 + reviewed_at/review_comment/留痕都在状态机内(A2)
        sm.transition(db, self.entity, report, action,
                      Actor.reviewer(reviewer_user_id, reviewer_role, teacher_profile_id),
                      comment=comment)

        if action == "approve":
            # A3: 显式传 cycle_id, 审核历史学年材料不会改写当前学年流程实例(内部已调 recompute)
            GraduationWorkflowService.on_stage_approved(
                db, report.student_id, self.cfg.stage, cycle_id=getattr(report, "cycle_id", None))
        else:
            ProgressService.recompute(db, report.student_id, cycle_id=getattr(report, "cycle_id", None))

        student_user_id = db.execute(
            select(StudentProfile.user_id).where(StudentProfile.id == report.student_id)
        ).scalar()
        push_notification(db, user_id=student_user_id, type="REVIEW_RESULT",
                          title=f"{self.cfg.label}审核结果",
                          content=f"您的{self.cfg.label}已{_DECISION_CN[action]}。意见: {comment or '无'}",
                          business_type=self.cfg.business_type.value, business_id=report.id)
        db.commit()
        return self._list_items(db, [report])[0]

    # ---------- 审核历史 ----------

    def review_history(self, db: Session, student_id: int, report_id: int | None = None) -> list[dict]:
        target_id = report_id
        if target_id is None:
            report = self.get_report(db, student_id)
            if report is None:
                return []
            target_id = report.id
        rows = db.execute(
            select(ReviewRecord, SysUser.real_name).outerjoin(SysUser, SysUser.id == ReviewRecord.reviewer_id).where(
                ReviewRecord.business_type == self.cfg.business_type.value,
                ReviewRecord.business_id == target_id, ReviewRecord.student_id == student_id,
            ).order_by(ReviewRecord.id)
        ).all()
        items = []
        for r, reviewer_name in rows:
            items.append({
                "action": r.action, "comment": r.comment,
                "before_status": r.before_status, "after_status": r.after_status,
                "reviewer_name": reviewer_name,
                "created_at": r.created_at.isoformat() if r.created_at else None,
            })
        return items
