"""资格核对清单、绿色候选与入场复查共用一套逐流程的判定。"""
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models.business import (
    FinalDefense,
    GraduationCycle,
    GraduationMaterial,
    GraduationTopic,
    GuidanceRecord,
    MidtermReport,
    OpeningReport,
    TaskBook,
)
from app.models.defense import DefenseAssignment, DefenseResult, DefenseSession
from app.models.enums import ResultStatus, SeatStatus, SessionStatus
from app.models.user import StudentProfile, SysUser, TeacherProfile
from app.shared import sysconfig
from app.shared.cycle import active_cycle_ids


def needs_retake(seat: DefenseAssignment, session: DefenseSession, result: DefenseResult | None) -> bool:
    """重复排期只能来自最近一次已明确需要重排的席位。"""
    if session.status != SessionStatus.FINISHED.value and seat.seat_status in (
        SeatStatus.SCHEDULED.value, SeatStatus.ATTENDED.value,
    ):
        return False
    return bool(
        (result and result.status == ResultStatus.PUBLISHED.value and result.decision in ("FAIL", "POSTPONED"))
        or seat.seat_status in (SeatStatus.ABSENT.value, SeatStatus.POSTPONED.value, SeatStatus.RETAKE.value)
    )


def eligibility_report(db: Session, year: str, stage: str, *, selected: list[int] | None = None) -> dict:
    cfg = sysconfig.get_all(db, use_cache=False)
    require_tb = cfg.get("require_task_book_ack") == "true"
    min_guidance = int(cfg.get("min_guidance_records") or 0)
    max_plag = float(cfg.get("max_plagiarism_rate") or 30)
    enforce_plag = cfg.get("enforce_plagiarism_gate") == "true"

    cycles_stmt = select(GraduationCycle).where(
        GraduationCycle.academic_year == year, GraduationCycle.id.in_(active_cycle_ids()),
        GraduationCycle.topic_id.is_not(None),
    )
    if selected is not None:
        cycles_stmt = cycles_stmt.where(GraduationCycle.id.in_(selected))
    cycles = db.scalars(cycles_stmt.order_by(GraduationCycle.id)).all()
    cycle_ids = [c.id for c in cycles]
    stu_ids = [c.student_id for c in cycles]
    tea_ids = {c.teacher_id for c in cycles if c.teacher_id}
    topic_ids = {c.topic_id for c in cycles if c.topic_id}

    stu_map = {
        sp.id: (u.real_name, sp.student_no)
        for sp, u in db.execute(
            select(StudentProfile, SysUser).join(SysUser, SysUser.id == StudentProfile.user_id)
            .where(StudentProfile.id.in_(stu_ids))
        ).all()
    }
    tea_map = dict(db.execute(
        select(TeacherProfile.id, SysUser.real_name)
        .join(SysUser, SysUser.id == TeacherProfile.user_id)
        .where(TeacherProfile.id.in_(tea_ids))
    ).all()) if tea_ids else {}
    topic_map = dict(db.execute(
        select(GraduationTopic.id, GraduationTopic.title).where(GraduationTopic.id.in_(topic_ids))
    ).all()) if topic_ids else {}

    # 各项条件必须属于同一毕业流程，往届已签收的任务书、周报和通过记录不能补本届的缺口。
    def status_map(model):
        return {(cid, sid, tid): status for cid, sid, tid, status in db.execute(
            select(model.cycle_id, model.student_id, model.topic_id, model.status).where(model.cycle_id.in_(cycle_ids)))}

    tb_map = status_map(TaskBook)
    guidance_counts = {(cid, sid): count for cid, sid, count in db.execute(
        select(GuidanceRecord.cycle_id, GuidanceRecord.student_id, func.count(GuidanceRecord.id))
        .where(GuidanceRecord.cycle_id.in_(cycle_ids), GuidanceRecord.status == "CONFIRMED")
        .group_by(GuidanceRecord.cycle_id, GuidanceRecord.student_id))}
    opening_map = status_map(OpeningReport)
    midterm_map = status_map(MidtermReport)
    final_map = status_map(FinalDefense)
    mat_map = {(cid, sid, tid): float(rate) if rate is not None else None for cid, sid, tid, rate in db.execute(
        select(GraduationMaterial.cycle_id, GraduationMaterial.student_id,
               GraduationMaterial.topic_id, GraduationMaterial.plagiarism_rate)
        .where(GraduationMaterial.cycle_id.in_(cycle_ids)))}
    scheduled_cycles = set(db.scalars(
        select(DefenseAssignment.cycle_id)
        .join(DefenseSession, DefenseSession.id == DefenseAssignment.session_id)
        .where(
            DefenseAssignment.cycle_id.in_(cycle_ids),
            DefenseSession.stage == stage,
            DefenseSession.status != SessionStatus.CANCELLED.value,
            # 缺席、延期、未通过等已有记录的学生归入二辩候选，不能重复占用首辩名单。
        )
    ).all())

    items = []
    passed_cnt = 0
    unscheduled_passed_cnt = 0
    for c in cycles:
        sname, sno = stu_map.get(c.student_id, ("—", "—"))
        key = (c.id, c.student_id, c.topic_id)
        topic_ok = c.topic_id is not None

        tb_status = tb_map.get(key)
        tb_acked = tb_status == "ACKNOWLEDGED"
        task_book_ok = tb_acked or (not require_tb)
        tb_detail = "已签收" if tb_acked else ("未签收(未开硬门槛)" if not require_tb else "未签收")

        g_cnt = int(guidance_counts.get((c.id, c.student_id), 0))
        guidance_ok = g_cnt >= min_guidance
        g_detail = f"{g_cnt}/{min_guidance} 次" if min_guidance > 0 else f"{g_cnt} 次"

        op_st = opening_map.get(key, "NOT_SUBMITTED")
        mid_st = midterm_map.get(key, "NOT_SUBMITTED")
        fin_st = final_map.get(key, "NOT_SUBMITTED")
        if stage == "OPENING":
            stage_reports_ok = op_st in ("SUBMITTED", "APPROVED")
            stage_detail = "开题已交" if stage_reports_ok else "开题未提交"
        elif stage == "MIDTERM":
            stage_reports_ok = (op_st == "APPROVED") and (mid_st in ("SUBMITTED", "APPROVED"))
            stage_detail = "开题通过且中期已交" if stage_reports_ok else (
                "开题未通过" if op_st != "APPROVED" else "中期未提交"
            )
        else:
            stage_reports_ok = (
                op_st == "APPROVED" and mid_st == "APPROVED" and fin_st in ("SUBMITTED", "APPROVED")
            )
            missing_parts = []
            if op_st != "APPROVED":
                missing_parts.append("开题未过")
            if mid_st != "APPROVED":
                missing_parts.append("中期未过")
            if fin_st not in ("SUBMITTED", "APPROVED"):
                missing_parts.append("终期未交")
            stage_detail = "前置阶段齐全" if stage_reports_ok else "、".join(missing_parts)

        plag_rate = mat_map.get(key)
        if stage != "FINAL":
            plagiarism_ok = True
            plag_detail = "非终期免查"
        elif plag_rate is not None:
            plagiarism_ok = plag_rate <= max_plag
            plag_detail = f"{plag_rate:.1f}% (≤{max_plag:g}%)" if plagiarism_ok else f"{plag_rate:.1f}% 超标(>{max_plag:g}%)"
        else:
            plagiarism_ok = not enforce_plag
            plag_detail = "未登记(未开硬门槛)" if not enforce_plag else "未登记查重率"

        all_passed = topic_ok and task_book_ok and guidance_ok and stage_reports_ok and plagiarism_ok
        already_scheduled = c.id in scheduled_cycles
        if all_passed:
            passed_cnt += 1
            if not already_scheduled:
                unscheduled_passed_cnt += 1

        items.append({
            "cycle_id": c.id,
            "student_id": c.student_id,
            "student_name": sname,
            "student_no": sno,
            "topic_title": topic_map.get(c.topic_id, "—"),
            "teacher_name": tea_map.get(c.teacher_id, "—"),
            "already_scheduled": already_scheduled,
            "all_passed": all_passed,
            "checks": {
                "topic_ok": topic_ok,
                "task_book_ok": task_book_ok,
                "task_book_detail": tb_detail,
                "guidance_ok": guidance_ok,
                "guidance_count": g_cnt,
                "guidance_detail": g_detail,
                "stage_reports_ok": stage_reports_ok,
                "stage_reports_detail": stage_detail,
                "plagiarism_ok": plagiarism_ok,
                "plagiarism_rate": plag_rate,
                "plagiarism_detail": plag_detail,
            },
        })

    return {
        "academic_year": year,
        "stage": stage,
        "thresholds": {
            "require_task_book_ack": require_tb,
            "min_guidance_records": min_guidance,
            "max_plagiarism_rate": max_plag,
            "enforce_plagiarism_gate": enforce_plag,
        },
        "summary": {
            "total": len(items),
            "passed": passed_cnt,
            "unscheduled_passed": unscheduled_passed_cnt,
            "already_scheduled": len(scheduled_cycles),
        },
        "items": items,
    }
