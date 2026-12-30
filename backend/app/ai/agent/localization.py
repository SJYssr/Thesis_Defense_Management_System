"""Super-Agent 工具名称、业务枚举与回复文案全中文展示层.

设计目标:
1. 工具本身(tools.py)继续返回结构化英文字段与标准枚举, 保证内部契约与全部单测稳定;
2. 送入最终作答模型(_answer_user)与前端思考过程(step)的观察结果统一经本模块转为自然中文,
   避免大模型在最终回复中复读 get_cohort_overview / COMPLETED / HIGH / WARNING / NORMAL 等内部标识符;
3. 兜底净化 sanitize_answer_text() 仅清理已注册内部工具名与明确的中英混排内部状态/风险码,
   绝不误伤学生论文里的技术专有名词(如 Redis、PostgreSQL、RAG、LangChain、Vue、FastAPI 等)。
"""
from __future__ import annotations

import json
import re
from typing import Any

# ---------- 1. 工具中文展示名 ----------

TOOL_LABELS_CN: dict[str, str] = {
    "search_knowledge": "个人材料知识检索",
    "search_regulations": "学校答辩规范检索",
    "get_my_progress": "个人毕设进度查询",
    "get_my_topic": "个人选题信息查询",
    "get_my_stage_status": "个人阶段材料状态查询",
    "get_rubric": "学院评分细则查询",
    "get_my_tasks": "个人阶段任务查询",
    "get_my_defense": "个人正式答辩查询",
    "get_my_archive": "个人成果归档查询",
    "get_my_practice_summary": "模拟答辩演练摘要查询",
    "get_announcements": "系统公告查询",
    "get_guided_students_overview": "指导学生学情总览",
    "get_teacher_pending_reviews": "教师待审核事项统计",
    "get_student_brief": "指定学生学情查询",
    "get_teacher_defense_sessions": "评委答辩场次查询",
    "get_cohort_overview": "全校毕设进度总览",
    "get_overdue_risk_students": "滞后与高风险学生名单",
    "get_defense_archive_overview": "答辩排期与归档统计",
    "get_vector_index_health": "知识库向量索引健康检查",
    "get_guidance_records": "过程指导与周报记录查询",
    "get_task_book_status": "任务书下发与签收状态查询",
    "get_plagiarism_overview": "毕业材料查重率达标查询",
    "get_proposal_and_blind_overview": "自拟题目与盲审场次概况查询",
    "get_excellence_and_changes_overview": "换题缓答辩与优秀论文评选统计",
}


def tool_label_cn(name: str | None) -> str:
    key = str(name or "").strip()
    return TOOL_LABELS_CN.get(key, key or "信息查询")


# ---------- 2. 业务枚举中文映射 ----------

STAGE_CN: dict[str, str] = {
    "SELECTION": "选题阶段",
    "OPENING": "开题阶段",
    "MIDTERM": "中期阶段",
    "FINAL": "终期阶段",
    "MATERIAL": "毕业材料阶段",
    "DEFENSE": "正式答辩阶段",
    "ARCHIVE": "成果归档阶段",
    "COMPLETED": "已完成",
}

RISK_CN: dict[str, str] = {
    "HIGH": "严重滞后",
    "WARNING": "进度滞后",
    "NORMAL": "正常",
}

STATUS_CN: dict[str, str] = {
    "NOT_SUBMITTED": "未提交",
    "DRAFT": "草稿",
    "PENDING": "待审核",
    "SUBMITTED": "待审核",
    "APPROVED": "已通过",
    "REJECTED": "未通过",
    "RESUBMIT_REQUIRED": "需修改重交",
    "CANCELLED": "已撤销",
    "READY": "已就绪",
    "PUBLISHED": "已发布",
    "IN_PROGRESS": "进行中",
    "COMPLETED": "已完成",
    "CLOSED": "已关闭",
    "ARCHIVED": "已归档",
    "REVOKED": "已撤回",
    "PASS": "通过",
    "FAIL": "不通过",
    "CONDITIONAL": "有条件通过",
    "SCHEDULED": "已排期",
    "ABSENT": "缺席",
    "POSTPONED": "缓答辩",
    "RETAKE": "需重新答辩",
    "ATTENDED": "已出席",
    "WITHDRAWN": "已撤回",
    "EXEMPT": "免答辩",
    "ALLOW": "允许补交",
    "DENY": "禁止补交",
    "CHAIR": "答辩主席",
    "MEMBER": "答辩委员",
    "SECRETARY": "答辩秘书",
    "URGENT": "紧急",
    "IMPORTANT": "重要",
    "EASY": "简单",
    "MEDIUM": "中等",
    "HARD": "困难",
    "WAITING": "待索引",
    "PROCESSING": "索引中",
    "SUCCESS": "已完成",
    "PARTIAL": "部分完成",
    "FINISHED": "已结束",
    "FAILED": "失败",
    "INDEXED": "已索引",
    "INDEXING": "索引中",
    "PENDING_FEEDBACK": "待导师批阅",
    "CONFIRMED": "导师已确认",
    "NOT_CREATED": "待上传",
    "ISSUED": "已下发待签收",
    "ACKNOWLEDGED": "学生已签收",
    "ONLINE": "线上指导",
    "OFFLINE": "线下当面",
    "WRITTEN": "书面/周报",
    "PENDING_TEACHER": "待导师初审",
    "PENDING_ADMIN": "待教务终审",
    "NOMINATED": "待教务评选",
    "COLLEGE": "院级优秀",
    "UNIVERSITY": "校级优秀",
    "TITLE_ADJUST": "题目微调",
    "TOPIC_SWITCH": "更换课题",
}

# 所有可能作为 dict 键或值出现的枚举汇总(分场景优先查专用表)
_ALL_ENUM_KEYS: dict[str, str] = {**STATUS_CN, **RISK_CN, **STAGE_CN}

FIELD_CN: dict[str, str] = {
    "academic_year": "学年",
    "total_students": "学生总数",
    "selected_students": "已选题人数",
    "selection_rate_pct": "选题率(%)",
    "completed_students": "已完成人数",
    "stage_counts": "各阶段人数分布",
    "active_risk_counts": "在途风险分布",
    "risk_counts": "风险等级分布",
    "student_count": "学生人数",
    "student_name": "学生姓名",
    "student_no": "学号",
    "teacher_name": "指导教师",
    "topic_title": "题目名称",
    "title": "标题",
    "stage": "当前阶段",
    "current_stage": "当前阶段",
    "stage_cn": "当前阶段",
    "progress_percent": "进度(%)",
    "percent": "进度(%)",
    "completed": "是否完成",
    "blockers": "未达成项",
    "risk_level": "风险等级",
    "risk_reason": "滞后原因",
    "at_risk": "需重点关注学生",
    "items": "明细列表",
    "matches": "匹配结果",
    "pending_selections": "待审选题",
    "pending_opening": "待审开题",
    "pending_midterm": "待审中期",
    "pending_final": "待审终期",
    "pending_materials": "待审毕业材料",
    "pending_defense_scores": "待提交答辩评分",
    "total_pending": "待处理总数",
    "sessions": "场次列表",
    "report": "练习报告",
    "session_title": "场次名称",
    "session_status": "场次状态",
    "my_role": "评委角色",
    "starts_at": "开始时间",
    "ends_at": "结束时间",
    "location": "地点",
    "seat_status": "席位状态",
    "acknowledged": "已确认通知",
    "published_result": "已发布答辩结论",
    "score": "成绩",
    "decision": "答辩结论",
    "active_sessions": "有效答辩场次",
    "sessions_without_examiner": "缺少评委场次",
    "pending_review_seats": "待评阅席位",
    "published_final_pass": "终期答辩已发布通过人数",
    "archive_counts": "归档包状态分布",
    "database": "关系数据库",
    "vector_search": "向量检索引擎",
    "mode": "运行模式",
    "index_name": "索引名",
    "ready": "是否就绪",
    "num_docs": "已索引片段数",
    "document_status_counts": "文档索引状态分布",
    "sql_chunk_total": "数据库分块总数",
    "pending_projection_jobs": "待补建向量任务数",
    "selection_status": "选题状态",
    "topic_type": "题目类型",
    "difficulty": "难度",
    "source": "题目来源",
    "publish_time": "发布时间",
    "reason": "选题理由",
    "status": "状态",
    "due_at": "截止时间",
    "late_policy": "逾期策略",
    "overdue": "是否逾期",
    "tasks": "任务列表",
    "total": "总数",
    "material_approved": "毕业材料已通过",
    "defense_passed": "正式答辩已通过",
    "eligible": "满足归档条件",
    "packages": "归档包列表",
    "archived_at": "归档时间",
    "total_recent": "近期练习次数",
    "question_count": "题目数",
    "answered_count": "已答数",
    "overall_score": "综合得分",
    "weaknesses": "薄弱环节",
    "suggestions": "改进建议",
    "summary": "摘要",
    "priority": "重要程度",
    "pass_line": "通过分数线",
    "min_examiners": "最低评委人数",
    "version": "版本",
    "note": "说明",
    "error": "异常说明",
    "topic": "课题",
    "confirmed_count": "已确认次数",
    "guidance_date": "指导日期",
    "min_required": "最低要求次数",
    "pending_count": "待反馈次数",
    "pending_feedback_total": "待反馈总数",
    "records": "指导记录",
    "sample_students": "学生样本",
    "student_summary": "学生小结",
    "teacher_feedback": "导师反馈",
    "total_confirmed": "已确认总数",
    "week_no": "周次",
    "ack_rate_pct": "签收率(%)",
    "acknowledged_at": "确认时间",
    "acknowledged_count": "已签收人数",
    "has_cycle": "已建立流程",
    "issued_at": "下发时间",
    "pending_students": "待处理学生",
    "require_task_book_ack": "需签收任务书",
    "status_cn": "状态名称",
    "status_counts": "状态分布",
    "total_selected": "已选题总数",
    "enforce_plagiarism_gate": "启用查重限制",
    "exceeded_count": "超标人数",
    "exceeded_students": "超标学生",
    "max_plagiarism_rate": "查重率上限(%)",
    "passed": "是否达标",
    "passed_count": "达标人数",
    "plagiarism_rate": "查重率(%)",
    "plagiarism_source": "查重来源",
    "registered": "已登记",
    "registered_count": "已登记人数",
    "blind_sessions": "盲审场次",
    "blind_sessions_count": "盲审场次数",
    "created_at": "创建时间",
    "pending_student_proposals": "待审核自拟题目数",
    "proposal_items": "自拟题目",
    "seat_count": "席位数",
    "approved": "审核通过数",
    "approved_college": "院级优秀数",
    "approved_university": "校级优秀数",
    "defense_deferrals": "缓答辩申请",
    "excellence_nominations": "优秀论文推选",
    "nominated": "提名数",
    "pending_admin": "待教务审批数",
    "pending_teacher": "待导师审批数",
    "top_items": "推优记录",
    "topic_changes": "换题申请",
    "award_level": "评选级别",
    "final_score": "已发布终期成绩",
}

_ENUM_FIELD_TABLE: dict[str, dict[str, str]] = {
    "stage": STAGE_CN,
    "current_stage": STAGE_CN,
    "risk_level": RISK_CN,
    "rule_risk": RISK_CN,
    "status": STATUS_CN,
    "selection_status": STATUS_CN,
    "session_status": STATUS_CN,
    "seat_status": STATUS_CN,
    "decision": STATUS_CN,
    "award_level": STATUS_CN,
    "mode": STATUS_CN,
    "late_policy": STATUS_CN,
    "my_role": STATUS_CN,
    "priority": {"URGENT": "紧急", "IMPORTANT": "重要", "NORMAL": "普通", "NOTICE": "通知"},
    "difficulty": STATUS_CN,
}

_DICT_KEY_MAP_BY_PARENT: dict[str, dict[str, str]] = {
    "stage_counts": STAGE_CN,
    "active_risk_counts": RISK_CN,
    "risk_counts": RISK_CN,
    "archive_counts": STATUS_CN,
    "status_counts": STATUS_CN,
    "document_status_counts": STATUS_CN,
}


def localize_observation(value: Any, *, parent_key: str = "") -> Any:
    """将工具返回结果递归转换为自然中文键名与中文枚举值(供最终作答与展示用)."""
    if isinstance(value, bool):
        return "是" if value else "否"
    if isinstance(value, dict):
        enum_key_map = _DICT_KEY_MAP_BY_PARENT.get(parent_key)
        out: dict[str, Any] = {}
        for k, v in value.items():
            raw_k = str(k)
            if raw_k == "cycle_id":
                continue
            if raw_k == "stage" and "stage_cn" in value:
                # 已有中文阶段名时跳过英文 stage 键, 避免重复
                continue
            if enum_key_map and raw_k in enum_key_map:
                cn_k = enum_key_map[raw_k]
            else:
                cn_k = FIELD_CN.get(raw_k, _ALL_ENUM_KEYS.get(raw_k, raw_k))
                if raw_k == "mode" and "guidance_date" in value:
                    cn_k = "指导方式"
            out[cn_k] = localize_observation(v, parent_key=raw_k)
        return out
    if isinstance(value, list):
        return [localize_observation(item, parent_key=parent_key) for item in value]
    if isinstance(value, str):
        table = _ENUM_FIELD_TABLE.get(parent_key)
        if table and value in table:
            return table[value]
        if parent_key == "mode":
            return {"redis": "RediSearch 向量检索", "postgresql": "PostgreSQL 回退检索"}.get(value, value)
        return value
    return value


def render_observation_cn(tool_name: str, observation: Any) -> str:
    """渲染为给作答模型阅读的纯中文观察块(不含英文工具名和英文状态码)."""
    label = tool_label_cn(tool_name)
    localized = localize_observation(observation)
    try:
        body = json.dumps(localized, ensure_ascii=False, default=str)
    except Exception:  # noqa: BLE001
        body = str(localized)
    return f"【{label}】\n{body}"


# ---------- 3. 回复文本轻量兜底净化 ----------

_TOOL_NAME_ALT = "|".join(re.escape(name) for name in sorted(TOOL_LABELS_CN, key=len, reverse=True))
# 匹配形如 （get_cohort_overview） / (get_overdue_risk_students) / `get_cohort_overview`
_PAREN_TOOL_RE = re.compile(rf"[（(]\s*`?(?:{_TOOL_NAME_ALT})`?\s*[)）]")
_BARE_TOOL_RE = re.compile(rf"`?\b({_TOOL_NAME_ALT})\b`?")

# 匹配形如 COMPLETED（已完成） / MIDTERM(中期) / HIGH（严重滞后）
_BILINGUAL_ENUM_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"`?\bCOMPLETED\b`?\s*[（(][^）)\n]{1,12}[)）]"), "已完成"),
    (re.compile(r"`?\bMIDTERM\b`?\s*[（(][^）)\n]{1,12}[)）]"), "中期阶段"),
    (re.compile(r"`?\bOPENING\b`?\s*[（(][^）)\n]{1,12}[)）]"), "开题阶段"),
    (re.compile(r"`?\bSELECTION\b`?\s*[（(][^）)\n]{1,12}[)）]"), "选题阶段"),
    (re.compile(r"`?\bFINAL\b`?\s*[（(][^）)\n]{1,12}[)）]"), "终期阶段"),
    (re.compile(r"`?\bMATERIAL\b`?\s*[（(][^）)\n]{1,12}[)）]"), "毕业材料阶段"),
    (re.compile(r"`?\bHIGH\b`?\s*[（(][^）)\n]{1,12}[)）]"), "严重滞后"),
    (re.compile(r"`?\bWARNING\b`?\s*[（(][^）)\n]{1,12}[)）]"), "进度滞后"),
    (re.compile(r"`?\bNORMAL\b`?\s*[（(][^）)\n]{1,12}[)）]"), "正常"),
    (re.compile(r"`?\bAPPROVED\b`?\s*[（(][^）)\n]{1,12}[)）]"), "已通过"),
    (re.compile(r"`?\bSUBMITTED\b`?\s*[（(][^）)\n]{1,12}[)）]"), "待审核"),
    (re.compile(r"`?\bPENDING\b`?\s*[（(][^）)\n]{1,12}[)）]"), "待审核"),
    (re.compile(r"`?\bREJECTED\b`?\s*[（(][^）)\n]{1,12}[)）]"), "未通过"),
    (re.compile(r"`?\bNOT_SUBMITTED\b`?\s*[（(][^）)\n]{1,12}[)）]"), "未提交"),
    (re.compile(r"`?\bRESUBMIT_REQUIRED\b`?\s*[（(][^）)\n]{1,12}[)）]"), "需修改重交"),
    (re.compile(r"`?\bARCHIVED\b`?\s*[（(][^）)\n]{1,12}[)）]"), "已归档"),
]

# 中文业务语境下的裸英文枚举码(如 "HIGH 等级"、"WARNING 风险"、"MIDTERM 阶段")
_CONTEXT_ENUM_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"`?\bHIGH\b`?\s*(?=等级|风险|状态|预警|滞后)"), "严重滞后"),
    (re.compile(r"`?\bWARNING\b`?\s*(?=等级|风险|状态|预警|滞后)"), "进度滞后"),
    (re.compile(r"`?\bNORMAL\b`?\s*(?=等级|风险|状态)"), "正常"),
    (re.compile(r"`?\bNOT_SUBMITTED\b`?"), "未提交"),
    (re.compile(r"`?\bRESUBMIT_REQUIRED\b`?"), "需修改重交"),
    (re.compile(r"`?\bCOMPLETED\b`?(?=\s*[|｜\t：:，,。、]|\s*阶段)"), "已完成"),
    (re.compile(r"`?\bMIDTERM\b`?(?=\s*[|｜\t：:，,。、]|\s*阶段)"), "中期"),
    (re.compile(r"`?\bOPENING\b`?(?=\s*[|｜\t：:，,。、]|\s*阶段)"), "开题"),
    (re.compile(r"`?\bSELECTION\b`?(?=\s*[|｜\t：:，,。、]|\s*阶段)"), "选题"),
    (re.compile(r"`?\bFINAL\b`?(?=\s*[|｜\t：:，,。、]|\s*阶段)"), "终期"),
    (re.compile(r"`?\bMATERIAL\b`?(?=\s*[|｜\t：:，,。、]|\s*阶段)"), "毕业材料"),
]


def sanitize_answer_text(text: str) -> str:
    """清理回复中偶发透出的内部工具名与英文枚举码, 保留合法中文、Markdown 格式与技术专有名词."""
    if not text:
        return text
    cleaned = _PAREN_TOOL_RE.sub("", text)
    cleaned = _BARE_TOOL_RE.sub(lambda m: tool_label_cn(m.group(1)), cleaned)
    for pat, repl in _BILINGUAL_ENUM_PATTERNS:
        cleaned = pat.sub(repl, cleaned)
    for pat, repl in _CONTEXT_ENUM_PATTERNS:
        cleaned = pat.sub(repl, cleaned)
    return cleaned
