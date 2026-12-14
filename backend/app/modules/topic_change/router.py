"""TopicChange 模块: 中途改题(题目微调)与换题(更换课题)二级审批流(G2).

流程: 学生提交(PENDING_TEACHER) -> 指导教师初审(PENDING_ADMIN) -> 教务终审(APPROVED)并原子更新业务表。
"""
from __future__ import annotations

from datetime import datetime

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.exceptions import BusinessException, PermissionDeniedException, ResourceNotFoundException
from app.core.permissions import (
    CurrentUser,
    require_admin,
    require_student,
    require_teacher,
)
from app.core.response import ResponseUtil
from app.db.session import get_db
from app.models.business import (
    FinalDefense,
    GraduationCycle,
    GraduationMaterial,
    GraduationProcess,
    GraduationTopic,
    MidtermReport,
    OpeningReport,
    TaskBook,
    TopicChangeRequest,
    TopicSelection,
)
from app.models.defense import DefenseResult
from app.models.enums import BusinessType, ResultStatus
from app.models.user import StudentProfile, SysUser, TeacherProfile
from app.shared import audit
from app.shared import state_machine as sm
from app.shared.cycle import get_active_cycle
from app.shared.events import push_notification
from app.shared.query import paginate
from app.shared.topic_capacity import close_if_full

router = APIRouter(tags=["TopicChange"])

CHANGE_TYPE_CN = {
    "TITLE_ADJUST": "题目微调",
    "TOPIC_SWITCH": "更换课题",
}
STATUS_CN = {
    "PENDING_TEACHER": "待导师初审",
    "PENDING_ADMIN": "待教务终审",
    "APPROVED": "已通过并生效",
    "REJECTED": "已驳回",
    "CANCELLED": "学生已撤回",
}


class TopicChangeCreate(BaseModel):
    change_type: str = Field(pattern="^(TITLE_ADJUST|TOPIC_SWITCH)$")
    new_topic_id: int | None = None
    new_title: str | None = Field(default=None, max_length=255)
    new_description: str | None = Field(default=None, max_length=4000)
    new_requirements: str | None = Field(default=None, max_length=4000)
    reason: str = Field(min_length=5, max_length=2000)


class TopicChangeDecision(BaseModel):
    comment: str | None = Field(default=None, max_length=500)


def _item(db: Session, req: TopicChangeRequest) -> dict:
    sp = db.get(StudentProfile, req.student_id)
    stu_u = db.get(SysUser, sp.user_id) if sp else None
    tp = db.get(TeacherProfile, req.teacher_id)
    tea_u = db.get(SysUser, tp.user_id) if tp else None
    old_topic = db.get(GraduationTopic, req.old_topic_id)
    new_topic = db.get(GraduationTopic, req.new_topic_id) if req.new_topic_id else None
    new_tea_u = None
    if new_topic and new_topic.teacher_id:
        ntp = db.get(TeacherProfile, new_topic.teacher_id)
        new_tea_u = db.get(SysUser, ntp.user_id) if ntp else None
    cycle = db.get(GraduationCycle, req.cycle_id)
    return {
        "id": req.id,
        "cycle_id": req.cycle_id,
        "academic_year": cycle.academic_year if cycle else None,
        "student_id": req.student_id,
        "student_name": stu_u.real_name if stu_u else None,
        "student_no": sp.student_no if sp else None,
        "teacher_id": req.teacher_id,
        "teacher_name": tea_u.real_name if tea_u else None,
        "old_topic_id": req.old_topic_id,
        "old_topic_title": old_topic.title if old_topic else None,
        "change_type": req.change_type,
        "change_type_cn": CHANGE_TYPE_CN.get(req.change_type, req.change_type),
        "new_topic_id": req.new_topic_id,
        "new_topic_title": new_topic.title if new_topic else req.new_title,
        "new_teacher_name": new_tea_u.real_name if new_tea_u else (tea_u.real_name if tea_u else None),
        "new_title": req.new_title,
        "new_description": req.new_description,
        "new_requirements": req.new_requirements,
        "reason": req.reason,
        "status": req.status,
        "status_cn": STATUS_CN.get(req.status, req.status),
        "teacher_comment": req.teacher_comment,
        "teacher_reviewed_at": req.teacher_reviewed_at.isoformat() if req.teacher_reviewed_at else None,
        "admin_comment": req.admin_comment,
        "admin_reviewed_at": req.admin_reviewed_at.isoformat() if req.admin_reviewed_at else None,
        "created_at": req.created_at.isoformat() if req.created_at else None,
    }


def _apply_approved_change(db: Session, req: TopicChangeRequest, admin: CurrentUser) -> None:
    """教务终审通过后的原子业务变更."""
    cycle = db.get(GraduationCycle, req.cycle_id, with_for_update=True)
    if cycle is None:
        raise BusinessException("学生毕设流程实例不存在")
    old_topic = db.get(GraduationTopic, req.old_topic_id, with_for_update=True)

    if req.change_type == "TITLE_ADJUST":
        if old_topic is None:
            raise BusinessException("原题目不存在")
        if req.new_title and req.new_title.strip():
            old_topic.title = req.new_title.strip()
        if req.new_description is not None and req.new_description.strip():
            old_topic.description = req.new_description.strip()
        if req.new_requirements is not None and req.new_requirements.strip():
            old_topic.requirements = req.new_requirements.strip()
        db.flush()
        return

    # TOPIC_SWITCH: 切换至新发布题目
    if req.new_topic_id is None:
        raise BusinessException("更换课题缺少目标题目")
    new_topic = db.get(GraduationTopic, req.new_topic_id, with_for_update=True)
    if new_topic is None or new_topic.deleted_at is not None:
        raise BusinessException("目标新题目不存在或已删除")
    if new_topic.status != "PUBLISHED" or new_topic.origin == "STUDENT":
        raise BusinessException("目标新题目当前不可选（须为已发布状态）")
    approved_cnt = db.scalar(
        select(func.count(TopicSelection.id)).where(
            TopicSelection.topic_id == new_topic.id,
            TopicSelection.status == "APPROVED",
            TopicSelection.active_flag == 1,
        )
    ) or 0
    if approved_cnt >= new_topic.max_students:
        raise BusinessException("目标新题目名额已满，无法更换")

    sel = db.execute(
        select(TopicSelection).where(
            TopicSelection.cycle_id == cycle.id,
            TopicSelection.status == "APPROVED",
            TopicSelection.active_flag == 1,
        ).with_for_update()
    ).scalar_one_or_none()
    if sel is None or sel.topic_id != req.old_topic_id or cycle.topic_id != req.old_topic_id:
        raise BusinessException("当前选题与申请时不一致，请刷新后重试")
    sel.topic_id = new_topic.id
    sel.teacher_id = new_topic.teacher_id

    cycle.topic_id = new_topic.id
    cycle.teacher_id = new_topic.teacher_id

    proc = db.execute(select(GraduationProcess).where(GraduationProcess.cycle_id == cycle.id)).scalar_one_or_none()
    if proc is not None:
        proc.topic_id = new_topic.id
        proc.teacher_id = new_topic.teacher_id

    # 同步各阶段与任务书的 topic_id / teacher_id
    for model in (TaskBook, OpeningReport, MidtermReport, FinalDefense, GraduationMaterial):
        row = db.execute(select(model).where(model.cycle_id == cycle.id)).scalar_one_or_none()
        if row is not None:
            row.topic_id = new_topic.id
            row.teacher_id = new_topic.teacher_id

    db.flush()
    # 新题目若满员则走状态机关闭; 原题目若之前已关闭且现有名额则重新开放
    close_if_full(db, new_topic, approved_cnt + 1, admin)
    # 自拟课题专属原申报人。换题后也不能公开给其他学生。
    if old_topic is not None and old_topic.origin != "STUDENT" and old_topic.status == "CLOSED":
        old_cnt = db.scalar(
            select(func.count(TopicSelection.id)).where(
                TopicSelection.topic_id == old_topic.id,
                TopicSelection.status == "APPROVED",
                TopicSelection.active_flag == 1,
            )
        ) or 0
        if old_cnt < old_topic.max_students:
            sm.transition(db, sm.TOPIC, old_topic, "reopen", admin)


# ---------- 学生 ----------

@router.get("/student/topic-changes")
def student_list_changes(user: CurrentUser = Depends(require_student), db: Session = Depends(get_db)):
    rows = db.execute(
        select(TopicChangeRequest)
        .where(TopicChangeRequest.student_id == user.profile_id)
        .order_by(TopicChangeRequest.id.desc())
    ).scalars().all()
    return ResponseUtil.success([_item(db, r) for r in rows])


@router.post("/student/topic-changes")
def student_create_change(
    body: TopicChangeCreate,
    user: CurrentUser = Depends(require_student),
    db: Session = Depends(get_db),
):
    cycle = get_active_cycle(db, user.profile_id)
    if cycle is None or cycle.topic_id is None or cycle.teacher_id is None:
        raise BusinessException("尚未确认有效选题，请先前往题目中心选题")
    published_final = db.scalar(
        select(DefenseResult.id).where(
            DefenseResult.cycle_id == cycle.id,
            DefenseResult.stage == "FINAL",
            DefenseResult.status == ResultStatus.PUBLISHED.value,
        )
    )
    if published_final is not None:
        raise BusinessException("终期正式答辩结论已发布，不允许再申请换题或改题")
    active_req = db.scalar(
        select(TopicChangeRequest.id).where(
            TopicChangeRequest.cycle_id == cycle.id,
            TopicChangeRequest.status.in_(("PENDING_TEACHER", "PENDING_ADMIN")),
        )
    )
    if active_req is not None:
        raise BusinessException("您已有正在审批中的换题/改题申请，请等待处理或撤回后再提交")

    if body.change_type == "TITLE_ADJUST":
        if not (body.new_title or "").strip() or len(body.new_title.strip()) < 4:
            raise BusinessException("题目微调须填写至少 4 字的新题目名称")
        new_topic_id = None
        new_title = body.new_title.strip()
    else:
        if not body.new_topic_id:
            raise BusinessException("更换课题须选择目标新题目")
        if body.new_topic_id == cycle.topic_id:
            raise BusinessException("目标新题目与当前题目相同")
        target = db.get(GraduationTopic, body.new_topic_id)
        if target is None or target.deleted_at is not None or target.status != "PUBLISHED" or target.origin == "STUDENT":
            raise BusinessException("所选目标课题不存在或已满额不可选")
        new_topic_id = target.id
        new_title = target.title

    req = TopicChangeRequest(
        cycle_id=cycle.id,
        student_id=user.profile_id,
        teacher_id=cycle.teacher_id,
        old_topic_id=cycle.topic_id,
        change_type=body.change_type,
        new_topic_id=new_topic_id,
        new_title=new_title,
        new_description=(body.new_description or "").strip() or None,
        new_requirements=(body.new_requirements or "").strip() or None,
        reason=body.reason.strip(),
        status="PENDING_TEACHER",
    )
    db.add(req)
    db.flush()

    teacher_uid = db.scalar(select(TeacherProfile.user_id).where(TeacherProfile.id == cycle.teacher_id))
    if teacher_uid:
        push_notification(
            db, user_id=teacher_uid, type="REVIEW_REMINDER",
            title=f"学生提交{CHANGE_TYPE_CN[body.change_type]}申请",
            content=f"{user.real_name} 申请{CHANGE_TYPE_CN[body.change_type]}（拟变更至《{new_title}》），请尽快初审。",
            business_type=BusinessType.TOPIC_CHANGE.value, business_id=req.id,
        )
    audit.record(db, user, "TOPIC_CHANGE", "SUBMIT_TOPIC_CHANGE", commit=False,
                 detail={"request_id": req.id, "change_type": body.change_type, "new_topic_id": new_topic_id})
    db.commit()
    return ResponseUtil.success(_item(db, req), message="申请已提交，等待指导教师初审")


@router.post("/student/topic-changes/{request_id}/cancel")
def student_cancel_change(
    request_id: int,
    user: CurrentUser = Depends(require_student),
    db: Session = Depends(get_db),
):
    req = db.get(TopicChangeRequest, request_id, with_for_update=True)
    if req is None or req.student_id != user.profile_id:
        raise ResourceNotFoundException("变更申请不存在")
    sm.transition(db, sm.TOPIC_CHANGE, req, "cancel", user)
    audit.record(db, user, "TOPIC_CHANGE", "CANCEL_TOPIC_CHANGE", commit=False, detail={"request_id": req.id})
    db.commit()
    return ResponseUtil.success(_item(db, req), message="申请已撤回")


# ---------- 导师初审 ----------

@router.get("/teacher/topic-changes")
def teacher_list_changes(
    status: str | None = None,
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    user: CurrentUser = Depends(require_teacher),
    db: Session = Depends(get_db),
):
    conds = [TopicChangeRequest.teacher_id == user.profile_id]
    if status:
        conds.append(TopicChangeRequest.status == status)
    rows, total = paginate(
        db, select(TopicChangeRequest).order_by(TopicChangeRequest.id.desc()),
        filters=conds, page=page, size=page_size,
    )
    return ResponseUtil.page([_item(db, r) for r in rows], total, page, page_size)


@router.post("/teacher/topic-changes/{request_id}/approve")
def teacher_approve_change(
    request_id: int,
    body: TopicChangeDecision,
    user: CurrentUser = Depends(require_teacher),
    db: Session = Depends(get_db),
):
    req = db.get(TopicChangeRequest, request_id, with_for_update=True)
    if req is None:
        raise ResourceNotFoundException("变更申请不存在")
    if req.teacher_id != user.profile_id:
        raise PermissionDeniedException("仅指导教师可初审本人学生的换题/改题申请")
    req.teacher_comment = (body.comment or "").strip() or "同意提交教务终审"
    req.teacher_reviewed_at = datetime.now()
    sm.transition(db, sm.TOPIC_CHANGE, req, "teacher_approve", user, comment=req.teacher_comment)
    stu_uid = db.scalar(select(StudentProfile.user_id).where(StudentProfile.id == req.student_id))
    if stu_uid:
        push_notification(
            db, user_id=stu_uid, type="REVIEW_RESULT",
            title=f"{CHANGE_TYPE_CN.get(req.change_type, '题目变更')}导师初审已通过",
            content="指导教师已同意您的变更申请，现已流转至教务处终审。",
            business_type=BusinessType.TOPIC_CHANGE.value, business_id=req.id,
        )
    audit.record(db, user, "TOPIC_CHANGE", "TEACHER_APPROVE_CHANGE", commit=False, detail={"request_id": req.id})
    db.commit()
    return ResponseUtil.success(_item(db, req), message="已同意并提交教务终审")


@router.post("/teacher/topic-changes/{request_id}/reject")
def teacher_reject_change(
    request_id: int,
    body: TopicChangeDecision,
    user: CurrentUser = Depends(require_teacher),
    db: Session = Depends(get_db),
):
    req = db.get(TopicChangeRequest, request_id, with_for_update=True)
    if req is None:
        raise ResourceNotFoundException("变更申请不存在")
    if req.teacher_id != user.profile_id:
        raise PermissionDeniedException("仅指导教师可初审本人学生的换题/改题申请")
    comment = (body.comment or "").strip()
    req.teacher_comment = comment
    req.teacher_reviewed_at = datetime.now()
    sm.transition(db, sm.TOPIC_CHANGE, req, "teacher_reject", user, comment=comment)
    stu_uid = db.scalar(select(StudentProfile.user_id).where(StudentProfile.id == req.student_id))
    if stu_uid:
        push_notification(
            db, user_id=stu_uid, type="REVIEW_RESULT",
            title=f"{CHANGE_TYPE_CN.get(req.change_type, '题目变更')}申请被导师驳回",
            content=f"驳回原因：{comment}",
            business_type=BusinessType.TOPIC_CHANGE.value, business_id=req.id,
        )
    audit.record(db, user, "TOPIC_CHANGE", "TEACHER_REJECT_CHANGE", commit=False, detail={"request_id": req.id})
    db.commit()
    return ResponseUtil.success(_item(db, req), message="已驳回申请")


# ---------- 教务终审 ----------

@router.get("/admin/topic-changes")
def admin_list_changes(
    status: str | None = None,
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    _: CurrentUser = Depends(require_admin),
    db: Session = Depends(get_db),
):
    conds = []
    if status:
        conds.append(TopicChangeRequest.status == status)
    rows, total = paginate(
        db, select(TopicChangeRequest).order_by(TopicChangeRequest.id.desc()),
        filters=conds, page=page, size=page_size,
    )
    return ResponseUtil.page([_item(db, r) for r in rows], total, page, page_size)


@router.post("/admin/topic-changes/{request_id}/approve")
def admin_approve_change(
    request_id: int,
    body: TopicChangeDecision,
    user: CurrentUser = Depends(require_admin),
    db: Session = Depends(get_db),
):
    req = db.get(TopicChangeRequest, request_id, with_for_update=True)
    if req is None:
        raise ResourceNotFoundException("变更申请不存在")
    req.admin_comment = (body.comment or "").strip() or "教务终审通过"
    req.admin_reviewed_by = user.id
    req.admin_reviewed_at = datetime.now()
    _apply_approved_change(db, req, user)
    sm.transition(db, sm.TOPIC_CHANGE, req, "admin_approve", user, comment=req.admin_comment)
    stu_uid = db.scalar(select(StudentProfile.user_id).where(StudentProfile.id == req.student_id))
    if stu_uid:
        push_notification(
            db, user_id=stu_uid, type="REVIEW_RESULT",
            title=f"{CHANGE_TYPE_CN.get(req.change_type, '题目变更')}已获教务终审通过",
            content=f"您的课题已更新为《{req.new_title or ''}》，请及时确认任务书与后续阶段材料。",
            business_type=BusinessType.TOPIC_CHANGE.value, business_id=req.id,
        )
    audit.record(db, user, "TOPIC_CHANGE", "ADMIN_APPROVE_CHANGE", commit=False,
                 detail={"request_id": req.id, "change_type": req.change_type, "cycle_id": req.cycle_id})
    db.commit()
    return ResponseUtil.success(_item(db, req), message="终审已通过，课题变更已生效")


@router.post("/admin/topic-changes/{request_id}/reject")
def admin_reject_change(
    request_id: int,
    body: TopicChangeDecision,
    user: CurrentUser = Depends(require_admin),
    db: Session = Depends(get_db),
):
    req = db.get(TopicChangeRequest, request_id, with_for_update=True)
    if req is None:
        raise ResourceNotFoundException("变更申请不存在")
    comment = (body.comment or "").strip()
    req.admin_comment = comment
    req.admin_reviewed_by = user.id
    req.admin_reviewed_at = datetime.now()
    sm.transition(db, sm.TOPIC_CHANGE, req, "admin_reject", user, comment=comment)
    stu_uid = db.scalar(select(StudentProfile.user_id).where(StudentProfile.id == req.student_id))
    if stu_uid:
        push_notification(
            db, user_id=stu_uid, type="REVIEW_RESULT",
            title=f"{CHANGE_TYPE_CN.get(req.change_type, '题目变更')}申请未通过教务终审",
            content=f"驳回原因：{comment}",
            business_type=BusinessType.TOPIC_CHANGE.value, business_id=req.id,
        )
    audit.record(db, user, "TOPIC_CHANGE", "ADMIN_REJECT_CHANGE", commit=False, detail={"request_id": req.id})
    db.commit()
    return ResponseUtil.success(_item(db, req), message="已驳回变更申请")
