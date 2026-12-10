"""Dashboard 模块: 角色首页概览 + 管理员统计图表数据(roadmap 五十二~五十四)."""
from datetime import datetime, timedelta

from fastapi import APIRouter, Depends
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.exceptions import PermissionDeniedException
from app.core.permissions import CurrentUser, get_current_user
from app.core.response import ResponseUtil
from app.db.session import get_db
from app.models.ai import AIUsageLog
from app.models.business import (
    FinalDefense,
    GraduationCycle,
    GraduationMaterial,
    GraduationProcess,
    GraduationTopic,
    GuidanceRecord,
    MidtermReport,
    OpeningReport,
    TaskBook,
    TopicSelection,
)
from app.models.defense import ArchivePackage, DefenseExaminer, DefenseSession
from app.models.system import Notification, ReviewRecord
from app.models.user import College, Major, StudentProfile, SysUser, TeacherProfile
from app.shared.announcements import visible_announcements
from app.shared.cycle import academic_year_for

router = APIRouter(prefix="/dashboard", tags=["Dashboard"])

STAGE_CN = {"SELECTION": "选题", "OPENING": "开题材料", "MIDTERM": "中期材料", "FINAL": "终期材料", "MATERIAL": "毕业材料", "COMPLETED": "材料审核完成"}
RISK_CN = {"NORMAL": "正常", "WARNING": "警告", "HIGH": "高风险"}


def _current_year_cycles(db: Session):
    """当前学年的 cycle id 子查询 —— 后台"完成/毕业"类口径统一以此为范围(D63/D64)."""
    return select(GraduationCycle.id).where(GraduationCycle.academic_year == academic_year_for(db))


def _teacher_count(db: Session) -> int:
    return db.scalar(select(func.count(TeacherProfile.id))
                     .join(SysUser, SysUser.id == TeacherProfile.user_id)
                     .where(SysUser.deleted_at.is_(None)))


def _stage_review_counts(db: Session, model, year_cycles) -> tuple[int, int]:
    """同学年已有审核结论的记录，返回通过数及已审核数。"""
    conditions = [model.cycle_id.in_(year_cycles),
                  model.status.in_(("APPROVED", "REJECTED", "RESUBMIT_REQUIRED"))]
    if model is TopicSelection:
        # 驳回会释放 active_flag 以允许再申请，原记录仍有审核结论。
        conditions.append((model.active_flag == 1) | (model.status == "REJECTED"))
    approved, reviewed = db.execute(select(
        func.count(model.id).filter(model.status == "APPROVED"), func.count(model.id)
    ).where(*conditions)).one()
    return approved, reviewed


def _completed_count(db: Session) -> int:
    """D63/D64: "已完成/已毕业"唯一口径.

    只认 GraduationProcess.completed_at(progress.compute() 的结果投影, 见 app/shared/progress.py),
    并限定当前学年 cycle; 不再用 current_stage == "COMPLETED" 这个另立的字面值口径。
    """
    return db.execute(select(func.count(GraduationProcess.id)).where(
        GraduationProcess.completed_at.is_not(None),
        GraduationProcess.cycle_id.in_(_current_year_cycles(db)),
    )).scalar_one()


def _batch_names_and_titles(db: Session, student_id_set, topic_id_set):
    """批量取"学生姓名"与"题目名称"两张映射表(D76).

    旧写法在 dashboard 的两个 activity 端点里逐行 ``db.get(StudentProfile)`` /
    ``db.get(SysUser)`` / ``db.get(GraduationTopic)``, 5 类待办各 10 条时单次请求要打
    116 条 SQL(SQL 次数随待办行数线性增长)。这里两个集合各一次 IN 查询取回,
    与行数无关; 查不到的 id 由调用方回退成占位符, 口径与旧实现一致。
    """
    student_ids = {sid for sid in student_id_set if sid is not None}
    topic_ids = {tid for tid in topic_id_set if tid is not None}
    names = dict(db.execute(
        select(StudentProfile.id, SysUser.real_name)
        .join(SysUser, SysUser.id == StudentProfile.user_id)
        .where(StudentProfile.id.in_(student_ids))
    ).all()) if student_ids else {}
    titles = dict(db.execute(
        select(GraduationTopic.id, GraduationTopic.title)
        .where(GraduationTopic.id.in_(topic_ids))
    ).all()) if topic_ids else {}
    return names, titles


@router.get("/teacher-activity")
def teacher_activity(user: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)):
    """Teacher's own review queue, student stages and assigned defense sessions."""
    if user.role != "TEACHER":
        raise PermissionDeniedException("仅教师可查看本人工作台")

    selections = db.execute(select(TopicSelection).where(
        TopicSelection.teacher_id == user.profile_id, TopicSelection.status == "APPROVED",
        TopicSelection.active_flag == 1, TopicSelection.cycle_id.in_(_current_year_cycles(db)))).scalars().all()
    student_ids = list({s.student_id for s in selections})
    topic_ids = {s.student_id: s.topic_id for s in selections}
    stages = {stage: 0 for stage in ("SELECTION", "OPENING", "MIDTERM", "FINAL", "MATERIAL", "COMPLETED")}
    cycle_ids = [s.cycle_id for s in selections if s.cycle_id is not None]
    processes = db.execute(select(GraduationProcess).where(
        GraduationProcess.cycle_id.in_(cycle_ids))).scalars().all() if cycle_ids else []
    processes_by_cycle = {p.cycle_id: p for p in processes}
    current_processes = {s.student_id: processes_by_cycle[s.cycle_id]
                         for s in selections if s.cycle_id in processes_by_cycle}
    for student_id in student_ids:
        stage = current_processes[student_id].current_stage if student_id in current_processes else "SELECTION"
        stages[stage if stage in stages else "SELECTION"] += 1

    student_names = dict(db.execute(select(StudentProfile.id, SysUser.real_name)
                                    .join(SysUser, SysUser.id == StudentProfile.user_id)
                                    .where(StudentProfile.id.in_(student_ids))).all()) if student_ids else {}
    topic_names = dict(db.execute(select(GraduationTopic.id, GraduationTopic.title)
                                  .where(GraduationTopic.id.in_(set(topic_ids.values())))).all()) if topic_ids else {}

    review_types = {
        "TOPIC_SELECTION": ("选题审核", TopicSelection, "PENDING", "/teacher/selections"),
        "OPENING_REPORT": ("开题报告审核", OpeningReport, "SUBMITTED", "/teacher/opening"),
        "MIDTERM_REPORT": ("中期材料审核", MidtermReport, "SUBMITTED", "/teacher/midterm"),
        "FINAL_DEFENSE": ("终期材料审核", FinalDefense, "SUBMITTED", "/teacher/final"),
        "GRADUATION_MATERIAL": ("毕业材料审核", GraduationMaterial, "SUBMITTED", "/teacher/materials"),
    }
    # 5 类待办与"已完成"两块的行先捞齐(每类 2 条 SQL: count + limit), 再统一批量取姓名/题目(D76)
    pending_specs = []
    pending_count = 0
    for label, model, status, path in review_types.values():
        pending_count += db.execute(select(func.count(model.id)).where(
            model.teacher_id == user.profile_id, model.status == status)).scalar_one()
        rows = db.execute(select(model).where(model.teacher_id == user.profile_id, model.status == status)
                          .order_by(model.id.desc()).limit(10)).scalars().all()
        pending_specs.extend((label, path, model, row) for row in rows)

    # R1.1: 补充新流程待办 —— 学生自拟题目待审批 & 过程指导周报待批阅
    proposal_count = db.execute(select(func.count(GraduationTopic.id)).where(
        GraduationTopic.teacher_id == user.profile_id,
        GraduationTopic.origin == "STUDENT_PROPOSED",
        GraduationTopic.status == "PENDING_REVIEW",
        GraduationTopic.deleted_at.is_(None),
    )).scalar_one()
    proposal_rows = db.execute(select(GraduationTopic).where(
        GraduationTopic.teacher_id == user.profile_id,
        GraduationTopic.origin == "STUDENT_PROPOSED",
        GraduationTopic.status == "PENDING_REVIEW",
        GraduationTopic.deleted_at.is_(None),
    ).order_by(GraduationTopic.id.desc()).limit(10)).scalars().all()
    guidance_count = db.execute(select(func.count(GuidanceRecord.id)).where(
        GuidanceRecord.teacher_id == user.profile_id,
        GuidanceRecord.status == "PENDING_FEEDBACK",
    )).scalar_one()
    guidance_rows = db.execute(select(GuidanceRecord).where(
        GuidanceRecord.teacher_id == user.profile_id,
        GuidanceRecord.status == "PENDING_FEEDBACK",
    ).order_by(GuidanceRecord.id.desc()).limit(10)).scalars().all()
    pending_count += proposal_count + guidance_count

    acked_tb_cycles = set(db.execute(select(TaskBook.cycle_id).where(
        TaskBook.cycle_id.in_(cycle_ids), TaskBook.status == "ACKNOWLEDGED",
    )).scalars().all()) if cycle_ids else set()
    task_book_pending = sum(1 for cid in cycle_ids if cid not in acked_tb_cycles)

    reviewed = db.execute(select(ReviewRecord).where(ReviewRecord.reviewer_id == user.id,
                         ReviewRecord.action.in_(["APPROVE", "REJECT", "RETURN"]))
                          .order_by(ReviewRecord.id.desc()).limit(10)).scalars().all()

    # 审核记录的题目属于当时的业务单据，学生跨年换题后仍可回看原题目。
    reviewed_topics = {}
    for kind, (_, model, _, _) in review_types.items():
        ids = [r.business_id for r in reviewed if r.business_type == kind]
        if ids:
            records = db.execute(select(model.id, model.student_id, model.topic_id).where(model.id.in_(ids)))
            reviewed_topics.update({(kind, rid, sid): tid for rid, sid, tid in records})

    name_by_student, title_by_topic = _batch_names_and_titles(
        db,
        {spec[3].student_id for spec in pending_specs}
        | {r.student_id for r in reviewed}
        | {p.proposer_student_id for p in proposal_rows if p.proposer_student_id}
        | {g.student_id for g in guidance_rows},
        {spec[3].topic_id for spec in pending_specs if spec[3].topic_id}
        | set(reviewed_topics.values()),
    )

    pending = []
    for label, path, model, row in pending_specs:
        when = row.created_at if model is TopicSelection else row.submitted_at
        pending.append({"type": label, "student": name_by_student.get(row.student_id) or "学生",
                        "topic": title_by_topic.get(row.topic_id) or "—",
                        "time": when.isoformat() if when else None,
                        "status": "待审核", "path": path})
    for p in proposal_rows:
        pending.append({"type": "自拟题目审批", "student": name_by_student.get(p.proposer_student_id) or "学生",
                        "topic": p.title or "—",
                        "time": p.created_at.isoformat() if p.created_at else None,
                        "status": "待审核", "path": "/teacher/topics"})
    for g in guidance_rows:
        pending.append({"type": f"第{g.week_no}周指导周报", "student": name_by_student.get(g.student_id) or "学生",
                        "topic": topic_names.get(topic_ids.get(g.student_id), "—"),
                        "time": g.created_at.isoformat() if g.created_at else None,
                        "status": "待审核", "path": "/teacher/guidance"})
    pending.sort(key=lambda row: row["time"] or "", reverse=True)

    doing = []
    for student_id in student_ids:
        process = current_processes.get(student_id)
        if process and process.current_stage == "COMPLETED":
            continue
        topic = topic_names.get(topic_ids[student_id], "—")
        doing.append({"type": "毕业设计指导", "student": student_names.get(student_id, "学生"),
                      "topic": topic, "time": process.updated_at.isoformat() if process and process.updated_at else None,
                      "status": "进行中", "path": "/teacher/students"})
    doing.sort(key=lambda row: row["time"] or "", reverse=True)

    done_count = db.execute(select(func.count(ReviewRecord.id)).where(
        ReviewRecord.reviewer_id == user.id,
        ReviewRecord.action.in_(["APPROVE", "REJECT", "RETURN"]))).scalar_one()
    done = []
    for row in reviewed:
        label, _, _, path = review_types.get(row.business_type, ("材料审核", None, None, "/teacher/students"))
        topic_id = reviewed_topics.get((row.business_type, row.business_id, row.student_id))
        done.append({"type": label, "student": name_by_student.get(row.student_id) or "学生",
                     "topic": title_by_topic.get(topic_id) or "—",
                     "time": row.created_at.isoformat() if row.created_at else None,
                     "status": "已完成", "path": path})

    now = datetime.now()
    sessions = db.execute(select(DefenseSession).join(DefenseExaminer, DefenseExaminer.session_id == DefenseSession.id)
                          .where(DefenseExaminer.teacher_id == user.profile_id,
                                 DefenseSession.starts_at >= now,
                                 DefenseSession.status.in_(["PUBLISHED", "IN_PROGRESS"]))
                          .order_by(DefenseSession.starts_at).limit(5)).scalars().all()
    schedules = [{"id": s.id, "title": s.title or f"{s.stage}答辩", "starts_at": s.starts_at.isoformat(),
                  "ends_at": s.ends_at.isoformat(), "location": s.location or ("线上" if s.online_link else "待定")}
                 for s in sessions]
    published_topics = db.execute(select(func.count(GraduationTopic.id)).where(
        GraduationTopic.teacher_id == user.profile_id, GraduationTopic.status == "PUBLISHED",
        GraduationTopic.deleted_at.is_(None))).scalar_one()
    return ResponseUtil.success({"published_topics": published_topics, "student_stages": stages,
                                 "tasks": {"pending": pending[:10], "doing": doing[:10], "done": done},
                                 "task_counts": {"pending": pending_count, "doing": len(doing), "done": done_count},
                                 "pending_breakdown": {
                                     "proposals": proposal_count,
                                     "guidance": guidance_count,
                                     "task_books": task_book_pending,
                                 },
                                 "schedules": schedules})


@router.get("/analytics")
def admin_analytics(user: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)):
    """管理员统计页数据.

    口径(D63/D73): 进度类指标(通过率/月度提交/答辩结论/已完成)统一为当前学年;
    实体总量(学生/教师/题目)与待办队列保持全量, 由响应里的 scope_map 显式标注,
    不允许"同一响应内两种口径却不标注"。
    """
    from app.core.exceptions import PermissionDeniedException
    from app.models.defense import DefenseResult
    from app.models.enums import ResultStatus

    if user.role != "ADMIN":
        raise PermissionDeniedException("仅管理员可查看全局统计")

    academic_year = academic_year_for(db)  # 注意: 下方月份循环里 year 会被重绑定为公历年
    year_cycles = _current_year_cycles(db)  # 进度类统计的唯一范围
    active_students = StudentProfile.deleted_at.is_(None)
    student_total = db.execute(select(func.count(StudentProfile.id)).where(active_students)).scalar_one()
    teacher_total = _teacher_count(db)
    topic_total = db.execute(select(func.count(GraduationTopic.id)).where(GraduationTopic.deleted_at.is_(None))).scalar_one()
    selected_total = db.execute(select(func.count(func.distinct(TopicSelection.student_id))).where(
        TopicSelection.status == "APPROVED", TopicSelection.active_flag == 1,
        TopicSelection.cycle_id.in_(year_cycles))).scalar_one()
    completed_total = _completed_count(db)  # D63: 与 progress.compute() 同源 + 当前学年口径
    pending_total = sum(db.execute(select(func.count(model.id)).where(model.status == "SUBMITTED")).scalar_one()
                        for model in (OpeningReport, MidtermReport, FinalDefense, GraduationMaterial))
    pending_total += db.execute(select(func.count(TopicSelection.id)).where(
        TopicSelection.status == "PENDING", TopicSelection.active_flag == 1)).scalar_one()

    colleges = db.execute(
        select(College.name, func.count(StudentProfile.id))
        .join(StudentProfile, (StudentProfile.college_id == College.id) & active_students, isouter=True)
        .where(College.id.is_not(None))
        .group_by(College.id, College.name).order_by(College.id)
    ).all()
    majors = db.execute(
        select(Major.id, Major.name, func.count(StudentProfile.id))
        .join(StudentProfile, (StudentProfile.major_id == Major.id) & active_students, isouter=True)
        .group_by(Major.id, Major.name).order_by(Major.id)
    ).all()
    chosen_by_major = dict(db.execute(
        select(StudentProfile.major_id, func.count(func.distinct(TopicSelection.student_id)))
        .join(StudentProfile, StudentProfile.id == TopicSelection.student_id)
        .where(active_students, TopicSelection.status == "APPROVED", TopicSelection.active_flag == 1)
        .group_by(StudentProfile.major_id)
    ).all())
    major_items = []
    for major_id, name, total in majors:
        chosen = int(chosen_by_major.get(major_id, 0) or 0)
        major_items.append({"name": name, "total": total, "chosen": chosen,
                            "rate": round(chosen / total * 100, 1) if total else 0,
                            "unchosen": max(total - chosen, 0)})

    stage_models = [
        ("选题", TopicSelection), ("开题", OpeningReport), ("中期", MidtermReport),
        ("终期材料", FinalDefense), ("毕业材料", GraduationMaterial),
    ]
    pass_rates = []
    for name, model in stage_models:
        approved, reviewed = _stage_review_counts(db, model, year_cycles)
        pass_rates.append({"name": name, "value": round(approved / reviewed * 100, 1) if reviewed else 0})

    topic_types = db.execute(select(GraduationTopic.topic_type, func.count(GraduationTopic.id))
                             .where(GraduationTopic.deleted_at.is_(None))
                             .group_by(GraduationTopic.topic_type)).all()

    now = datetime.now()
    month_keys: list[tuple[int, int]] = []
    months: list[str] = []
    for offset in range(7, -1, -1):
        index = now.year * 12 + now.month - 1 - offset
        year, month_zero = divmod(index, 12)
        month_keys.append((year, month_zero + 1))
        months.append(f"{year}-{month_zero + 1:02d}")
    first_start = datetime(month_keys[0][0], month_keys[0][1], 1)
    last_y, last_m = month_keys[-1]
    last_end = datetime(last_y + (last_m == 12), (last_m % 12) + 1, 1)
    monthly = {}
    for name, model in stage_models[1:]:
        buckets = {k: 0 for k in month_keys}
        ts_rows = db.execute(select(model.submitted_at).where(
            model.submitted_at >= first_start, model.submitted_at < last_end,
            model.cycle_id.in_(year_cycles))).scalars().all()
        for ts in ts_rows:
            if ts is not None:
                key = (ts.year, ts.month)
                if key in buckets:
                    buckets[key] += 1
        monthly[name] = [buckets[k] for k in month_keys]

    result_rows = db.execute(select(DefenseResult.score, DefenseResult.decision).where(
        DefenseResult.stage == "FINAL", DefenseResult.status == ResultStatus.PUBLISHED.value,
        DefenseResult.cycle_id.in_(year_cycles))).all()
    grade_counts = {name: 0 for name in ("优秀", "良好", "中等", "及格", "不及格")}
    for score, decision in result_rows:
        if decision != "PASS" or score is None or score < 60:
            grade_counts["不及格"] += 1
        elif score >= 90:
            grade_counts["优秀"] += 1
        elif score >= 80:
            grade_counts["良好"] += 1
        elif score >= 70:
            grade_counts["中等"] += 1
        else:
            grade_counts["及格"] += 1

    return ResponseUtil.success({
        "cards": {"student_count": student_total, "teacher_count": teacher_total,
                  "topic_count": topic_total, "selected_count": selected_total,
                  "completed_count": completed_total, "pending_count": pending_total},
        "colleges": [{"name": name, "value": count} for name, count in colleges],
        "majors": major_items,
        "pass_rates": pass_rates,
        "topic_types": [{"name": name or "未分类", "value": count} for name, count in topic_types],
        "months": months,
        "month_series": [{"name": name, "data": values} for name, values in monthly.items()],
        "defense_results": [{"name": name, "value": count} for name, count in grade_counts.items()],
        "defense_total": len(result_rows),
        "scope": "current_year",
        "academic_year": academic_year,
        "scope_map": {
            "cards.completed_count": "current_year", "cards.selected_count": "current_year",
            "cards.pending_count": "all_years", "cards.student_count": "all_years",
            "cards.teacher_count": "all_years", "cards.topic_count": "all_years",
            "pass_rates": "current_year", "month_series": "current_year",
            "defense_results": "current_year",
            "colleges": "all_years", "majors": "all_years", "topic_types": "all_years",
        },
    })


@router.get("/admin-activity")
def admin_activity(user: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)):
    """Recent review work and student submissions for the administrator home."""
    from app.core.exceptions import PermissionDeniedException

    if user.role != "ADMIN":
        raise PermissionDeniedException("仅管理员可查看全局待办")

    stage_models = [
        ("选题审核", TopicSelection, "selection", "/admin/selections"),
        ("开题审核", OpeningReport, "opening", "/admin/opening"),
        ("中期审核", MidtermReport, "midterm", "/admin/midterm"),
        ("终期审核", FinalDefense, "final", "/admin/final"),
        ("毕业材料", GraduationMaterial, "material", "/admin/materials"),
    ]
    counts = []
    todo_specs = []
    for label, model, kind, path in stage_models:
        conditions = [model.status == ("PENDING" if model is TopicSelection else "SUBMITTED")]
        if model is TopicSelection:
            conditions.append(model.active_flag == 1)
        count = db.execute(select(func.count(model.id)).where(*conditions)).scalar_one()
        counts.append({"label": label, "count": count})
        date_field = model.created_at if model is TopicSelection else model.submitted_at
        pending = db.execute(select(model.student_id, date_field).where(*conditions)
                             .order_by(date_field.desc()).limit(5)).all()
        todo_specs.append((label, kind, path, pending))

    # R1.1: 补充「题目审核」与「待审归档」待办
    pending_topics_count = db.execute(select(func.count(GraduationTopic.id)).where(
        GraduationTopic.status == "PENDING_REVIEW", GraduationTopic.deleted_at.is_(None),
    )).scalar_one()
    counts.append({"label": "题目审核", "count": pending_topics_count})
    pending_topics = db.execute(select(GraduationTopic.title, GraduationTopic.created_at).where(
        GraduationTopic.status == "PENDING_REVIEW", GraduationTopic.deleted_at.is_(None),
    ).order_by(GraduationTopic.created_at.desc()).limit(5)).all()

    pending_archives_count = db.execute(select(func.count(ArchivePackage.id)).where(
        ArchivePackage.status == "PENDING",
    )).scalar_one()
    counts.append({"label": "归档审核", "count": pending_archives_count})
    pending_archives = db.execute(select(ArchivePackage.student_id, ArchivePackage.created_at).where(
        ArchivePackage.status == "PENDING",
    ).order_by(ArchivePackage.created_at.desc()).limit(5)).all()

    recent = db.execute(select(ReviewRecord).where(ReviewRecord.action.in_(["SUBMIT", "RESUBMIT"]))
                        .order_by(ReviewRecord.created_at.desc(), ReviewRecord.id.desc()).limit(5)).scalars().all()

    # 待办与最近提交两块共用一次批量姓名查询(D76)
    name_by_student, _ = _batch_names_and_titles(
        db,
        {student_id for _, _, _, pending in todo_specs for student_id, _ in pending}
        | {student_id for student_id, _ in pending_archives if student_id}
        | {record.student_id for record in recent},
        (),
    )

    todos = []
    for label, kind, path, pending in todo_specs:
        for student_id, date in pending:
            todos.append({"text": f"{name_by_student.get(student_id) or '学生'}的{label}待处理", "cat": label,
                          "date": date.isoformat()[:10] if date else "", "kind": kind, "path": path,
                          "sort_date": date.isoformat() if date else ""})
    for title, date in pending_topics:
        todos.append({"text": f"题目《{(title or '')[:22]}》待教务审批", "cat": "题目审核",
                      "date": date.isoformat()[:10] if date else "", "kind": "topic", "path": "/admin/topics",
                      "sort_date": date.isoformat() if date else ""})
    for student_id, date in pending_archives:
        todos.append({"text": f"{name_by_student.get(student_id) or '学生'}的毕业成果归档待确认", "cat": "归档审核",
                      "date": date.isoformat()[:10] if date else "", "kind": "archive", "path": "/admin/archive",
                      "sort_date": date.isoformat() if date else ""})
    todos.sort(key=lambda item: item["sort_date"], reverse=True)
    for todo in todos:
        todo.pop("sort_date")

    business_cn = {
        "TOPIC_SELECTION": "选题申请", "OPENING_REPORT": "开题报告",
        "MIDTERM_REPORT": "中期材料", "FINAL_DEFENSE": "终期材料",
        "GRADUATION_MATERIAL": "毕业材料", "TASK_BOOK": "任务书",
        "GUIDANCE": "过程指导周报", "ARCHIVE": "成果归档",
    }
    submissions = []
    for record in recent:
        submissions.append({"name": name_by_student.get(record.student_id) or "学生",
                            "content": business_cn.get(record.business_type, record.business_type),
                            "time": record.created_at.isoformat()[:19].replace("T", " ") if record.created_at else "",
                            "status": "待审核" if record.after_status in ("PENDING", "SUBMITTED") else record.after_status})
    return ResponseUtil.success({"counts": counts, "todos": todos[:10], "submissions": submissions})


@router.get("/home")
def home(user: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)):
    announcements = db.execute(
        visible_announcements().limit(5)
    ).scalars().all()
    ann_items = [{"id": a.id, "title": a.title, "priority": a.priority,
                  "publish_time": a.publish_time.isoformat() if a.publish_time else None} for a in announcements]
    unread = db.execute(select(func.count(Notification.id)).where(Notification.user_id == user.id, Notification.is_read == 0)).scalar()

    if user.role == "ADMIN":
        year = academic_year_for(db)
        year_cycles = _current_year_cycles(db)  # D73: 进度类卡片统一当前学年
        data = {
            "role": "ADMIN",
            "cards": {
                "student_count": db.execute(select(func.count(StudentProfile.id)).where(StudentProfile.deleted_at.is_(None))).scalar(),
                "teacher_count": _teacher_count(db),
                "topic_count": db.execute(select(func.count(GraduationTopic.id)).where(GraduationTopic.deleted_at.is_(None))).scalar(),
                "selected_count": db.execute(select(func.count(TopicSelection.id)).where(
                    TopicSelection.status == "APPROVED", TopicSelection.active_flag == 1,
                    TopicSelection.cycle_id.in_(year_cycles))).scalar(),
                "completed_count": _completed_count(db),  # D63: 唯一口径, 见 _completed_count
                "risk_count": db.execute(select(func.count(GraduationProcess.id)).where(
                    GraduationProcess.risk_level.in_(["WARNING", "HIGH"]),
                    GraduationProcess.cycle_id.in_(year_cycles))).scalar(),
                "pending_topics": db.execute(select(func.count(GraduationTopic.id)).where(
                    GraduationTopic.status == "PENDING_REVIEW", GraduationTopic.deleted_at.is_(None))).scalar(),
                "pending_archives": db.execute(select(func.count(ArchivePackage.id)).where(
                    ArchivePackage.status == "PENDING")).scalar(),
            },
            # 同一屏不允许两种口径混排而不标注: 进度类当前学年, 实体总量全量
            "scope": "current_year", "academic_year": year,
            "scope_map": {
                "cards.completed_count": "current_year", "cards.risk_count": "current_year",
                "cards.selected_count": "current_year",
                "cards.student_count": "all_years", "cards.teacher_count": "all_years",
                "cards.topic_count": "all_years",
                "cards.pending_topics": "all_years", "cards.pending_archives": "all_years",
            },
            "announcements": ann_items, "unread": unread,
        }
        return ResponseUtil.success(data)

    if user.role == "TEACHER":
        year = academic_year_for(db)
        year_cycles = _current_year_cycles(db)
        pending_selections = db.execute(select(func.count(TopicSelection.id)).where(TopicSelection.teacher_id == user.profile_id, TopicSelection.status == "PENDING")).scalar()
        pending_opening = db.execute(select(func.count(OpeningReport.id)).where(OpeningReport.teacher_id == user.profile_id, OpeningReport.status == "SUBMITTED")).scalar()
        pending_midterm = db.execute(select(func.count(MidtermReport.id)).where(MidtermReport.teacher_id == user.profile_id, MidtermReport.status == "SUBMITTED")).scalar()
        pending_final = db.execute(select(func.count(FinalDefense.id)).where(FinalDefense.teacher_id == user.profile_id, FinalDefense.status == "SUBMITTED")).scalar()
        pending_material = db.execute(select(func.count(GraduationMaterial.id)).where(GraduationMaterial.teacher_id == user.profile_id, GraduationMaterial.status == "SUBMITTED")).scalar()
        pending_proposals = db.execute(select(func.count(GraduationTopic.id)).where(
            GraduationTopic.teacher_id == user.profile_id,
            GraduationTopic.origin == "STUDENT_PROPOSED",
            GraduationTopic.status == "PENDING_REVIEW",
            GraduationTopic.deleted_at.is_(None),
        )).scalar()
        pending_guidance = db.execute(select(func.count(GuidanceRecord.id)).where(
            GuidanceRecord.teacher_id == user.profile_id, GuidanceRecord.status == "PENDING_FEEDBACK",
        )).scalar()
        sel_rows = db.execute(select(TopicSelection.student_id, TopicSelection.cycle_id).where(
            TopicSelection.teacher_id == user.profile_id, TopicSelection.status == "APPROVED",
            TopicSelection.active_flag == 1, TopicSelection.cycle_id.in_(year_cycles),
        )).all()
        student_ids = [r[0] for r in sel_rows]
        sel_cycle_ids = [r[1] for r in sel_rows if r[1] is not None]
        acked_tbs = set(db.execute(select(TaskBook.cycle_id).where(
            TaskBook.cycle_id.in_(sel_cycle_ids), TaskBook.status == "ACKNOWLEDGED",
        )).scalars().all()) if sel_cycle_ids else set()
        pending_task_books = sum(1 for cid in sel_cycle_ids if cid not in acked_tbs)
        risk = db.execute(select(func.count(GraduationProcess.id)).where(
            GraduationProcess.student_id.in_(student_ids),
            GraduationProcess.risk_level.in_(["WARNING", "HIGH"]),
            GraduationProcess.cycle_id.in_(year_cycles))).scalar() if student_ids else 0
        data = {
            "role": "TEACHER",
            "cards": {
                "topic_count": db.execute(select(func.count(GraduationTopic.id)).where(GraduationTopic.teacher_id == user.profile_id, GraduationTopic.deleted_at.is_(None))).scalar(),
                "student_count": len(student_ids),
                "pending_selections": pending_selections, "pending_opening": pending_opening,
                "pending_midterm": pending_midterm, "pending_final": pending_final,
                "pending_material": pending_material, "pending_proposals": pending_proposals,
                "pending_guidance": pending_guidance, "pending_task_books": pending_task_books,
                "risk_count": risk,
            },
            "scope": "current_year", "academic_year": year,
            "scope_map": {
                "cards.risk_count": "current_year", "cards.student_count": "current_year",
                "cards.pending_task_books": "current_year",
                "cards.topic_count": "all_years", "cards.pending_selections": "all_years",
                "cards.pending_opening": "all_years", "cards.pending_midterm": "all_years",
                "cards.pending_final": "all_years", "cards.pending_material": "all_years",
                "cards.pending_proposals": "all_years", "cards.pending_guidance": "all_years",
            },
            "announcements": ann_items, "unread": unread,
        }
        return ResponseUtil.success(data)

    # STUDENT
    from app.shared import sysconfig
    from app.shared.cycle import get_active_cycle
    from app.shared.progress import ProgressService
    from app.shared.workflow import GraduationWorkflowService

    process = GraduationWorkflowService.get_process(db, user.profile_id)
    cycle = get_active_cycle(db, user.profile_id)
    tb = db.execute(select(TaskBook).where(TaskBook.cycle_id == cycle.id)).scalar_one_or_none() if cycle else None
    tb_status = tb.status if tb else "NOT_CREATED"
    tb_cn = {"NOT_CREATED": "待导师下发", "DRAFT": "导师起草中", "ISSUED": "待签收", "ACKNOWLEDGED": "已签收"}.get(tb_status, tb_status)
    guidance_confirmed = db.execute(select(func.count(GuidanceRecord.id)).where(
        GuidanceRecord.cycle_id == cycle.id, GuidanceRecord.status == "CONFIRMED",
    )).scalar_one() if cycle else 0
    guidance_min = int(sysconfig.get_all(db).get("min_guidance_records") or 0)
    mat = db.execute(select(GraduationMaterial).where(
        GraduationMaterial.cycle_id == cycle.id
    )).scalar_one_or_none() if cycle else None
    max_plag = float(sysconfig.get_all(db).get("max_plagiarism_rate") or 30)
    plag_rate = float(mat.plagiarism_rate) if (mat and mat.plagiarism_rate is not None) else None
    plag_passed = (plag_rate <= max_plag) if plag_rate is not None else None

    todos = []
    todo_items = []
    if process is None:
        todos.append("请前往题目中心选择毕业设计题目")
        todo_items.append({"text": "请前往题目中心选择毕业设计题目（支持自拟申报）", "path": "/student/topics", "level": "info"})
    else:
        if tb_status == "ISSUED":
            msg = "导师已下发毕业设计任务书，请尽快查阅并签收"
            todos.append(msg)
            todo_items.append({"text": msg, "path": "/student/task-book", "level": "warn"})
        stage_map = {
            "OPENING": ("请填写并提交开题报告", "/student/opening"),
            "MIDTERM": ("请填写并提交中期报告", "/student/midterm"),
            "FINAL": ("请填写并提交终期答辩材料", "/student/final"),
            "MATERIAL": ("请上传毕业论文等毕业材料", "/student/material"),
        }
        if process.current_stage in stage_map:
            text, path = stage_map[process.current_stage]
            todos.append(text)
            todo_items.append({"text": text, "path": path, "level": "info"})
        if guidance_min > 0 and guidance_confirmed < guidance_min:
            msg = f"过程指导周报已确认 {guidance_confirmed}/{guidance_min} 次，请按时打卡记录"
            todos.append(msg)
            todo_items.append({"text": msg, "path": "/student/guidance", "level": "warn"})
        if plag_rate is not None and plag_passed is False:
            msg = f"毕业材料查重率 {plag_rate:.1f}% 超过上限 {max_plag:.0f}%，请修改降重后更新"
            todos.append(msg)
            todo_items.append({"text": msg, "path": "/student/material", "level": "warn"})
        if process.risk_level != "NORMAL":
            msg = f"风险提示: {process.risk_reason or '进度存在风险, 请尽快推进'}"
            todos.append(msg)
            todo_items.append({"text": msg, "path": "/student/progress", "level": "warn"})
    data = {
        "role": "STUDENT",
        "cards": {
            "progress_percent": process.progress_percent if process else 0,
            "current_stage": process.current_stage if process else "SELECTION",
            "current_stage_cn": STAGE_CN.get(process.current_stage, "选题") if process else "选题",
            "risk_level": process.risk_level if process else "NORMAL",
            "task_book_status": tb_status,
            "task_book_status_cn": tb_cn,
            "guidance_confirmed": guidance_confirmed,
            "guidance_min_required": guidance_min,
            "plagiarism_rate": plag_rate,
            "plagiarism_passed": plag_passed,
        },
        "deadline_info": ProgressService.stage_deadline_info(db, process.current_stage if process else "SELECTION"),
        "todos": todos, "todo_items": todo_items, "announcements": ann_items, "unread": unread,
    }
    return ResponseUtil.success(data)


@router.get("/stats")
def admin_stats(user: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)):
    if user.role != "ADMIN":
        from app.core.exceptions import PermissionDeniedException

        raise PermissionDeniedException("仅管理员可查看全局统计")

    # D73: 进度类指标统一当前学年; 实体总量(学生总数/教师工作量/AI 用量)保持全量,
    # 由响应 scope_map 显式标注, 前端可据此加"当前学年/全量"标签。
    year = academic_year_for(db)
    year_cycles = _current_year_cycles(db)

    total_students = db.execute(select(func.count(StudentProfile.id)).where(
        StudentProfile.deleted_at.is_(None))).scalar_one()

    # 进度分布(饼图) —— 当前学年
    stage_dist_rows = db.execute(
        select(GraduationProcess.current_stage, func.count(GraduationProcess.id))
        .where(GraduationProcess.cycle_id.in_(year_cycles))
        .group_by(GraduationProcess.current_stage)
    ).all()
    no_selection = db.execute(
        select(func.count(StudentProfile.id)).where(
            StudentProfile.deleted_at.is_(None),
            ~StudentProfile.id.in_(select(TopicSelection.student_id).where(TopicSelection.active_flag == 1)),
        )
    ).scalar()
    stage_dist = [{"name": "未选题", "value": no_selection}] + [
        {"name": STAGE_CN.get(s, s), "value": c} for s, c in stage_dist_rows
    ]

    # D66: 各阶段通过情况 —— 统一 {name, value, total} 三元组, 比率由前端 value/total 计算,
    # 不再把裸计数塞进 value 冒充比率; 计数全部带当前学年 cycle 条件(与完成口径同源同域)。
    selected = db.execute(select(func.count(func.distinct(TopicSelection.student_id))).where(
        TopicSelection.status == "APPROVED", TopicSelection.active_flag == 1,
        TopicSelection.cycle_id.in_(year_cycles))).scalar_one()

    year_process_total = db.execute(select(func.count(GraduationProcess.id)).where(
        GraduationProcess.cycle_id.in_(year_cycles))).scalar_one()
    pass_counts = []
    for _name, _model in (("选题", TopicSelection), ("开题", OpeningReport),
                          ("中期", MidtermReport), ("终期", FinalDefense)):
        _approved, _reviewed = _stage_review_counts(db, _model, year_cycles)
        pass_counts.append({"name": _name, "value": _approved, "total": _reviewed})
    # D64: "已毕业"柱与后台"已完成"同源(completed_at 投影 + 当前学年), 不再数材料审核通过
    pass_counts.append({"name": "已毕业", "value": _completed_count(db), "total": year_process_total})

    # 最近7天提交趋势(折线图)
    trend = []
    for i in range(6, -1, -1):
        day = (datetime.now() - timedelta(days=i)).date()
        next_day = day + timedelta(days=1)
        count = 0
        for model in (OpeningReport, MidtermReport, FinalDefense, GraduationMaterial):
            count += db.execute(
                select(func.count(model.id)).where(
                    model.submitted_at >= day, model.submitted_at < next_day,
                    model.cycle_id.in_(year_cycles))
            ).scalar()
        trend.append({"date": day.isoformat(), "value": count})

    # 教师指导人数(横向柱状图)
    supervision_rows = db.execute(
        select(SysUser.real_name, func.count(TopicSelection.id))
        .join(TeacherProfile, TeacherProfile.user_id == SysUser.id)
        .join(TopicSelection, TopicSelection.teacher_id == TeacherProfile.id)
        .where(TopicSelection.status == "APPROVED", TopicSelection.active_flag == 1)
        .group_by(SysUser.real_name).order_by(func.count(TopicSelection.id).desc()).limit(10)
    ).all()
    supervision = [{"name": name, "value": c} for name, c in supervision_rows]

    # 风险分布 —— 当前学年(与 completed/pass_counts 同域)
    risk_rows = db.execute(
        select(GraduationProcess.risk_level, func.count(GraduationProcess.id))
        .where(GraduationProcess.cycle_id.in_(year_cycles))
        .group_by(GraduationProcess.risk_level)
    ).all()
    risk_dist = [{"name": RISK_CN.get(r, r), "value": c} for r, c in risk_rows]

    # AI 使用统计
    ai_total = db.execute(select(func.count(AIUsageLog.id))).scalar()
    ai_today = db.execute(select(func.count(AIUsageLog.id)).where(AIUsageLog.created_at >= datetime.now().replace(hour=0, minute=0, second=0))).scalar()
    scene_rows = db.execute(
        select(AIUsageLog.scene, func.count(AIUsageLog.id))
        .where(AIUsageLog.scene.is_not(None)).group_by(AIUsageLog.scene)
        .order_by(func.count(AIUsageLog.id).desc())
    ).all()
    scene_cn = {
        "GENERATE_QUESTIONS": "生成问题", "DEFENSE_QA": "回答评价",
        "PROGRESS_ANALYSIS": "进度分析", "PPT_OUTLINE": "PPT大纲", "QA": "知识问答",
    }
    ai_scenes = [{"name": scene_cn.get(s, s), "value": c} for s, c in scene_rows]

    return ResponseUtil.success({
        "stage_distribution": stage_dist,
        "pass_counts": pass_counts,
        "student_total": total_students,
        "selected_total": selected,
        "submit_trend": trend,
        "supervision": supervision,
        "risk_distribution": risk_dist,
        "ai_usage": {"total": ai_total, "today": ai_today, "scenes": ai_scenes},
        "scope": "current_year",
        "academic_year": year,
        "scope_map": {
            "stage_distribution": "current_year", "pass_counts": "current_year",
            "submit_trend": "current_year", "risk_distribution": "current_year",
            "selected_total": "current_year",
            "student_total": "all_years", "no_selection": "all_years",
            "supervision": "all_years", "ai_usage": "all_years",
        },
    })


@router.get("/defense-stats")
def defense_stats(user: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)):
    """答辩/评审/归档运营统计(roadmap P4.3): 场次容量、未分配评委、待评审、延期、归档完成率."""
    from app.models.defense import (
        ArchivePackage,
        DefenseAssignment,
        DefenseExaminer,
        DefenseResult,
        DefenseSession,
        ExaminerScore,
    )
    from app.models.enums import ArchiveStatus, ResultStatus, ScoreStatus, SeatStatus
    from app.models.enums import SessionStatus as SS

    if user.role != "ADMIN":
        from app.core.exceptions import PermissionDeniedException

        raise PermissionDeniedException("仅管理员可查看全局统计")

    active_sessions = select(DefenseSession.id).where(
        DefenseSession.status.in_([SS.PUBLISHED.value, SS.IN_PROGRESS.value]))
    total_capacity = db.execute(
        select(func.coalesce(func.sum(DefenseSession.capacity), 0))
        .where(DefenseSession.status.in_([SS.DRAFT.value, SS.READY.value, SS.PUBLISHED.value, SS.IN_PROGRESS.value]))
    ).scalar()
    assigned_total = db.execute(
        select(func.count(DefenseAssignment.id))
        .join(DefenseSession, DefenseSession.id == DefenseAssignment.session_id)
        .where(DefenseSession.status.in_([SS.DRAFT.value, SS.READY.value, SS.PUBLISHED.value, SS.IN_PROGRESS.value]))
    ).scalar()

    sessions_no_examiner = db.execute(
        select(func.count(DefenseSession.id)).where(
            DefenseSession.id.in_(active_sessions),
            ~DefenseSession.id.in_(select(DefenseExaminer.session_id)),
        )
    ).scalar()

    # 待评审: 有效场次中尚无有效 SUBMITTED 评分的席位(单条 SQL 避免全表拉取与 O(N*M))
    scored_exists = select(ExaminerScore.id).where(
        ExaminerScore.assignment_id == DefenseAssignment.id,
        ExaminerScore.status == ScoreStatus.SUBMITTED.value,
    ).exists()
    pending_review = db.execute(
        select(func.count(DefenseAssignment.id))
        .join(DefenseSession, DefenseSession.id == DefenseAssignment.session_id)
        .where(DefenseSession.status.in_([SS.PUBLISHED.value, SS.IN_PROGRESS.value]), ~scored_exists)
    ).scalar() or 0

    postponed = db.execute(
        select(func.count(DefenseAssignment.id)).where(DefenseAssignment.seat_status == SeatStatus.POSTPONED.value)
    ).scalar()

    # 归档完成率: 归档数 / 归档达标数(终期结论 PUBLISHED PASS 且材料 APPROVED 的流程)
    # D65: 分母按 cycle 去重 —— 一个 cycle 有多份材料/多条结论时只算一个应归档单元, 归档率不会虚高
    eligible_cycles = db.execute(
        select(DefenseResult.cycle_id)
        .join(GraduationMaterial, GraduationMaterial.cycle_id == DefenseResult.cycle_id)
        .where(DefenseResult.stage == "FINAL", DefenseResult.status == ResultStatus.PUBLISHED.value,
               DefenseResult.decision == "PASS", GraduationMaterial.status == "APPROVED")
        .distinct()
    ).scalars().all()
    archived = db.execute(
        select(func.count(func.distinct(ArchivePackage.cycle_id))).where(
            ArchivePackage.cycle_id.in_(eligible_cycles) if eligible_cycles else ArchivePackage.id.is_(None),
            ArchivePackage.status == ArchiveStatus.ARCHIVED.value)
    ).scalar()
    results_published = db.execute(
        select(func.count(DefenseResult.id)).where(DefenseResult.status == ResultStatus.PUBLISHED.value)).scalar()

    return ResponseUtil.success({
        "capacity_total": int(total_capacity),
        "assigned_total": assigned_total,
        "sessions_no_examiner": sessions_no_examiner,
        "pending_review": pending_review,
        "postponed": postponed,
        "archive_eligible": len(eligible_cycles),
        "archive_archived": archived,
        "archive_rate": round(archived / len(eligible_cycles) * 100, 1) if eligible_cycles else 0,
        "results_published": results_published,
    })
