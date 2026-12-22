"""下发、签收和 AI 起草共用相同的任务书版本。"""
import hashlib
import json

from app.models.business import GraduationCycle, TaskBook


def task_book_version(cycle: GraduationCycle, tb: TaskBook | None, ctx: dict) -> str:
    # 签收依据包含下发批次。撤回后即使原文重发，也必须由学生重新查看。
    data = [cycle.id, cycle.topic_id, cycle.student_id, cycle.teacher_id, cycle.academic_year,
            ctx["topic_title"], ctx["topic_description"], ctx["topic_requirements"]]
    if tb:
        data.extend([tb.id, tb.status, tb.file_id, tb.main_tasks, tb.basic_requirements, tb.schedule_arrangement,
                     tb.schedule_items_json, tb.reference_materials, tb.issued_at, tb.acknowledged_at])
    return hashlib.sha256(json.dumps(data, default=str, ensure_ascii=False).encode()).hexdigest()
