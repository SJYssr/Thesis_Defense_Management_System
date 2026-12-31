"""根据 StageConfig 批量生成 学生/教师/管理员 三端路由(roadmap 六十~六十二章 API 设计).

P1-A 改造点:

- 审核请求显式携带 `decision`(approve/reject/request_revision), 不再用 comment 是否为空推断(§4/D7);
- 列表关键字过滤下推 SQL: 由 `shared.query.paginate` 完成, total 与过滤结果口径一致(§9/D10);
- 审核读接口区分"可写视图"与"评委只读视图", 响应新增 `can_edit` / `is_examiner` 两个可选字段(§8)。
"""
import io
from typing import Annotated, Literal
from urllib.parse import quote

from fastapi import APIRouter, Depends, Form, Query, UploadFile
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.exceptions import BusinessException, ResourceNotFoundException
from app.core.permissions import CurrentUser, require_admin, require_student, require_teacher
from app.core.response import ResponseUtil
from app.db.session import get_db
from app.modules.stages.engine import StageConfig, StageEngine
from app.modules.stages.files import upload_report
from app.shared.doc_export import build_stage_report_docx

STAGE_STATUS_CN = {
    "DRAFT": "草稿", "SUBMITTED": "待审核", "APPROVED": "已通过",
    "REJECTED": "已驳回", "RESUBMIT_REQUIRED": "需修改重交",
}


def _stage_docx_response(db: Session, cfg: StageConfig, report) -> StreamingResponse:
    from app.models.business import GraduationCycle, GraduationTopic
    from app.models.system import ReviewRecord
    from app.models.user import ClassInfo, College, Major, StudentProfile, SysUser, TeacherProfile
    from app.shared import sysconfig

    if report.file_id:
        raise BusinessException("该报告为上传的原件，请直接预览或下载原文件")
    sp = db.get(StudentProfile, report.student_id)
    stu_u = db.get(SysUser, sp.user_id) if sp else None
    tp = db.get(TeacherProfile, report.teacher_id) if report.teacher_id else None
    tea_u = db.get(SysUser, tp.user_id) if tp else None
    topic = db.get(GraduationTopic, report.topic_id) if report.topic_id else None
    cycle = db.get(GraduationCycle, report.cycle_id) if report.cycle_id else None
    college_name = db.scalar(select(College.name).where(College.id == sp.college_id)) if sp and sp.college_id else None
    major_name = db.scalar(select(Major.name).where(Major.id == sp.major_id)) if sp and sp.major_id else None
    class_name = db.scalar(select(ClassInfo.name).where(ClassInfo.id == sp.class_id)) if sp and sp.class_id else None
    school_name = (sysconfig.get_all(db).get("school_name") or "").strip()
    last_review = db.execute(
        select(ReviewRecord.comment)
        .where(
            ReviewRecord.business_type == cfg.business_type.value,
            ReviewRecord.business_id == report.id,
            ReviewRecord.action.in_(("APPROVE", "REJECT", "RETURN")),
        )
        .order_by(ReviewRecord.id.desc())
        .limit(1)
    ).scalar_one_or_none()
    ctx = {
        "school_name": school_name,
        "academic_year": cycle.academic_year if cycle else "",
        "student_name": stu_u.real_name if stu_u else "",
        "student_no": sp.student_no if sp else "",
        "college_name": college_name,
        "major_name": major_name,
        "class_name": class_name,
        "teacher_name": tea_u.real_name if tea_u else "",
        "teacher_title": tp.title if tp else "",
        "topic_title": topic.title if topic else "",
    }
    content_map = {f: getattr(report, f, "") for f in cfg.fields}
    data = build_stage_report_docx(
        cfg.stage.value,
        cfg.label,
        ctx,
        content_map,
        STAGE_STATUS_CN.get(report.status, report.status),
        submitted_at=getattr(report, "submitted_at", None),
        reviewed_at=getattr(report, "reviewed_at", None),
        review_comment=last_review,
    )
    fname = f"{cfg.label}_{ctx['student_no'] or report.id}_{ctx['student_name'] or ''}.docx"
    return StreamingResponse(
        io.BytesIO(data),
        media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(fname)}"},
    )

REVIEW_DECISION = Literal["approve", "reject", "request_revision"]


class ReviewRequest(BaseModel):
    expected_version: int | None = Field(default=None, ge=0, description="打开审核页时看到的提交版本")
    comment: str | None = Field(default=None, max_length=500)
    score: int | None = Field(default=None, ge=0, le=100, description="终期评分(已废弃, 仅兼容旧调用)")
    decision: REVIEW_DECISION | None = Field(
        default=None, description="审核结论: approve/reject/request_revision; 缺省时按端点语义取值")


def make_student_router(cfg: StageConfig, path: str) -> APIRouter:
    engine = StageEngine(cfg)
    router = APIRouter(prefix=f"/student/{path}", tags=[f"{cfg.label}-Student"])

    @router.get("")
    def view(user: CurrentUser = Depends(require_student), db: Session = Depends(get_db)):
        data = engine.student_view(db, user.profile_id)
        data["review_history"] = engine.review_history(db, user.profile_id, data["id"]) if data.get("id") else []
        return ResponseUtil.success(data)

    @router.post("")
    def save(file: UploadFile, expected_draft: Annotated[str, Form(pattern=r"^[0-9a-f]{64}$")],
             user: CurrentUser = Depends(require_student), db: Session = Depends(get_db)):
        """上传或替换本阶段报告原件。携带当前 draft_key，返回草稿及可预览文件。确认后另行提交审核。"""
        return ResponseUtil.success(upload_report(db, engine, user, file, expected_draft))

    @router.post("/submit")
    def submit(user: CurrentUser = Depends(require_student), db: Session = Depends(get_db),
               expected_draft: Annotated[str | None, Query(pattern=r"^[0-9a-f]{64}$")] = None):
        return ResponseUtil.success(engine.student_submit(db, user.profile_id, user.id, expected_draft=expected_draft,
                                                           require_file=True))

    @router.post("/withdraw")
    def withdraw(user: CurrentUser = Depends(require_student), db: Session = Depends(get_db),
                 expected_draft: Annotated[str | None, Query(pattern=r"^[0-9a-f]{64}$")] = None):
        info = engine.student_withdraw(db, user.profile_id, user.id, expected_draft=expected_draft)
        return ResponseUtil.success(info, message="已撤回为草稿，可替换文件后重新提交")

    @router.get("/versions")
    def versions(user: CurrentUser = Depends(require_student), db: Session = Depends(get_db)):
        return ResponseUtil.success(engine.student_versions(db, user.profile_id))

    @router.get("/draft-diff")
    def draft_diff(expected_draft: Annotated[str, Query(pattern=r"^[0-9a-f]{64}$")],
                   user: CurrentUser = Depends(require_student), db: Session = Depends(get_db)):
        return ResponseUtil.success(engine.student_draft_diff(db, user.profile_id, expected_draft))

    @router.get("/diff")
    def diff(from_v: int = Query(..., ge=1), to_v: int = Query(..., ge=0),
             user: CurrentUser = Depends(require_student), db: Session = Depends(get_db),
             aligned: bool = False,
             expected_draft: Annotated[str | None, Query(pattern=r"^[0-9a-f]{64}$")] = None):
        return ResponseUtil.success(engine.student_diff(db, user.profile_id, from_v, to_v,
                                                        expected_draft=expected_draft, aligned=aligned))

    @router.get("/export-docx")
    def export_docx(user: CurrentUser = Depends(require_student), db: Session = Depends(get_db)):
        report = engine.get_report(db, user.profile_id)
        if report is None:
            raise ResourceNotFoundException(f"尚未保存{cfg.label}，请先上传报告原件")
        return _stage_docx_response(db, cfg, report)

    return router


def make_teacher_router(cfg: StageConfig, path: str) -> APIRouter:
    engine = StageEngine(cfg)
    router = APIRouter(prefix=f"/teacher/{path}", tags=[f"{cfg.label}-Teacher"])

    @router.get("")
    def list_reports(status: str | None = None, page: int = Query(1, ge=1), page_size: int = Query(20, ge=1, le=100),
                     keyword: str | None = None,
                     user: CurrentUser = Depends(require_teacher), db: Session = Depends(get_db),
                     date_from: str | None = None, date_to: str | None = None,
                     include_summary: bool = False, pending_first: bool = False):
        return ResponseUtil.success(engine.review_page(
            db, status, page, page_size, keyword, filters=[cfg.model.teacher_id == user.profile_id],
            date_from=date_from, date_to=date_to, include_summary=include_summary, pending_first=pending_first,
        ))

    @router.get("/{report_id}")
    def get_report(report_id: int, user: CurrentUser = Depends(require_teacher), db: Session = Depends(get_db)):
        view = engine.get_for_review(db, report_id, user.profile_id)
        return ResponseUtil.success(engine.review_detail(db, view))

    @router.get("/{report_id}/versions")
    def get_report_versions(report_id: int, user: CurrentUser = Depends(require_teacher), db: Session = Depends(get_db)):
        view = engine.get_for_review(db, report_id, user.profile_id)
        return ResponseUtil.success(engine.report_versions(db, view.report.id))

    @router.get("/{report_id}/diff")
    def diff_report(report_id: int, from_v: int = Query(..., ge=1), to_v: int = Query(..., ge=1), aligned: bool = False,
                    user: CurrentUser = Depends(require_teacher), db: Session = Depends(get_db)):
        view = engine.get_for_review(db, report_id, user.profile_id)
        return ResponseUtil.success(engine.diff_versions(db, view.report.id, from_v, to_v, aligned=aligned))

    @router.get("/{report_id}/export-docx")
    def export_report_docx(report_id: int, user: CurrentUser = Depends(require_teacher), db: Session = Depends(get_db)):
        view = engine.get_for_review(db, report_id, user.profile_id)
        return _stage_docx_response(db, cfg, view.report)

    @router.post("/{report_id}/approve")
    def approve(report_id: int, body: ReviewRequest, user: CurrentUser = Depends(require_teacher),
                db: Session = Depends(get_db)):
        return ResponseUtil.success(
            engine.review(db, report_id, user.id, user.role, comment=body.comment, expected_version=body.expected_version,
                          teacher_profile_id=user.profile_id, score=body.score, decision="approve")
        )

    @router.post("/{report_id}/reject")
    def reject(report_id: int, body: ReviewRequest, user: CurrentUser = Depends(require_teacher),
               db: Session = Depends(get_db)):
        decision = "request_revision" if body.decision == "request_revision" else "reject"
        return ResponseUtil.success(
            engine.review(db, report_id, user.id, user.role, comment=body.comment, expected_version=body.expected_version,
                          teacher_profile_id=user.profile_id, decision=decision)
        )

    return router


def make_admin_router(cfg: StageConfig, path: str) -> APIRouter:
    engine = StageEngine(cfg)
    router = APIRouter(prefix=f"/admin/{path}", tags=[f"{cfg.label}-Admin"])

    @router.get("")
    def list_reports(status: str | None = None, page: int = Query(1, ge=1), page_size: int = Query(20, ge=1, le=100),
                     keyword: str | None = None,
                     _: CurrentUser = Depends(require_admin), db: Session = Depends(get_db),
                     date_from: str | None = None, date_to: str | None = None,
                     include_summary: bool = False, pending_first: bool = False):
        return ResponseUtil.success(engine.review_page(
            db, status, page, page_size, keyword, filters=[],
            date_from=date_from, date_to=date_to, include_summary=include_summary, pending_first=pending_first,
        ))

    @router.get("/{report_id}")
    def get_report(report_id: int, _: CurrentUser = Depends(require_admin), db: Session = Depends(get_db)):
        view = engine.get_for_review(db, report_id, None)
        return ResponseUtil.success(engine.review_detail(db, view))

    @router.get("/{report_id}/versions")
    def get_report_versions(report_id: int, _: CurrentUser = Depends(require_admin), db: Session = Depends(get_db)):
        view = engine.get_for_review(db, report_id, None)
        return ResponseUtil.success(engine.report_versions(db, view.report.id))

    @router.get("/{report_id}/diff")
    def diff_report(report_id: int, from_v: int = Query(..., ge=1), to_v: int = Query(..., ge=1), aligned: bool = False,
                    _: CurrentUser = Depends(require_admin), db: Session = Depends(get_db)):
        view = engine.get_for_review(db, report_id, None)
        return ResponseUtil.success(engine.diff_versions(db, view.report.id, from_v, to_v, aligned=aligned))

    @router.get("/{report_id}/export-docx")
    def export_report_docx(report_id: int, _: CurrentUser = Depends(require_admin), db: Session = Depends(get_db)):
        view = engine.get_for_review(db, report_id, None)
        return _stage_docx_response(db, cfg, view.report)

    @router.post("/{report_id}/approve")
    def approve(report_id: int, body: ReviewRequest, user: CurrentUser = Depends(require_admin),
                db: Session = Depends(get_db)):
        return ResponseUtil.success(
            engine.review(db, report_id, user.id, user.role, comment=body.comment, expected_version=body.expected_version, decision="approve")
        )

    @router.post("/{report_id}/reject")
    def reject(report_id: int, body: ReviewRequest, user: CurrentUser = Depends(require_admin),
               db: Session = Depends(get_db)):
        decision = "request_revision" if body.decision == "request_revision" else "reject"
        return ResponseUtil.success(
            engine.review(db, report_id, user.id, user.role, comment=body.comment, expected_version=body.expected_version, decision=decision)
        )

    return router
