"""教务待办用一份查询提供总数、类别统计和可分页的详情。"""
from sqlalchemy import BigInteger, String, cast, func, literal, null, select, union_all
from sqlalchemy.orm import Bundle, Session

from app.core.exceptions import BusinessException
from app.models.business import (
    FinalDefense,
    GraduationCycle,
    GraduationMaterial,
    GraduationTopic,
    MidtermReport,
    OpeningReport,
    TopicSelection,
)
from app.models.defense import ArchivePackage, ExcellenceNomination
from app.modules.excellence.review import pending_review
from app.shared.defense_queue import scheduling_queue, score_queue
from app.shared.query import paginate

TASKS = {
    "selection": ("选题审核", "TOPIC_SELECTION"),
    "opening": ("开题审核", "OPENING_REPORT"),
    "midterm": ("中期审核", "MIDTERM_REPORT"),
    "final": ("终期审核", "FINAL_DEFENSE"),
    "material": ("毕业材料", "GRADUATION_MATERIAL"),
    "topic": ("题目审核", "TOPIC"),
    "schedule": ("排期核对", "DEFENSE_ELIGIBILITY"),
    "score": ("成绩核对", "DEFENSE_ASSIGNMENT"),
    "archive": ("归档审核", "ARCHIVE_PACKAGE"),
    "excellence": ("推优核对", "EXCELLENCE"),
}


def admin_tasks():
    def project(kind, model, since, *conditions):
        student_id = model.student_id if model is not GraduationTopic else cast(null(), BigInteger)
        title = model.title if model is GraduationTopic else cast(null(), String)
        return select(literal(kind).label("kind"), model.id.label("record_id"), student_id.label("student_id"),
                      since.label("since"), title.label("title")).where(*conditions)

    grades = score_queue().subquery()
    waiting = scheduling_queue().subquery()
    return union_all(
        select(literal("schedule").label("kind"), waiting.c.record_id, waiting.c.student_id,
               waiting.c.since, cast(null(), String).label("title")),
        project("selection", TopicSelection, TopicSelection.created_at, TopicSelection.status == "PENDING",
                TopicSelection.active_flag == 1),
        *(project(kind, model, func.coalesce(model.submitted_at, model.created_at), model.status == "SUBMITTED")
          for kind, model in (("opening", OpeningReport), ("midterm", MidtermReport),
                              ("final", FinalDefense), ("material", GraduationMaterial))),
        project("topic", GraduationTopic, GraduationTopic.created_at, GraduationTopic.status == "DRAFT",
                GraduationTopic.deleted_at.is_(None)),
        project("excellence", ExcellenceNomination, func.coalesce(
            ExcellenceNomination.updated_at, ExcellenceNomination.created_at), pending_review()),
        project("archive", ArchivePackage, func.coalesce(ArchivePackage.updated_at, ArchivePackage.created_at),
                ArchivePackage.status == "PENDING"),
        select(literal("score"), grades.c.record_id, GraduationCycle.student_id, grades.c.since, cast(null(), String))
        .join(GraduationCycle, GraduationCycle.id == grades.c.cycle_id),
    ).subquery()


def task_page(db: Session, kind: str | None, page: int, size: int):
    if kind and kind not in TASKS:
        raise BusinessException("未知的待办类型")
    tasks = admin_tasks()
    totals = dict(db.execute(select(tasks.c.kind, func.count()).group_by(tasks.c.kind)).all())
    counts = [{"kind": key, "label": label, "count": totals.get(key, 0)} for key, (label, _) in TASKS.items()]
    stmt = select(Bundle("task", *tasks.c)).order_by(
        tasks.c.since.desc().nulls_last(), tasks.c.kind, tasks.c.record_id.desc())
    rows, total = paginate(db, stmt, page=page, size=size, filters=[tasks.c.kind == kind if kind else None])
    return counts, rows, total
