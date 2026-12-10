"""统一规范文档 Word(.docx) 与教务台账 Excel(.xlsx) 导出生成器(R2.1).

约束:
- 全部时间字段精确到秒(YYYY-MM-DD HH:mm:ss), 不输出微秒。
- 盲审场景下由调用方传入 blind=True, 仅输出匿名编号, 严禁泄露学生姓名/学号。
"""
from __future__ import annotations

import io
from datetime import datetime
from typing import Iterable

from docx import Document
from docx.enum.table import WD_TABLE_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.shared import Pt
from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter


def _fmt_dt(val) -> str:
    if val is None:
        return "—"
    if isinstance(val, datetime):
        return val.strftime("%Y-%m-%d %H:%M:%S")
    text = str(val).strip()
    if not text:
        return "—"
    return text.replace("T", " ").split(".")[0][:19]


def _set_cell(cell, text: str, *, bold: bool = False, align=None) -> None:
    cell.text = ""
    p = cell.paragraphs[0]
    if align is not None:
        p.alignment = align
    run = p.add_run(str(text or "—"))
    run.bold = bold
    run.font.size = Pt(10.5)


def _add_doc_header(doc: Document, title: str, subtitle: str) -> None:
    h = doc.add_heading(title, level=0)
    h.alignment = WD_ALIGN_PARAGRAPH.CENTER
    sub = doc.add_paragraph(subtitle)
    sub.alignment = WD_ALIGN_PARAGRAPH.CENTER
    for run in sub.runs:
        run.font.size = Pt(10)


def _add_kv_table(doc: Document, pairs: list[tuple[str, str]]) -> None:
    """两列键值对铺成 4 列规范表头(label | val | label | val)."""
    rows = (len(pairs) + 1) // 2
    table = doc.add_table(rows=rows, cols=4)
    table.alignment = WD_TABLE_ALIGNMENT.CENTER
    table.style = "Table Grid"
    for idx in range(rows):
        left = pairs[idx * 2]
        _set_cell(table.cell(idx, 0), left[0], bold=True)
        _set_cell(table.cell(idx, 1), left[1] or "—")
        if idx * 2 + 1 < len(pairs):
            right = pairs[idx * 2 + 1]
            _set_cell(table.cell(idx, 2), right[0], bold=True)
            _set_cell(table.cell(idx, 3), right[1] or "—")
        else:
            _set_cell(table.cell(idx, 2), "")
            _set_cell(table.cell(idx, 3), "")


STAGE_FIELD_LABELS: dict[str, list[tuple[str, str]]] = {
    "OPENING": [
        ("title", "一、开题报告题目"),
        ("research_background", "二、研究背景"),
        ("research_significance", "三、研究意义"),
        ("research_content", "四、主要研究内容"),
        ("research_method", "五、研究方法"),
        ("technical_route", "六、技术路线"),
        ("schedule_plan", "七、进度安排"),
        ("references", "八、主要参考文献"),
    ],
    "MIDTERM": [
        ("progress_description", "一、总体进度说明"),
        ("completed_content", "二、已完成工作内容"),
        ("remaining_content", "三、剩余工作内容"),
        ("existing_problems", "四、存在问题与困难"),
        ("next_plan", "五、下一步工作计划"),
    ],
    "FINAL": [
        ("summary", "一、毕业设计（论文）工作总结"),
        ("innovation", "二、主要创新点与特色"),
        ("technical_solution", "三、核心技术方案与实现"),
        ("test_result", "四、测试验证与运行结果"),
    ],
}


def build_stage_report_docx(
    stage: str,
    stage_label: str,
    ctx: dict,
    content_map: dict[str, str | None],
    status_cn: str,
    *,
    submitted_at=None,
    reviewed_at=None,
    review_comment: str | None = None,
) -> bytes:
    """生成开题报告表 / 中期检查表 / 终期答辩总结表 Word(.docx)."""
    doc = Document()
    _add_doc_header(
        doc,
        f"本科毕业设计（论文）{stage_label}",
        f"学年：{ctx.get('academic_year') or '—'}    当前状态：{status_cn}",
    )
    _add_kv_table(doc, [
        ("学生姓名", str(ctx.get("student_name") or "—")),
        ("学号", str(ctx.get("student_no") or "—")),
        ("学院", str(ctx.get("college_name") or "—")),
        ("专业", str(ctx.get("major_name") or "—")),
        ("指导教师", str(ctx.get("teacher_name") or "—")),
        ("提交时间", _fmt_dt(submitted_at)),
        ("课题名称", str(ctx.get("topic_title") or "—")),
        ("审核时间", _fmt_dt(reviewed_at)),
    ])
    doc.add_paragraph("")
    fields = STAGE_FIELD_LABELS.get(stage.upper(), [(k, k) for k in content_map])
    for key, heading in fields:
        doc.add_heading(heading, level=2)
        text = str(content_map.get(key) or "").strip() or "（未填写）"
        p = doc.add_paragraph(text)
        p.paragraph_format.space_after = Pt(6)

    doc.add_heading("指导教师审核意见与签字", level=2)
    doc.add_paragraph(f"审核意见：{(review_comment or '').strip() or '（暂无评语）'}")
    doc.add_paragraph("指导教师签字：____________________    日期：______ 年 ____ 月 ____ 日")
    footer = doc.add_paragraph(f"系统导出时间：{_fmt_dt(datetime.now())}")
    footer.alignment = WD_ALIGN_PARAGRAPH.RIGHT
    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


def build_guidance_log_docx(ctx: dict, records: list[dict]) -> bytes:
    """生成《毕业设计（论文）过程指导记录汇总表》Word(.docx)."""
    doc = Document()
    _add_doc_header(
        doc,
        "本科毕业设计（论文）过程指导记录表",
        f"学年：{ctx.get('academic_year') or '—'}    共 {len(records)} 条记录",
    )
    _add_kv_table(doc, [
        ("学生姓名", str(ctx.get("student_name") or "—")),
        ("学号", str(ctx.get("student_no") or "—")),
        ("学院", str(ctx.get("college_name") or "—")),
        ("专业", str(ctx.get("major_name") or "—")),
        ("课题名称", str(ctx.get("topic_title") or "—")),
        ("指导教师", str(ctx.get("teacher_name") or "—")),
    ])
    doc.add_paragraph("")

    table = doc.add_table(rows=1 + max(1, len(records)), cols=6)
    table.alignment = WD_TABLE_ALIGNMENT.CENTER
    table.style = "Table Grid"
    headers = ["周次", "指导日期", "方式", "学生进展与问题摘要", "导师指导意见", "确认状态"]
    for c_idx, title in enumerate(headers):
        _set_cell(table.cell(0, c_idx), title, bold=True, align=WD_ALIGN_PARAGRAPH.CENTER)

    if not records:
        _set_cell(table.cell(1, 0), "—")
        _set_cell(table.cell(1, 3), "暂无过程指导记录")
    else:
        for r_idx, rec in enumerate(records, start=1):
            _set_cell(table.cell(r_idx, 0), f"第{rec.get('week_no', '')}周", align=WD_ALIGN_PARAGRAPH.CENTER)
            _set_cell(table.cell(r_idx, 1), str(rec.get("guidance_date") or "—"), align=WD_ALIGN_PARAGRAPH.CENTER)
            _set_cell(table.cell(r_idx, 2), str(rec.get("mode_cn") or rec.get("mode") or "—"), align=WD_ALIGN_PARAGRAPH.CENTER)
            _set_cell(table.cell(r_idx, 3), str(rec.get("student_summary") or "—"))
            _set_cell(table.cell(r_idx, 4), str(rec.get("teacher_feedback") or "（待批阅）"))
            status_text = str(rec.get("status_cn") or rec.get("status") or "—")
            if rec.get("confirmed_at"):
                status_text += f"\n{_fmt_dt(rec.get('confirmed_at'))}"
            _set_cell(table.cell(r_idx, 5), status_text, align=WD_ALIGN_PARAGRAPH.CENTER)

    doc.add_paragraph("")
    doc.add_paragraph("指导教师签字：____________________    学生签字：____________________")
    footer = doc.add_paragraph(f"系统导出时间：{_fmt_dt(datetime.now())}")
    footer.alignment = WD_ALIGN_PARAGRAPH.RIGHT
    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


def build_defense_score_sheet_docx(
    session_info: dict,
    seat_info: dict,
    scores: list[dict],
    result_info: dict,
    *,
    qa_minutes: str | None = None,
    blind: bool = False,
) -> bytes:
    """生成《正式答辩评分记录与评审签字表》Word(.docx)."""
    doc = Document()
    stage_cn = session_info.get("stage_cn") or session_info.get("stage") or "正式"
    _add_doc_header(
        doc,
        f"本科毕业设计（论文）{stage_cn}答辩评审表",
        f"学年：{session_info.get('academic_year') or '—'}    场次：{session_info.get('title') or '—'}"
        + ("    【匿名盲审】" if blind else ""),
    )

    if blind:
        meta_pairs = [
            ("盲审编号", str(seat_info.get("anonymous_code") or "—")),
            ("课题名称", str(seat_info.get("topic_title") or "—")),
            ("答辩时间", _fmt_dt(session_info.get("starts_at"))),
            ("答辩地点", str(session_info.get("location") or "—")),
        ]
    else:
        meta_pairs = [
            ("学生姓名", str(seat_info.get("student_name") or "—")),
            ("学号", str(seat_info.get("student_no") or "—")),
            ("课题名称", str(seat_info.get("topic_title") or "—")),
            ("指导教师", str(seat_info.get("teacher_name") or "—")),
            ("答辩时间", _fmt_dt(session_info.get("starts_at"))),
            ("答辩地点", str(session_info.get("location") or "—")),
        ]
    _add_kv_table(doc, meta_pairs)

    doc.add_paragraph("")
    doc.add_heading("一、评委分项评分与评语", level=2)
    table = doc.add_table(rows=1 + max(1, len(scores)), cols=4)
    table.alignment = WD_TABLE_ALIGNMENT.CENTER
    table.style = "Table Grid"
    for idx, h_text in enumerate(["评委", "分项得分明细", "评语", "提交时间"]):
        _set_cell(table.cell(0, idx), h_text, bold=True, align=WD_ALIGN_PARAGRAPH.CENTER)
    if not scores:
        _set_cell(table.cell(1, 1), "暂无有效提交评分")
    else:
        for r_idx, sc in enumerate(scores, start=1):
            detail = "；".join(f"{k}: {v}" for k, v in (sc.get("scores") or {}).items()) or "—"
            _set_cell(table.cell(r_idx, 0), str(sc.get("examiner_name") or f"评委#{r_idx}"))
            _set_cell(table.cell(r_idx, 1), detail)
            _set_cell(table.cell(r_idx, 2), str(sc.get("comment") or "—"))
            _set_cell(table.cell(r_idx, 3), _fmt_dt(sc.get("submitted_at")), align=WD_ALIGN_PARAGRAPH.CENTER)

    doc.add_heading("二、答辩现场提问与回答纪要", level=2)
    doc.add_paragraph((qa_minutes or "").strip() or "（暂无答辩现场问答纪要）")

    doc.add_heading("三、综合评审结论", level=2)
    decision_cn = {"PASS": "通过", "FAIL": "不通过", "POSTPONED": "延期/二辩"}.get(
        str(result_info.get("decision") or ""), str(result_info.get("decision") or "待定")
    )
    _add_kv_table(doc, [
        ("加权总分", str(result_info.get("score") if result_info.get("score") is not None else "—")),
        ("答辩结论", decision_cn),
        ("结论状态", str(result_info.get("status_cn") or result_info.get("status") or "—")),
        ("发布时间", _fmt_dt(result_info.get("published_at"))),
    ])

    doc.add_paragraph("")
    doc.add_paragraph("答辩组主席签字：__________________    全体评委签字：___________________________")
    doc.add_paragraph("记录日期：______ 年 ____ 月 ____ 日")
    footer = doc.add_paragraph(f"系统导出时间：{_fmt_dt(datetime.now())}")
    footer.alignment = WD_ALIGN_PARAGRAPH.RIGHT
    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


def _build_styled_xlsx(sheet_title: str, headers: list[str], rows: Iterable[list]) -> bytes:
    wb = Workbook()
    ws = wb.active
    ws.title = sheet_title[:31]
    ws.append(headers)

    header_fill = PatternFill(start_color="1B5E4A", end_color="1B5E4A", fill_type="solid")
    header_font = Font(bold=True, color="FFFFFF", size=11)
    for col_idx in range(1, len(headers) + 1):
        cell = ws.cell(row=1, column=col_idx)
        cell.fill = header_fill
        cell.font = header_font
        cell.alignment = Alignment(horizontal="center", vertical="center")
    ws.row_dimensions[1].height = 24
    ws.freeze_panes = "A2"

    widths = [max(len(str(h)) * 2 + 4, 12) for h in headers]
    for row in rows:
        clean = [("" if v is None else v) for v in row]
        ws.append(clean)
        for idx, val in enumerate(clean):
            est = min(46, max(len(str(val)) + 4, widths[idx]))
            if est > widths[idx]:
                widths[idx] = est
    for col_idx, w in enumerate(widths, start=1):
        ws.column_dimensions[get_column_letter(col_idx)].width = w

    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def build_progress_xlsx(rows: list[dict], academic_year: str) -> bytes:
    """导出全校学生毕设全周期进度台账 Excel(.xlsx)."""
    headers = [
        "学年", "学号", "姓名", "学院", "专业", "课题名称", "指导教师",
        "当前阶段", "进度(%)", "风险等级", "任务书状态", "已确认指导次数", "查重率(%)", "最近更新",
    ]
    data_rows = [
        [
            r.get("academic_year") or academic_year,
            r.get("student_no") or "",
            r.get("student_name") or "",
            r.get("college_name") or "",
            r.get("major_name") or "",
            r.get("topic_title") or "未选题",
            r.get("teacher_name") or "",
            r.get("current_stage_cn") or r.get("current_stage") or "",
            r.get("progress_percent") if r.get("progress_percent") is not None else 0,
            r.get("risk_level_cn") or r.get("risk_level") or "",
            r.get("task_book_status_cn") or "未下发",
            r.get("guidance_confirmed") or 0,
            f"{float(r['plagiarism_rate']):.1f}" if r.get("plagiarism_rate") is not None else "未登记",
            _fmt_dt(r.get("updated_at")),
        ]
        for r in rows
    ]
    return _build_styled_xlsx(f"毕设进度台账_{academic_year}", headers, data_rows)


def build_defense_results_xlsx(rows: list[dict], academic_year: str) -> bytes:
    """导出正式答辩成绩总表 Excel(.xlsx)."""
    headers = [
        "学年", "阶段", "答辩场次", "学号", "姓名", "课题名称", "指导教师",
        "结论状态", "加权总分", "成绩等级", "答辩结论", "发布时间",
    ]
    data_rows = [
        [
            r.get("academic_year") or academic_year,
            r.get("stage_cn") or r.get("stage") or "",
            r.get("session_title") or "",
            r.get("student_no") or "",
            r.get("student_name") or "",
            r.get("topic_title") or "",
            r.get("teacher_name") or "",
            r.get("status_cn") or r.get("status") or "",
            r.get("score") if r.get("score") is not None else "",
            r.get("grade_label") or "",
            r.get("decision_cn") or "",
            _fmt_dt(r.get("published_at")),
        ]
        for r in rows
    ]
    return _build_styled_xlsx(f"答辩成绩总表_{academic_year}", headers, data_rows)
