"""统一规范文档 Word(.docx) 与教务台账 Excel(.xlsx) 导出生成器(R2.1).

约束:
- 全部时间字段精确到秒(YYYY-MM-DD HH:mm:ss), 不输出微秒。
- 盲审场景下由调用方传入 blind=True, 仅输出匿名编号, 严禁泄露学生姓名/学号。
"""
from __future__ import annotations

import io
from collections.abc import Iterable
from datetime import datetime
from pathlib import Path

from docx import Document
from docx.enum.table import WD_TABLE_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml.ns import qn
from docx.shared import Pt, RGBColor, Twips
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
        ("research_significance", "一、研究意义"),
        ("research_background", "二、研究（设计）的目的"),
        ("literature_review", "三、文献综述（或设计资料的准备情况）"),
        ("technical_route", "四、研究思路"),
        ("research_method", "五、研究方法"),
        ("research_content", "六、研究内容与预期成果"),
        ("schedule_plan", "七、时间安排"),
        ("references", "八、参考文献"),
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


# 空白模板只列一级标题。历史表单另有“参考文献”等字段，导出时仍应完整保留。
OPENING_TEMPLATE_HEADINGS = (
    "一、研究意义",
    "二、研究（设计）的目的",
    "三、文献综述（或设计资料的准备情况）",
    "四、研究思路",
    "五、研究方法",
    "六、研究内容与预期结果",
    "七、时间安排",
)


def _opening_title(school_name: str | None) -> str:
    return f"{(school_name or '').strip()}毕业论文（设计）开题报告"


def build_opening_template_docx(school_name: str) -> bytes:
    """生成可在本地填写的开题提纲，无需查询选题、学生或已上传的文件。"""
    doc = Document()
    section = doc.sections[0]
    section.page_width, section.page_height = Twips(11906), Twips(16838)
    section.left_margin = section.right_margin = Twips(1242)
    section.top_margin, section.bottom_margin = Twips(1440), Twips(898)

    normal = doc.styles["Normal"]
    normal.font.name = "Times New Roman"
    normal.font.size = Pt(12)
    normal.element.get_or_add_rPr().rFonts.set(qn("w:eastAsia"), "宋体")
    normal.paragraph_format.space_after = Pt(0)
    normal.paragraph_format.line_spacing = Twips(357)

    def add_heading(text: str, *, title: bool = False) -> None:
        p = doc.add_paragraph(style="Normal" if title else "Heading 1")
        p.alignment = WD_ALIGN_PARAGRAPH.CENTER if title else WD_ALIGN_PARAGRAPH.JUSTIFY
        fmt = p.paragraph_format
        fmt.first_line_indent = Twips(0 if title else 482)
        fmt.space_before, fmt.space_after = Pt(0 if title else 3), Pt(0)
        fmt.line_spacing = Twips(624 if title else 357)
        run = p.add_run(text)
        run.font.name = "Times New Roman"
        run._element.get_or_add_rPr().rFonts.set(qn("w:eastAsia"), "黑体")
        run.font.color.rgb = RGBColor(0, 0, 0)
        run.font.size = Pt(18 if title else 14)
        run.bold = not title

    add_heading(_opening_title(school_name), title=True)
    for heading in OPENING_TEMPLATE_HEADINGS:
        add_heading(heading)
    output = io.BytesIO()
    doc.save(output)
    return output.getvalue()


def build_weekly_template_docx(school_name: str) -> bytes:
    """使用脱敏的双表指导日志，保留原有样式、填写行高和表格布局。"""
    doc = Document(Path(__file__).with_name("weekly_template.docx"))
    title = doc.paragraphs[0].runs[0]
    title.text = (school_name or "").strip() + title.text
    output = io.BytesIO()
    doc.save(output)
    return output.getvalue()


def _check_options_text(options: tuple[str, ...], selected: str | None) -> str:
    chosen = (selected or "").strip()
    return "\n".join(f"{'☑' if opt == chosen else '☐'} {opt}" for opt in options)


def _build_official_opening_docx(
    ctx: dict,
    content_map: dict[str, str | None],
    *,
    submitted_at=None,
    reviewed_at=None,
    review_comment: str | None = None,
) -> bytes:
    """按学校正式《毕业论文（设计）开题报告》模板生成高保真 Word(.docx)."""
    from app.shared.terminology import OPENING_TOPIC_CATEGORIES, OPENING_TOPIC_SOURCES

    doc = Document()
    title_text = _opening_title(ctx.get("school_name"))
    h = doc.add_heading(title_text, level=0)
    h.alignment = WD_ALIGN_PARAGRAPH.CENTER

    # 8 列主网格表，严格复刻：第0行课题名称，第1行来源/类型/指导教师/职称，第2行姓名/学号/专业/班级，第3行正文大框
    table = doc.add_table(rows=4, cols=8)
    table.alignment = WD_TABLE_ALIGNMENT.CENTER
    table.style = "Table Grid"

    # 第0行: 课题名称
    _set_cell(table.cell(0, 0), "课题名称", bold=True, align=WD_ALIGN_PARAGRAPH.CENTER)
    title_cell = table.cell(0, 1).merge(table.cell(0, 7))
    _set_cell(title_cell, str(content_map.get("title") or ctx.get("topic_title") or "—"))

    # 第1行: 课题来源 | 4选项 | 课题类型 | 4选项 | 指导教师 | 姓名 | 职称/学位 | 值
    _set_cell(table.cell(1, 0), "课题来源", bold=True, align=WD_ALIGN_PARAGRAPH.CENTER)
    _set_cell(table.cell(1, 1), _check_options_text(OPENING_TOPIC_SOURCES, content_map.get("topic_source")))
    _set_cell(table.cell(1, 2), "课题类型", bold=True, align=WD_ALIGN_PARAGRAPH.CENTER)
    _set_cell(table.cell(1, 3), _check_options_text(OPENING_TOPIC_CATEGORIES, content_map.get("topic_category")))
    _set_cell(table.cell(1, 4), "指导\n教师", bold=True, align=WD_ALIGN_PARAGRAPH.CENTER)
    _set_cell(table.cell(1, 5), str(ctx.get("teacher_name") or "—"), align=WD_ALIGN_PARAGRAPH.CENTER)
    _set_cell(table.cell(1, 6), "职称/学位", bold=True, align=WD_ALIGN_PARAGRAPH.CENTER)
    _set_cell(table.cell(1, 7), str(ctx.get("teacher_title") or "—"), align=WD_ALIGN_PARAGRAPH.CENTER)

    # 第2行: 学生姓名 | 值 | 学号 | 值 | 专业 | 值 | 班级 | 值
    _set_cell(table.cell(2, 0), "学生姓名", bold=True, align=WD_ALIGN_PARAGRAPH.CENTER)
    _set_cell(table.cell(2, 1), str(ctx.get("student_name") or "—"), align=WD_ALIGN_PARAGRAPH.CENTER)
    _set_cell(table.cell(2, 2), "学号", bold=True, align=WD_ALIGN_PARAGRAPH.CENTER)
    _set_cell(table.cell(2, 3), str(ctx.get("student_no") or "—"), align=WD_ALIGN_PARAGRAPH.CENTER)
    _set_cell(table.cell(2, 4), "专业", bold=True, align=WD_ALIGN_PARAGRAPH.CENTER)
    _set_cell(table.cell(2, 5), str(ctx.get("major_name") or "—"), align=WD_ALIGN_PARAGRAPH.CENTER)
    _set_cell(table.cell(2, 6), "班级", bold=True, align=WD_ALIGN_PARAGRAPH.CENTER)
    _set_cell(table.cell(2, 7), str(ctx.get("class_name") or "—"), align=WD_ALIGN_PARAGRAPH.CENTER)

    # 第3行: 正文大框(合并8列)
    body_cell = table.cell(3, 0).merge(table.cell(3, 7))
    body_cell.text = ""
    intro = body_cell.paragraphs[0]
    intro_run = intro.add_run("开题报告内容：研究意义；研究（设计）的目的；文献综述（或设计资料的准备情况）；研究思路；研究方法；研究内容与预期成果；时间安排；参考文献。")
    intro_run.font.size = Pt(10)

    for key, heading in STAGE_FIELD_LABELS["OPENING"]:
        hp = body_cell.add_paragraph()
        hp.paragraph_format.space_before = Pt(8)
        hp.paragraph_format.space_after = Pt(3)
        hrun = hp.add_run(heading)
        hrun.bold = True
        hrun.font.size = Pt(11)

        text = str(content_map.get(key) or "").strip()
        if key == "research_content" and (content_map.get("expected_results") or "").strip():
            exp_text = str(content_map.get("expected_results") or "").strip()
            text = f"{text}\n\n【预期成果】\n{exp_text}" if text else f"【预期成果】\n{exp_text}"
        if not text:
            text = "（未填写）"
        for line in text.splitlines():
            lp = body_cell.add_paragraph(line)
            lp.paragraph_format.space_after = Pt(2)
            for run in lp.runs:
                run.font.size = Pt(10.5)

    if (review_comment or "").strip():
        rp = body_cell.add_paragraph()
        rp.paragraph_format.space_before = Pt(10)
        rrun = rp.add_run(f"指导教师审核意见：{(review_comment or '').strip()}")
        rrun.font.size = Pt(10.5)

    sig_p = body_cell.add_paragraph()
    sig_p.paragraph_format.space_before = Pt(16)
    sig_p.alignment = WD_ALIGN_PARAGRAPH.RIGHT
    sig_run = sig_p.add_run("指导教师签名：____________________")
    sig_run.font.size = Pt(10.5)

    date_dt = reviewed_at or submitted_at or datetime.now()
    date_str = date_dt.strftime("%Y 年 %m 月 %d 日") if isinstance(date_dt, datetime) else "______ 年 ____ 月 ____ 日"
    dp = body_cell.add_paragraph()
    dp.alignment = WD_ALIGN_PARAGRAPH.RIGHT
    drun = dp.add_run(date_str)
    drun.font.size = Pt(10.5)

    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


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
    if stage.upper() == "OPENING":
        return _build_official_opening_docx(
            ctx,
            content_map,
            submitted_at=submitted_at,
            reviewed_at=reviewed_at,
            review_comment=review_comment,
        )
    doc = Document()
    school = (ctx.get("school_name") or "").strip()
    _add_doc_header(
        doc,
        f"{school + ' ' if school else ''}本科毕业设计（论文）{stage_label}",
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
    school = (ctx.get("school_name") or "").strip()
    _add_doc_header(
        doc,
        f"{school}本科毕业设计（论文）过程指导记录表" if school else "本科毕业设计（论文）过程指导记录表",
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
            original = (rec.get("file") or {}).get("original_name")
            summary = rec.get("student_summary") or ""
            if original:
                summary = f"周报原件：{original}" + (f"\n{summary}" if summary else "")
            _set_cell(table.cell(r_idx, 3), summary or "—")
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
    school = (session_info.get("school_name") or "").strip()
    stage_cn = session_info.get("stage_cn") or session_info.get("stage") or "正式"
    stage_label = stage_cn if str(stage_cn).endswith("答辩") else f"{stage_cn}答辩"
    _add_doc_header(
        doc,
        f"{school}本科毕业设计（论文）{stage_label}评审表" if school else f"本科毕业设计（论文）{stage_label}评审表",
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
