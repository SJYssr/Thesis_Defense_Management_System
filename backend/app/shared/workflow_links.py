"""通知、待办和简报只能跳转到当前角色已有的业务页面。"""
from __future__ import annotations

_STAGES = {
    "TOPIC_SELECTION": "selections", "OPENING_REPORT": "opening", "MIDTERM_REPORT": "midterm",
    "FINAL_DEFENSE": "final", "GRADUATION_MATERIAL": "materials",
}
_PAGES = {
    "STUDENT": {
        **_STAGES, "TOPIC_FULL": "topics", "TOPIC_PROPOSAL": "topics", "TOPIC_SELECTION": "selection", "TOPIC_CHANGE": "selection",
        "GRADUATION_MATERIAL": "material", "MATERIAL_APPROVED": "progress", "TASK_BOOK": "task-book", "GUIDANCE_RECORD": "guidance",
        "EXCELLENCE_REVOKED": "my-archive", "STAGE_TASK": "my-tasks", "DEFENSE_SESSION": "my-defense", "DEFENSE_ASSIGNMENT": "my-defense", "DEFENSE_RESULT": "my-defense",
        "DEFENSE_DEFERRAL": "my-defense", "ARCHIVE_PACKAGE": "my-archive",
    },
    "TEACHER": {
        **_STAGES, "TOPIC_PROPOSAL": "topics", "TASK_BOOK": "task-books", "TASK_BOOK_CYCLE": "task-books", "GUIDANCE_RECORD": "guidance",
        "TOPIC_CHANGE": "selections", "DEFENSE_SESSION": "review-workbench",
        "DEFENSE_ASSIGNMENT": "review-workbench", "DEFENSE_DEFERRAL": "review-workbench",
    },
    "ADMIN": {
        **_STAGES, "TOPIC": "topics", "TOPIC_CHANGE": "selections", "ARCHIVE_PACKAGE": "archive",
        "DEFENSE_ELIGIBILITY": "defense-schedule", "DEFENSE_ASSIGNMENT": "score-review", "DEFENSE_SESSION": "defense-schedule",
        "DEFENSE_DEFERRAL": "defense-schedule", "EXCELLENCE": "excellence",
    },
}


def workflow_path(role: str, business_type: str | None, record_id: int | None = None) -> str | None:
    """仅拼接正整数 ID。详情仍按登录人权限重新读取，不以通知或链接作为授权。"""
    if role in ("TEACHER", "STUDENT") and (business_type == "EXCELLENCE"
                                           or (role == "TEACHER" and business_type == "EXCELLENCE_CANDIDATE")):
        key = "candidate" if business_type == "EXCELLENCE_CANDIDATE" else "review"
        suffix = f"?{key}={record_id}" if type(record_id) is int and 0 < record_id < 2**53 else ""
        return "/excellence-showcase" + suffix
    page = _PAGES.get(role, {}).get(business_type)
    if not page:
        return None
    path = f"/{role.lower()}/{page}"
    if role == "ADMIN" and business_type == "DEFENSE_ELIGIBILITY" and type(record_id) is int and 0 < record_id < 2**53:
        return f"{path}?candidate={record_id}"
    detail = (business_type in _STAGES or business_type == "DEFENSE_ASSIGNMENT"
              or (role == "TEACHER" and business_type in ("GUIDANCE_RECORD", "TASK_BOOK_CYCLE", "TOPIC_PROPOSAL"))
              or (role == "ADMIN" and business_type in ("ARCHIVE_PACKAGE", "DEFENSE_SESSION", "TOPIC", "EXCELLENCE")))
    if type(record_id) is int and 0 < record_id < 2**53 and (
        (role != "STUDENT" and detail) or (role == "STUDENT" and business_type == "TOPIC_PROPOSAL")
    ):
        return f"{path}?review={record_id}"
    return path
