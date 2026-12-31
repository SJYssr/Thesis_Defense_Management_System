"""阶段原件只由当前学生上传。草稿替换不能破坏已经送审的快照。"""
from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

from fastapi import UploadFile
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.exceptions import ConflictException, FileException
from app.models.business import GraduationTopic
from app.models.user import StudentProfile
from app.shared import state_machine
from app.shared.report_files import release_draft, store_report, verify_original

if TYPE_CHECKING:
    from app.modules.stages.engine import StageEngine


def verify_file(db: Session, cfg, report, *, user_id: int | None = None) -> None:
    owner = db.scalar(select(StudentProfile.user_id).where(StudentProfile.id == report.student_id))
    if not owner or (user_id is not None and owner != user_id):
        raise FileException("报告与当前学生不匹配")
    verify_original(db, report.file_id, "STAGE_" + cfg.stage.value, report.id, uploader_id=owner)


def upload_report(db: Session, engine: StageEngine, user, file: UploadFile, expected_draft: str) -> dict:
    """一次事务内完成草稿换件和文件认领。校验失败不覆盖原件。"""
    from app.modules.stages.engine import Actor

    cfg = engine.cfg
    student_id = user.profile_id
    cfg.require_check(db, student_id)
    cycle, report = engine._student_write(db, student_id, expected_draft)
    if not cycle or db.scalar(select(StudentProfile.user_id).where(StudentProfile.id == student_id)) != user.id:
        raise ConflictException("毕业流程或账号已切换，请刷新后重试")
    engine._ensure_editable(report)
    if report and (report.teacher_id, report.topic_id) != (cycle.teacher_id, cycle.topic_id):
        raise ConflictException("报告与当前课题或导师不一致，请联系教务核对")

    with store_report(db, file, user.id, "STAGE_" + cfg.stage.value) as (record, text):
        if report is None:
            report = cfg.model(student_id=student_id, cycle_id=cycle.id, topic_id=cycle.topic_id,
                               teacher_id=cycle.teacher_id, status="NOT_SUBMITTED")
        previous_id = report.file_id
        # 旧表单保留在历史版本中。新提交的原件是唯一正文来源。
        for field in cfg.fields:
            if field == "title":
                title = db.scalar(select(GraduationTopic.title).where(GraduationTopic.id == cycle.topic_id))
                report.title = title or Path(record.original_name).stem
            else:
                setattr(report, field, None)
        report.file_text = text
        report.file_id = record.id
        db.add(report)
        db.flush()
        record.business_id = report.id
        state_machine.transition(db, engine.entity, report, "save", Actor.student(student_id, user.id))
        if previous_id and not db.scalar(select(cfg.version_model.id).where(
                cfg.version_model.file_id == previous_id).limit(1)):
            release_draft(db, previous_id, record.business_type, report.id)
            if not report.current_version:
                # 首次送审前仅保留上一份草稿的临时指向，原件依旧按原有期限清理。
                report.previous_draft_file_id = previous_id
        return engine._save_result(db, student_id)
