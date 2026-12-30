"""从原件读取格式。未指定的条款只展示实测值，缺少证据的项不能判定通过。"""
import re
from collections import defaultdict
from pathlib import Path

from app.ai.document.loader import PARSERS, heading_level, parse_document, word_heading_level
from app.ai.document.pdf_layout import read_pages
from app.ai.document.standards import ALIGNMENTS, LABELS, PAGE_FIELDS, TARGETS, Standard, display_value
from app.shared.report_preview import validate_office_package

_CJK = re.compile(r"[\u3400-\u9fff]")
_FONT_NAMES = {"simsun": "宋体", "simhei": "黑体", "kaiti": "楷体", "fangsong": "仿宋",
               "microsoftyahei": "微软雅黑", "dengxian": "等线"}
_MAX_OUTLINE = 150
_MAX_SAMPLES = 8


def _matches(field, actual, expected):
    if actual is None or expected is None:
        return None
    if field in {"font", "western_font"}:
        def canonical(name):
            compact = re.sub(r"[\s_-]", "", name.lower())
            return _FONT_NAMES.get(compact, compact)

        return canonical(actual) == canonical(expected)
    if field in {"indent", "before", "after"}:
        if actual[1] != expected[1]:
            return True if actual[0] == expected[0] == 0 else None
        return actual[0] == expected[0]
    if field in PAGE_FIELDS:
        return abs(actual - expected) < 0.05  # Word 页面尺寸以 1/20 磅为最小单位。
    return actual == expected


class _Measurements:
    def __init__(self):
        self.structure = {}
        self.outline = []
        self.last_level = 0
        self.notes = []
        self.samples = defaultdict(dict)

    def measure(self, target, field, value, location):
        group = self.samples[target, field].setdefault(value, {"count": 0, "locations": []})
        group["count"] += 1
        if len(group["locations"]) < _MAX_SAMPLES:
            group["locations"].append(location)

    def heading(self, level, text, location):
        self.measure("outline", "continuous", level <= self.last_level + 1, location)
        self.last_level = level
        self.outline.append({"level": level, "title": text[:140], "location": location})

    def result(self, standard: Standard | None):
        expected = {}
        if standard and standard.active:
            for rule in standard.rules:
                for key, value in rule.values().items():
                    expected[rule.target, key] = (value, rule.clause)
        measurements = []
        for target, field in dict.fromkeys([*expected, *self.samples]):
            desired, clause = expected.get((target, field), (None, None))
            observed = []
            for actual, info in self.samples[target, field].items():
                observed.append({**info, "value": display_value(field, actual), "matches": _matches(field, actual, desired)})
            if desired is None and not any(value is not None for value in self.samples[target, field]):
                continue
            observed.sort(key=lambda item: (item["matches"] is not False, item["matches"] is True, -item["count"]))
            status = "measured"
            if desired is not None:
                if any(row["matches"] is False for row in observed):
                    status = "mismatch"
                elif not observed or any(row["matches"] is None for row in observed):
                    status = "unknown"
                else:
                    status = "match"
            measurements.append({"target": TARGETS[target], "field": LABELS[field], "status": status, "clause": clause,
                                 "expected": display_value(field, desired) if desired is not None else None,
                                 "observed": observed[:20], "more_values": max(0, len(observed) - 20)})
        if len(self.outline) > _MAX_OUTLINE:
            self.notes.append(f"大纲仅展示前 {_MAX_OUTLINE} 条，核对包含后续可读取内容。")
        return {
            "standard": standard.model_dump(exclude={"rules", "active"}) if standard and standard.active else None,
            "structure": {**self.structure, "标题": len(self.outline)}, "outline": self.outline[:_MAX_OUTLINE],
            "measurements": measurements, "notes": self.notes,
        }


def _styles(style):
    seen = set()
    while style and style.style_id not in seen:
        seen.add(style.style_id)
        yield style
        style = style.base_style


def _word_spacing(para, styles, default_spacing):
    from docx.enum.text import WD_LINE_SPACING
    from docx.shared import Length

    for obj in (para, *styles):
        fmt = obj.paragraph_format
        spacing = fmt.line_spacing
        if spacing is not None:
            if isinstance(spacing, Length):
                unit = "at_least" if fmt.line_spacing_rule == WD_LINE_SPACING.AT_LEAST else "pt"
                return round(spacing.pt, 2), unit
            return round(float(spacing), 2), "multiple"
    return default_spacing


def _word_paragraph(properties, field):
    """按直接格式、段落样式链和文档默认值读取。保留 Word 的字符、行和磅单位。"""
    from docx.oxml.ns import qn

    for props in properties:
        if props is None:
            continue
        if field == "alignment":
            jc = props.find(qn("w:jc"))
            if jc is not None:
                value = jc.get(qn("w:val"))
                return value if value in ALIGNMENTS else None
            continue
        if field == "indent":
            element = props.find(qn("w:ind"))
            if element is not None:
                for key, unit, scale in (("hangingChars", "char", -100), ("hanging", "pt", -20),
                                         ("firstLineChars", "char", 100), ("firstLine", "pt", 20)):
                    raw = element.get(qn("w:" + key))
                    if raw is not None:
                        return (int(raw) / scale, unit) if raw.isdigit() else None
            if props.find(qn("w:numPr")) is not None:
                return None  # 列表的缩进还可能由编号级别提供。
            continue
        spacing = props.find(qn("w:spacing"))
        if spacing is None:
            continue
        if spacing.get(qn("w:" + field + "Autospacing"), "").lower() in {"true", "1", "on"}:
            return None
        for key, unit, scale in ((field + "Lines", "line", 100), (field, "pt", 20)):
            raw = spacing.get(qn("w:" + key))
            if raw is not None:
                return (int(raw) / scale, unit) if raw.isdigit() else None
    return None


def _word_font(elements, script="eastAsia"):
    from docx.oxml.ns import qn

    for el in elements:
        if el is None:
            continue
        fonts = el.find(qn("w:rFonts"))
        if fonts is not None:
            if fonts.get(qn("w:" + script + "Theme")):
                return None
            name = fonts.get(qn("w:" + script))
            if name:
                return name
    return None


def _word_size(elements):
    from docx.oxml.ns import qn

    for el in elements:
        if el is not None and (size := el.find(qn("w:sz"))) is not None:
            value = size.get(qn("w:val"), "")
            return int(value) / 2 if value.isdigit() else None
    return None


def _word(path, audit):
    from docx import Document
    from docx.oxml.ns import qn
    from docx.text.run import Run

    validate_office_package(path)
    doc = Document(path)
    defaults = doc.styles.element.xpath("w:docDefaults/w:rPrDefault/w:rPr")
    default_spacing = None
    default_paragraph = doc.styles.element.xpath("w:docDefaults/w:pPrDefault/w:pPr/w:spacing")
    if default_paragraph:
        spacing = default_paragraph[0]
        line = spacing.get(qn("w:line"), "")
        rule = spacing.get(qn("w:lineRule"), "auto")
        if line.isdigit():
            default_spacing = (round(int(line) / (240 if rule == "auto" else 20), 2),
                               {"auto": "multiple", "exact": "pt", "atLeast": "at_least"}.get(rule, "multiple"))
    paragraph_defaults = doc.styles.element.xpath("w:docDefaults/w:pPrDefault/w:pPr")
    dimensions = {"width": "page_width", "height": "page_height", "gutter": "gutter",
                  "header": "header_distance", "footer": "footer_distance"}
    for i, section in enumerate(doc.sections, 1):
        for field in PAGE_FIELDS:
            length = getattr(section, dimensions.get(field, field + "_margin"))
            audit.measure("page", field, round(length.mm, 2) if length is not None else None, f"第{i}节")

    count = 0
    for n, para in enumerate(doc.paragraphs, 1):
        text = para.text.strip()
        if not text:
            continue
        count += 1
        styles = list(_styles(para.style))
        if any(re.match(r"^(?:toc|目录|caption|题注|title$|subtitle$|副标题)", s.name or "", re.I) for s in styles):
            continue
        location = f"第{n}段"
        level = word_heading_level(para)
        if level:
            audit.heading(level, text, location)
            if level > 3:
                continue
        target = f"h{level}" if level else "body"
        audit.measure(target, "spacing", _word_spacing(para, styles, default_spacing), location)
        properties = [para._p.pPr, *(s.element.find(qn("w:pPr")) for s in styles), *paragraph_defaults]
        for field in ("indent", "alignment", "before", "after"):
            audit.measure(target, field, _word_paragraph(properties, field), location)
        inherited = [s.element.find(qn("w:rPr")) for s in styles] + defaults
        fonts, western_fonts, sizes = set(), set(), set()
        for item in para.iter_inner_content():
            for run in [item] if isinstance(item, Run) else item.runs:
                if not run.text.strip():
                    continue
                char_styles = [s.element.find(qn("w:rPr")) for s in _styles(run.style)]
                elements = [run._r.rPr, *char_styles, *inherited]
                sizes.add(_word_size(elements))
                if _CJK.search(run.text):
                    fonts.add(_word_font(elements))
                if re.search(r"[A-Za-z]", run.text):
                    western_fonts.add(_word_font(elements, "ascii"))
        for field, values in (("font", fonts), ("western_font", western_fonts), ("size", sizes)):
            for value in sorted(values, key=str):
                audit.measure(target, field, value, location)
    audit.structure.update({"非空段落": count, "表格": len(doc.tables), "分节": len(doc.sections)})
    audit.notes.append("按原件段落号定位，空段和标题也占段号。正文统计普通段落，表内文字、标题样式、目录和题注单独排除。")
    audit.notes.append("中西文字体按明确设置和继承样式读取。主题字体、未指定值需在 Word 中人工确认。")
    audit.notes.append("段落按 Word 格式值核对。字符、行与磅无法可靠换算时标为人工核对。")


def _pdf(path, audit):
    columns = tables = lines = pages = empty = 0
    for i, blocks, count in read_pages(str(path)):
        pages += 1
        columns += count == 2
        if not blocks:
            empty += 1
        for n, block in enumerate(blocks, 1):
            if block.rows:
                tables += 1
                continue
            lines += 1
            location = f"第{i}页 · 文字块{n}"
            level = heading_level(block.text)
            if level:
                audit.heading(level, block.text, location)
                if level > 3:
                    continue
            target = f"h{level}" if level else "body"
            for size in sorted({size for _, size, _ in block.fonts}):
                audit.measure(target, "size", size, location)
            for font in sorted({font for font, _, chinese in block.fonts if chinese}):
                # 从 PDF 的内嵌子集名无法判断任意学校字体，未知别名须人工核实。
                known = _FONT_NAMES.get(font.lower(), font if _CJK.search(font) else None)
                audit.measure(target, "font", known, location)
    audit.structure.update({"页数": pages, "双栏页": columns, "文字块": lines, "表格": tables})
    if empty:
        audit.notes.append(f"有 {empty} 页未找到可读文字，扫描件需人工核对。")
    audit.notes.append("按页面坐标和可读文字识别标题、双栏与有边框的表格。PDF 无法可靠还原 Word 的页边距和行距。")


def analyze_layout(path: Path, standard: Standard | None = None) -> dict:
    audit = _Measurements()
    ext = path.suffix.lower()
    if ext == ".docx":
        _word(path, audit)
    elif ext == ".pdf":
        _pdf(path, audit)
    elif ext in PARSERS:
        sections = parse_document(str(path))
        audit.structure.update({"内容片段": len(sections), "表格": sum("table" in s.metadata for s in sections)})
        for n, section in enumerate(sections, 1):
            if section.title not in ("前言", "正文") and not section.metadata.get("table"):
                location = f"第{section.page}页" if section.page else f"第{n}个片段"
                # 没有明确级别的幻灯片标题不能用于层级合规判断。
                audit.outline.append({"title": section.title[:140], "level": heading_level(section.title), "location": location})
        audit.notes.append("此格式只展示可读取的结构。请使用 DOCX 原件核对字体、段落和页面设置。")
    else:
        audit.notes.append("当前格式无法可靠读取版式。请使用 DOCX 原件核对，或用 PDF 查看页面结构。")
    return audit.result(standard)
