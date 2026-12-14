"""Topic 模块: 教师发布/管理题目, 学生/管理员浏览题目."""
from datetime import datetime

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.core.exceptions import BusinessException, ConflictException, ResourceNotFoundException
from app.core.permissions import CurrentUser, PermissionService, require_admin, require_student, require_teacher
from app.core.response import ResponseUtil
from app.db.session import get_db
from app.models.business import GraduationTopic, TopicSelection
from app.models.enums import BusinessType
from app.models.system import OperationLog
from app.models.user import College, Major, StudentProfile, SysUser, TeacherProfile
from app.shared import audit
from app.shared import state_machine as sm
from app.shared.events import now
from app.shared.progress import ProgressService
from app.shared.query import paginate
from app.shared.task_book_queue import needs_task_book
from app.shared.topic_capacity import close_if_full
from app.shared.topic_proposals import pending_proposals
from app.shared.workflow import GraduationWorkflowService
from app.shared.workflow_notifications import notify_workflow

router = APIRouter(prefix="/topics", tags=["Topic"])


class TopicCreateRequest(BaseModel):
    title: str = Field(min_length=2, max_length=255)
    description: str | None = None
    requirements: str | None = None
    topic_type: str | None = None
    difficulty: str | None = Field(default=None, pattern="^(EASY|MEDIUM|HARD)$")
    major_id: int | None = None
    max_students: int = Field(default=1, ge=1, le=10)


class TopicUpdateRequest(TopicCreateRequest):
    pass


def _topic_item(db: Session, t: GraduationTopic, with_counts: bool = True) -> dict:
    teacher = db.execute(
        select(SysUser.real_name, TeacherProfile.title).join(TeacherProfile, TeacherProfile.user_id == SysUser.id).where(TeacherProfile.id == t.teacher_id)
    ).first()
    major_name = None
    college_name = None
    if t.major_id:
        major = db.get(Major, t.major_id)
        if major:
            major_name = major.name
            college_name = db.execute(select(College.name).where(College.id == major.college_id)).scalar()
    approved_count = pending_count = 0
    if with_counts:
        approved_count = db.execute(
            select(func.count(TopicSelection.id)).where(TopicSelection.topic_id == t.id, TopicSelection.status == "APPROVED", TopicSelection.active_flag == 1)
        ).scalar()
        pending_count = db.execute(
            select(func.count(TopicSelection.id)).where(TopicSelection.topic_id == t.id, TopicSelection.status == "PENDING")
        ).scalar()
    proposer_name = None
    proposer_no = None
    if t.proposer_student_id:
        proposer = db.execute(
            select(SysUser.real_name, StudentProfile.student_no)
            .join(StudentProfile, StudentProfile.user_id == SysUser.id)
            .where(StudentProfile.id == t.proposer_student_id)
        ).first()
        if proposer:
            proposer_name = proposer.real_name
            proposer_no = proposer.student_no
    origin = getattr(t, "origin", None) or "TEACHER"
    return {
        "id": t.id, "title": t.title, "description": t.description, "requirements": t.requirements,
        "topic_type": t.topic_type, "difficulty": t.difficulty, "major_id": t.major_id, "major_name": major_name,
        "college_name": college_name,
        "max_students": t.max_students, "status": t.status,
        "origin": origin,
        "origin_cn": "学生自拟" if origin == "STUDENT" else "教师出题",
        "proposer_student_id": t.proposer_student_id,
        "proposer_student_name": proposer_name,
        "proposer_student_no": proposer_no,
        "proposal_comment": t.proposal_comment,
        "teacher_id": t.teacher_id,
        "teacher_name": teacher.real_name if teacher else None,
        "teacher_title": teacher.title if teacher else None,
        "approved_count": approved_count, "pending_count": pending_count,
        "publish_time": t.publish_time.isoformat() if t.publish_time else None,
        "created_at": t.created_at.isoformat() if t.created_at else None,
    }


# ---------- 公共浏览(学生题目中心/管理员查看) ----------

@router.get("")
def list_topics(page: int = Query(1, ge=1), page_size: int = Query(20, ge=1, le=100),
                keyword: str | None = None, major_id: int | None = None, difficulty: str | None = None,
                topic_type: str | None = None,
                user: CurrentUser = Depends(require_student),
                db: Session = Depends(get_db)):
    conds = [GraduationTopic.deleted_at.is_(None), GraduationTopic.status == "PUBLISHED",
             GraduationTopic.origin != "STUDENT"]
    if topic_type:
        conds.append(GraduationTopic.topic_type == topic_type)
    if major_id:
        conds.append(GraduationTopic.major_id == major_id)
    if difficulty:
        conds.append(GraduationTopic.difficulty == difficulty)
    # 统一分页(shared/query): 过滤在 SQL 层, total 与 items 同口径
    stmt = (select(GraduationTopic)
            .outerjoin(TeacherProfile, TeacherProfile.id == GraduationTopic.teacher_id)
            .outerjoin(SysUser, SysUser.id == TeacherProfile.user_id)
            .order_by(GraduationTopic.publish_time.desc(), GraduationTopic.id.desc()))
    rows, total = paginate(db, stmt, page=page, size=page_size, filters=conds,
                           keyword=keyword,
                           keyword_fields=(GraduationTopic.title, GraduationTopic.description, SysUser.real_name))
    return ResponseUtil.page([_topic_item(db, t) for t in rows], total, page, page_size)


@router.get("/{topic_id}")
def get_topic(topic_id: int, user: CurrentUser = Depends(require_student), db: Session = Depends(get_db)):
    t = db.get(GraduationTopic, topic_id)
    if t is None or t.deleted_at is not None or t.status != "PUBLISHED" or t.origin == "STUDENT":
        raise ResourceNotFoundException("题目不存在或未发布")
    return ResponseUtil.success(_topic_item(db, t))


# ---------- 学生自拟题目申报 ----------

student_router = APIRouter(prefix="/student/topics", tags=["Topic-Student"])


class StudentProposalRequest(BaseModel):
    teacher_id: int
    title: str = Field(min_length=2, max_length=255)
    description: str = Field(min_length=10, max_length=2000)
    requirements: str | None = Field(default=None, max_length=2000)
    topic_type: str | None = Field(default="应用研究", max_length=32)
    difficulty: str | None = Field(default="MEDIUM", pattern="^(EASY|MEDIUM|HARD)$")
    major_id: int | None = None


class ProposalReviewRequest(BaseModel):
    comment: str | None = Field(default=None, max_length=500)


@student_router.post("/propose")
def propose_topic(body: StudentProposalRequest, user: CurrentUser = Depends(require_student),
                  db: Session = Depends(get_db)):
    """学生申报自拟题目: 提交给意向导师审核, 批准后自动立项并完成选题."""
    from app.shared.cycle import academic_year_for
    from app.shared.task_policy import ensure_task_submission_open

    sp = db.execute(
        select(StudentProfile).where(StudentProfile.id == user.profile_id).with_for_update()
    ).scalar_one_or_none()
    if sp is None:
        raise ResourceNotFoundException("学生档案不存在")
    if len(body.title.strip()) < 2 or len(body.description.strip()) < 10:
        raise BusinessException("自拟题目至少 2 个字，背景与研究内容至少 10 个字")

    GraduationWorkflowService.require_can_apply_selection(db, user.profile_id)
    ProgressService.ensure_selection_window_open(db)
    ensure_task_submission_open(db, user.profile_id, "SELECTION", academic_year_for(db))

    # 与普通选题共用当前学年的资格校验。上一届已通过的记录不阻塞本届重做。
    existing_prop = db.scalar(pending_proposals().where(GraduationTopic.proposer_student_id == user.profile_id))
    if existing_prop is not None:
        raise ConflictException("您已有待审核的自拟题目申报, 请等待导师审批或退回后再重新提交")

    teacher = db.execute(
        select(TeacherProfile, SysUser)
        .join(SysUser, SysUser.id == TeacherProfile.user_id)
        .where(TeacherProfile.id == body.teacher_id, SysUser.status == 1, SysUser.deleted_at.is_(None))
    ).first()
    if teacher is None:
        raise ResourceNotFoundException("所选意向导师不存在或已停用")

    topic = GraduationTopic(
        teacher_id=body.teacher_id,
        title=body.title.strip(),
        description=body.description.strip(),
        requirements=(body.requirements or "").strip() or None,
        topic_type=body.topic_type,
        difficulty=body.difficulty or "MEDIUM",
        major_id=body.major_id or sp.major_id,
        max_students=1,
        status="PROPOSED",
        origin="STUDENT",
        proposer_student_id=user.profile_id,
    )
    db.add(topic)
    db.flush()

    notify_workflow(
        db, teacher_id=topic.teacher_id, category="REVIEW_RESULT",
        title=f"学生自拟题目待审批: {topic.title}",
        content=f"学生 {user.real_name} 向您申报了自拟题目「{topic.title}」, 请前往题目管理审核",
        business_type=BusinessType.TOPIC_PROPOSAL.value,
        business_id=topic.id,
    )
    audit.record(
        db, user, "TOPIC", "PROPOSE_TOPIC", commit=False,
        detail={"topic_id": topic.id, "title": topic.title, "teacher_id": body.teacher_id},
    )
    db.commit()
    return ResponseUtil.success(_topic_item(db, topic, with_counts=False), message="自拟题目已提交, 请等待意向导师审核")


@student_router.get("/my-proposals")
def my_proposals(user: CurrentUser = Depends(require_student), db: Session = Depends(get_db)):
    rows = db.execute(
        select(GraduationTopic)
        .where(
            GraduationTopic.proposer_student_id == user.profile_id,
            GraduationTopic.origin == "STUDENT",
            GraduationTopic.deleted_at.is_(None),
        )
        .order_by(GraduationTopic.id.desc())
    ).scalars().all()
    return ResponseUtil.success([_topic_item(db, t) for t in rows])


@student_router.post("/{topic_id}/withdraw")
def withdraw_proposal(topic_id: int, user: CurrentUser = Depends(require_student), db: Session = Depends(get_db)):
    row = db.scalar(pending_proposals().where(
        GraduationTopic.id == topic_id, GraduationTopic.proposer_student_id == user.profile_id,
    ).with_for_update())
    if row is None:
        raise ConflictException("该申报不在您的待审列表，请刷新题目中心")
    sm.transition(db, sm.TOPIC, row, "withdraw_proposal", user)
    audit.record(db, user, "TOPIC", "WITHDRAW_PROPOSAL", commit=False, detail={"topic_id": row.id})
    notify_workflow(db, teacher_id=row.teacher_id, category="REVIEW_RESULT",
                    title="学生已撤回自拟题目", content=f"「{row.title}」已由申报人撤回，无需再审批。",
                    business_type=BusinessType.TOPIC_PROPOSAL.value, business_id=row.id)
    db.commit()
    return ResponseUtil.success({"topic_id": row.id, "status": row.status}, message="自拟题目已撤回")


# ---------- 教师管理 ----------

teacher_router = APIRouter(prefix="/teacher/topics", tags=["Topic-Teacher"])


@teacher_router.get("")
def my_topics(page: int = Query(1, ge=1), page_size: int = Query(20, ge=1, le=100), status: str | None = None,
              keyword: str | None = None, topic_type: str | None = None,
              user: CurrentUser = Depends(require_teacher), db: Session = Depends(get_db)):
    conds = [GraduationTopic.teacher_id == user.profile_id, GraduationTopic.deleted_at.is_(None)]
    if not status:
        conds.append(GraduationTopic.status.in_(("DRAFT", "PUBLISHED", "CLOSED")))
    if status:
        conds.append(GraduationTopic.status == status)
    else:
        conds.append(GraduationTopic.status.notin_(("PROPOSED", "PROPOSAL_REJECTED")))
    if topic_type:
        conds.append(GraduationTopic.topic_type == topic_type)
    rows, total = paginate(db, select(GraduationTopic).order_by(GraduationTopic.id.desc()),
                           page=page, size=page_size, filters=conds,
                           keyword=keyword, keyword_fields=(GraduationTopic.title, GraduationTopic.description))
    return ResponseUtil.page([_topic_item(db, t) for t in rows], total, page, page_size)


@teacher_router.get("/proposals")
def teacher_proposals(page: int = Query(1, ge=1), page_size: int = Query(20, ge=1, le=100),
                      status: str | None = None, keyword: str | None = None,
                      user: CurrentUser = Depends(require_teacher), db: Session = Depends(get_db),
                      record_id: int | None = None):
    """导师查看发给自己的学生自拟题目申报列表."""
    conds = [
        GraduationTopic.teacher_id == user.profile_id,
        GraduationTopic.origin == "STUDENT",
        GraduationTopic.deleted_at.is_(None),
    ]
    if record_id is not None:
        conds.append(GraduationTopic.id == record_id)
    if status:
        conds.append(GraduationTopic.status == status)
    stmt = (
        select(GraduationTopic)
        .outerjoin(StudentProfile, StudentProfile.id == GraduationTopic.proposer_student_id)
        .outerjoin(SysUser, SysUser.id == StudentProfile.user_id)
        .order_by(GraduationTopic.id.desc())
    )
    rows, total = paginate(
        db, stmt, page=page, size=page_size, filters=conds,
        keyword=keyword,
        keyword_fields=(GraduationTopic.title, SysUser.real_name, StudentProfile.student_no),
    )
    return ResponseUtil.page([_topic_item(db, t) for t in rows], total, page, page_size)


@teacher_router.post("/{topic_id}/approve-proposal")
def approve_proposal(topic_id: int, body: ProposalReviewRequest,
                     user: CurrentUser = Depends(require_teacher), db: Session = Depends(get_db)):
    """导师批准学生自拟题目: 立项发布 + 自动完成该生选题 + 关闭该专属题目名额."""
    from app.shared.cycle import ensure_cycle

    t = db.execute(
        select(GraduationTopic).where(
            GraduationTopic.id == topic_id, GraduationTopic.deleted_at.is_(None)
        ).with_for_update()
    ).scalar_one_or_none()
    if t is None:
        raise ResourceNotFoundException("自拟题目不存在")
    PermissionService.ensure_teacher_owns_topic(db, user, topic_id)
    if t.origin != "STUDENT" or t.proposer_student_id is None:
        raise BusinessException("该题目不是学生自拟申报")
    if t.status != "PROPOSED":
        raise ConflictException("该自拟申报已处理或撤回，请查看最新状态")

    proposer_id = t.proposer_student_id
    db.execute(select(StudentProfile.id).where(StudentProfile.id == proposer_id).with_for_update())

    cycle = ensure_cycle(db, proposer_id)
    old_sels = db.execute(
        select(TopicSelection).where(
            TopicSelection.cycle_id == cycle.id, TopicSelection.active_flag == 1
        ).with_for_update()
    ).scalars().all()
    for o in old_sels:
        if o.status == "APPROVED":
            raise ConflictException("该学生已完成其他题目选题, 无法再批准自拟立项")
        if o.status == "PENDING":
            raise ConflictException("该学生尚有待审核的常规选题申请, 请先处理或撤销后再批准")
        o.active_flag = None
    if old_sels:
        db.flush()

    comment = (body.comment or "").strip() or "自拟题目审核通过并自动立项"
    sm.transition(db, sm.TOPIC, t, "propose_approve", user, comment=comment)

    sel = TopicSelection(
        student_id=proposer_id,
        cycle_id=cycle.id,
        topic_id=t.id,
        teacher_id=t.teacher_id,
        status="PENDING",
        student_reason=f"学生自拟课题立项: {t.title}",
        active_flag=1,
    )
    db.add(sel)
    db.flush()

    sm.transition(db, sm.SELECTION, sel, "approve", user, comment=comment)
    sel.reviewer_id = user.id
    sel.review_time = now()
    GraduationWorkflowService.on_selection_approved(db, sel)
    if sm.can(sm.TOPIC, "close", t, user):
        sm.transition(db, sm.TOPIC, t, "close", user)

    task_cycle = sel.cycle_id if needs_task_book(db, sel) else None
    next_step = "请等待导师下发任务书后签收" if task_cycle else "可进入开题阶段"
    notify_workflow(
        db, student_id=proposer_id, category="REVIEW_RESULT",
        title=f"自拟题目审核通过: {t.title}",
        content=f"导师已批准您的自拟题目并完成立项，{next_step}。审核意见：{comment}",
        business_type=BusinessType.TOPIC_SELECTION.value,
        business_id=sel.id,
    )
    audit.record(
        db, user, "TOPIC", "APPROVE_PROPOSAL", commit=False,
        detail={"topic_id": t.id, "selection_id": sel.id, "student_id": proposer_id, "title": t.title},
    )
    db.commit()
    return ResponseUtil.success({"topic_id": t.id, "selection_id": sel.id, "next_task_cycle": task_cycle},
                                message="自拟题目已批准并自动完成选题立项")


@teacher_router.post("/{topic_id}/reject-proposal")
def reject_proposal(topic_id: int, body: ProposalReviewRequest,
                    user: CurrentUser = Depends(require_teacher), db: Session = Depends(get_db)):
    t = db.execute(
        select(GraduationTopic).where(
            GraduationTopic.id == topic_id, GraduationTopic.deleted_at.is_(None)
        ).with_for_update()
    ).scalar_one_or_none()
    if t is None:
        raise ResourceNotFoundException("自拟题目不存在")
    PermissionService.ensure_teacher_owns_topic(db, user, topic_id)
    if t.origin != "STUDENT" or t.proposer_student_id is None:
        raise BusinessException("该题目不是学生自拟申报")
    if t.status != "PROPOSED":
        raise ConflictException("该自拟申报已处理或撤回，请查看最新状态")
    comment = (body.comment or "").strip()
    if not comment:
        raise BusinessException("驳回自拟题目必须填写修改意见或原因")

    sm.transition(db, sm.TOPIC, t, "propose_reject", user, comment=comment)
    notify_workflow(
        db, student_id=t.proposer_student_id, category="REVIEW_RESULT",
        title=f"自拟题目已退回: {t.title}",
        content=f"导师未通过您的自拟题目申报，意见：{comment}。您可修改后重新申报或选择题目中心的课题。",
        business_type=BusinessType.TOPIC_PROPOSAL.value,
        business_id=t.id,
    )
    audit.record(
        db, user, "TOPIC", "REJECT_PROPOSAL", commit=False,
        detail={"topic_id": t.id, "student_id": t.proposer_student_id, "comment": comment},
    )
    db.commit()
    return ResponseUtil.success({"topic_id": t.id, "status": t.status}, message="已驳回自拟题目申报")


@teacher_router.post("")
def create_topic(body: TopicCreateRequest, user: CurrentUser = Depends(require_teacher), db: Session = Depends(get_db)):
    t = GraduationTopic(teacher_id=user.profile_id, **body.model_dump())
    db.add(t)
    db.commit()
    return ResponseUtil.success({"id": t.id}, message="题目创建成功(草稿)")


@teacher_router.put("/{topic_id}")
def update_topic(topic_id: int, body: TopicUpdateRequest, user: CurrentUser = Depends(require_teacher), db: Session = Depends(get_db)):
    t = db.get(GraduationTopic, topic_id, with_for_update=True, populate_existing=True)
    if t is None or t.deleted_at is not None:
        raise ResourceNotFoundException("题目不存在")
    PermissionService.ensure_teacher_owns_topic(db, user, topic_id)
    if t.origin == "STUDENT":
        raise BusinessException("学生自拟申报仅支持审批或退回，不能代为修改原稿")
    if t.status == "CLOSED":
        raise BusinessException("题目已关闭,不能修改")
    approved = db.execute(
        select(func.count(TopicSelection.id)).where(
            TopicSelection.topic_id == topic_id, TopicSelection.status == "APPROVED", TopicSelection.active_flag == 1
        )
    ).scalar() or 0
    if body.max_students < approved:
        raise BusinessException(f"最大可选人数不能小于已通过人数({approved})")
    for field, value in body.model_dump().items():
        setattr(t, field, value)
    close_if_full(db, t, approved, user)
    db.commit()
    return ResponseUtil.success(message="题目已更新")


@teacher_router.delete("/{topic_id}")
def delete_topic(topic_id: int, user: CurrentUser = Depends(require_teacher), db: Session = Depends(get_db)):
    t = db.get(GraduationTopic, topic_id)
    if t is None or t.deleted_at is not None:
        raise ResourceNotFoundException("题目不存在")
    PermissionService.ensure_teacher_owns_topic(db, user, topic_id)
    if t.origin == "STUDENT":
        raise BusinessException("学生自拟申报需保留审批历史，不能直接删除")
    blocking = db.execute(
        select(func.count(TopicSelection.id)).where(
            TopicSelection.topic_id == topic_id,
            TopicSelection.status.in_(["PENDING", "APPROVED"]),
            TopicSelection.active_flag == 1,
        )
    ).scalar() or 0
    if blocking:
        raise BusinessException("题目已有待审核或已通过的选题申请, 不能删除")
    t.deleted_at = datetime.now()
    db.commit()
    return ResponseUtil.success(message="题目已删除")


@teacher_router.post("/{topic_id}/publish")
def publish_topic(topic_id: int, user: CurrentUser = Depends(require_teacher), db: Session = Depends(get_db)):
    t = db.get(GraduationTopic, topic_id)
    if t is None or t.deleted_at is not None:
        raise ResourceNotFoundException("题目不存在")
    # 归属校验先于状态校验: 他人题目应 403 而不是泄露题目状态
    PermissionService.ensure_teacher_owns_topic(db, user, topic_id)
    # D52: 状态迁移与 publish_time/published_by 副作用统一由状态机完成
    sm.transition(db, sm.TOPIC, t, "publish", user)
    audit.record(db, user, "TOPIC", "PUBLISH_TOPIC", commit=False,
                 detail={"topic_id": t.id, "title": t.title})
    db.commit()
    return ResponseUtil.success(message="题目已发布")


@teacher_router.post("/{topic_id}/close")
def close_topic(topic_id: int, user: CurrentUser = Depends(require_teacher), db: Session = Depends(get_db)):
    t = db.get(GraduationTopic, topic_id)
    if t is None or t.deleted_at is not None:
        raise ResourceNotFoundException("题目不存在")
    PermissionService.ensure_teacher_owns_topic(db, user, topic_id)
    # D52: 只有状态机允许的发布态可以 → 关闭态
    sm.transition(db, sm.TOPIC, t, "close", user)
    audit.record(db, user, "TOPIC", "CLOSE_TOPIC", commit=False,
                 detail={"topic_id": t.id, "title": t.title})
    db.commit()
    return ResponseUtil.success(message="题目已下架")


# ---------- 管理员查看全部 ----------

admin_router = APIRouter(prefix="/admin/topics", tags=["Topic-Admin"])


class AdminTopicRequest(TopicCreateRequest):
    teacher_id: int


def _admin_topic_or_404(db: Session, topic_id: int, *, for_update: bool = False) -> GraduationTopic:
    topic = db.get(GraduationTopic, topic_id, with_for_update=for_update)
    if topic is None or topic.deleted_at is not None:
        raise ResourceNotFoundException("题目不存在")
    return topic


def _validate_admin_topic_refs(db: Session, body: AdminTopicRequest):
    if db.get(TeacherProfile, body.teacher_id) is None:
        raise BusinessException("指导教师不存在")
    if body.major_id is not None and db.get(Major, body.major_id) is None:
        raise BusinessException("专业不存在")


@admin_router.get("/summary")
def admin_topic_summary(_: CurrentUser = Depends(require_admin), db: Session = Depends(get_db)):
    active = GraduationTopic.deleted_at.is_(None)
    total = db.execute(select(func.count(GraduationTopic.id)).where(active)).scalar_one()
    published = db.execute(select(func.count(GraduationTopic.id)).where(active, GraduationTopic.status == "PUBLISHED")).scalar_one()
    draft = db.execute(select(func.count(GraduationTopic.id)).where(active, GraduationTopic.status == "DRAFT")).scalar_one()
    teacher_count = db.execute(select(func.count(func.distinct(GraduationTopic.teacher_id))).where(active)).scalar_one()
    major_count = db.execute(select(func.count(func.distinct(GraduationTopic.major_id))).where(active)).scalar_one()
    return ResponseUtil.success({"total": total, "published": published, "draft": draft,
                                 "teacher_count": teacher_count, "major_count": major_count})


@admin_router.get("")
def admin_list_topics(page: int = Query(1, ge=1), page_size: int = Query(20, ge=1, le=100),
                      keyword: str | None = None, status: str | None = None, teacher_id: int | None = None,
                      major_id: int | None = None, college_id: int | None = None,
                      teacher_name: str | None = None, topic_type: str | None = None,
                      published_from: datetime | None = None, published_to: datetime | None = None,
                      _: CurrentUser = Depends(require_admin), db: Session = Depends(get_db),
                      record_id: int | None = None):
    conds = [GraduationTopic.deleted_at.is_(None)]
    if record_id is not None:
        conds.append(GraduationTopic.id == record_id)
    if keyword:
        conds.append(or_(GraduationTopic.title.icontains(keyword), GraduationTopic.description.icontains(keyword)))
    if status:
        conds.append(GraduationTopic.status == status)
    if teacher_id:
        conds.append(GraduationTopic.teacher_id == teacher_id)
    if major_id:
        conds.append(GraduationTopic.major_id == major_id)
    if college_id:
        conds.append(GraduationTopic.major_id.in_(select(Major.id).where(Major.college_id == college_id)))
    if teacher_name:
        conds.append(GraduationTopic.teacher_id.in_(
            select(TeacherProfile.id).join(SysUser, SysUser.id == TeacherProfile.user_id)
            .where(SysUser.real_name.icontains(teacher_name))))
    if topic_type:
        conds.append(GraduationTopic.topic_type == topic_type)
    if published_from:
        conds.append(GraduationTopic.publish_time >= published_from)
    if published_to:
        conds.append(GraduationTopic.publish_time < published_to)
    rows, total = paginate(db, select(GraduationTopic).order_by(GraduationTopic.id.desc()),
                           page=page, size=page_size, filters=conds)
    return ResponseUtil.page([_topic_item(db, t) for t in rows], total, page, page_size)


@admin_router.post("")
def admin_create_topic(body: AdminTopicRequest, user: CurrentUser = Depends(require_admin), db: Session = Depends(get_db)):
    _validate_admin_topic_refs(db, body)
    topic = GraduationTopic(**body.model_dump())
    db.add(topic)
    db.flush()
    db.add(OperationLog(user_id=user.id, username=user.username, module="TOPIC", action="CREATE_TOPIC",
                        detail=f"创建题目#{topic.id}: {topic.title}"))
    db.commit()
    return ResponseUtil.success({"id": topic.id}, message="题目草稿已创建")


@admin_router.put("/{topic_id}")
def admin_update_topic(topic_id: int, body: AdminTopicRequest,
                       user: CurrentUser = Depends(require_admin), db: Session = Depends(get_db)):
    topic = _admin_topic_or_404(db, topic_id, for_update=True)
    if topic.origin == "STUDENT":
        raise BusinessException("学生自拟申报不能代为修改，请由意向导师处理")
    if topic.status == "CLOSED":
        raise BusinessException("已关闭题目不能修改")
    _validate_admin_topic_refs(db, body)
    counts = dict(db.execute(select(TopicSelection.status, func.count(TopicSelection.id)).where(
        TopicSelection.topic_id == topic_id, TopicSelection.status.in_(("PENDING", "APPROVED")),
        TopicSelection.active_flag == 1).group_by(TopicSelection.status)).all())
    if counts.get("PENDING") and body.teacher_id != topic.teacher_id:
        raise BusinessException("题目有待审核选题申请，不能更换指导教师")
    approved = counts.get("APPROVED", 0)
    if approved and (body.teacher_id != topic.teacher_id or body.major_id != topic.major_id or body.max_students < approved):
        raise BusinessException("已有学生选题，不能更换教师、专业或缩小人数上限")
    for field, value in body.model_dump().items():
        setattr(topic, field, value)
    close_if_full(db, topic, approved, user)
    db.add(OperationLog(user_id=user.id, username=user.username, module="TOPIC", action="UPDATE_TOPIC",
                        detail=f"更新题目#{topic.id}: {topic.title}"))
    db.commit()
    return ResponseUtil.success(message="题目已更新")


class BatchTopicIds(BaseModel):
    topic_ids: list[int] = Field(min_length=1, max_length=100)


@admin_router.post("/batch-publish")
def admin_batch_publish_topics(
    body: BatchTopicIds,
    user: CurrentUser = Depends(require_admin),
    db: Session = Depends(get_db),
):
    """教务批量发布草稿题目(逐条经 state_machine.transition 校验)."""
    succeeded: list[int] = []
    errors: list[dict] = []
    for tid in dict.fromkeys(body.topic_ids):
        try:
            topic = _admin_topic_or_404(db, tid, for_update=True)
            sm.transition(db, sm.TOPIC, topic, "publish", user)
            succeeded.append(tid)
        except Exception as exc:  # noqa: BLE001
            errors.append({"id": tid, "reason": getattr(exc, "message", None) or str(exc)})
    if succeeded:
        db.add(OperationLog(
            user_id=user.id, username=user.username, module="TOPIC", action="BATCH_PUBLISH_TOPIC",
            detail=f"批量发布题目 {len(succeeded)} 条: {succeeded[:20]}",
        ))
    db.commit()
    return ResponseUtil.success(
        {"succeeded": succeeded, "failed": len(errors), "errors": errors},
        message=f"批量发布完成：成功 {len(succeeded)} 条，失败 {len(errors)} 条",
    )


@admin_router.post("/{topic_id}/publish")
def admin_publish_topic(topic_id: int, user: CurrentUser = Depends(require_admin), db: Session = Depends(get_db)):
    topic = _admin_topic_or_404(db, topic_id)
    # D52: 管理员发布同样只经状态机(源状态校验 + publish_time 副作用)
    sm.transition(db, sm.TOPIC, topic, "publish", user)
    db.add(OperationLog(user_id=user.id, username=user.username, module="TOPIC", action="PUBLISH_TOPIC",
                        detail=f"发布题目#{topic.id}: {topic.title}"))
    db.commit()
    return ResponseUtil.success(message="题目已发布")


@admin_router.delete("/{topic_id}")
def admin_delete_topic(topic_id: int, user: CurrentUser = Depends(require_admin), db: Session = Depends(get_db)):
    topic = _admin_topic_or_404(db, topic_id)
    if topic.origin == "STUDENT":
        raise BusinessException("学生自拟申报需保留审批历史，不能直接删除")
    selection_count = db.execute(select(func.count(TopicSelection.id)).where(
        TopicSelection.topic_id == topic_id,
        TopicSelection.status.in_(["PENDING", "APPROVED"]),
        TopicSelection.active_flag == 1)).scalar_one()
    if selection_count:
        raise BusinessException("题目已有学生申请或选中，不能删除")
    topic.deleted_at = datetime.now()
    db.add(OperationLog(user_id=user.id, username=user.username, module="TOPIC", action="DELETE_TOPIC",
                        detail=f"删除题目#{topic.id}: {topic.title}"))
    db.commit()
    return ResponseUtil.success(message="题目已删除")
