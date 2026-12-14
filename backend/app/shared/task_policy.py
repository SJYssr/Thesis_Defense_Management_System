"""阶段任务的学年、适用范围与提交时间限制，列表和写入口共用。"""
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.core.exceptions import BusinessException
from app.models.defense import StageTask
from app.models.user import StudentProfile, SysUser, TeacherProfile
from app.shared.cycle import academic_year_for, get_active_cycle
from app.shared.events import now


def tasks_for_student(db: Session, student_id: int, stage: str | None = None,
                      academic_year: str | None = None, *, include_closed: bool = False) -> tuple[str, list[StageTask]]:
    cycle = get_active_cycle(db, student_id)
    year = academic_year or (cycle.academic_year if cycle else academic_year_for(db))
    student = db.get(StudentProfile, student_id)
    if student is None:
        return year, []
    # 学院发布的任务对指定组织生效；教师发布的任务还必须匹配同学年指导关系。
    # 无创建人的历史任务沿用学年和组织范围。
    creators = [StageTask.created_by.is_(None),
                StageTask.created_by.in_(select(SysUser.id).where(SysUser.role == "ADMIN"))]
    if cycle and cycle.academic_year == year and cycle.teacher_id:
        creators.append(StageTask.created_by.in_(
            select(TeacherProfile.user_id).where(TeacherProfile.id == cycle.teacher_id)))
    statuses = ("PUBLISHED", "CLOSED") if include_closed else ("PUBLISHED",)
    filters = [StageTask.academic_year == year, StageTask.status.in_(statuses), or_(*creators)]
    if stage:
        filters.append(StageTask.stage == stage)
    for column in ("college_id", "major_id", "class_id"):
        field = getattr(StageTask, column)
        filters.append(or_(field.is_(None), field == getattr(student, column)))
    rows = db.execute(select(StageTask).where(*filters).order_by(StageTask.due_at, StageTask.id)).scalars().all()
    return year, list(rows)


def submission_block(db: Session, student_id: int, stage: str,
                     academic_year: str | None = None) -> dict | None:
    """读写共用同一时间窗。多项任务同时适用时，所有任务都必须允许提交。"""
    _, applicable = tasks_for_student(db, student_id, stage, academic_year, include_closed=True)
    tasks = [t for t in applicable if t.status == "PUBLISHED"]
    if applicable and not tasks:
        return {"kind": "CLOSED", "message": "该阶段的任务已关闭，请联系教师重新发布任务"}
    current = now()
    for task in tasks:
        if task.due_at and current > task.due_at and task.late_policy == "DENY":
            return {"kind": "LATE_DENIED", "message": f"任务「{task.title}」已截止且不允许补交，请联系教师调整截止时间"}
    future = max((t for t in tasks if t.opens_at and current < t.opens_at), key=lambda t: t.opens_at, default=None)
    if future:
        return {
            "kind": "NOT_OPEN",
            "message": f"任务「{future.title}」尚未开始，开放时间 {future.opens_at:%Y-%m-%d %H:%M}",
            "retry_after_seconds": int((future.opens_at - current).total_seconds()) + 1,
        }
    return None


def ensure_task_submission_open(db: Session, student_id: int, stage: str,
                                academic_year: str | None = None) -> None:
    block = submission_block(db, student_id, stage, academic_year)
    if block:
        raise BusinessException(block["message"], 40003)
