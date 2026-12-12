"""毕业设计专业术语及英文大小写规范引擎 + 官方开题/任务书模板标准常量(A0).

用途:
1. 作为《毕业设计专业术语及英文大小写规范》的单一真源, 驱动实时零延迟规则校验与一键修正;
2. 为所有 AI 生成/预检/辅审提示词提供强制术语规范条款(terminology_prompt_clause);
3. 提供学校官方《开题报告》与《任务书》标准默认进度模板。
"""
from __future__ import annotations

import re

# ---------- 一、官方专业术语与英文大小写规范分组(用于前端规范速查弹窗) ----------

TERMINOLOGY_SPEC: dict = {
    "title": "毕业设计专业术语及英文大小写规范",
    "sections": [
        {
            "title": "一、常见框架、语言、数据库与工具等描述",
            "items": [
                {"category": "Spring 系列", "terms": ["Spring Boot", "Spring Framework", "Spring Cloud", "Spring MVC", "Spring Data", "Spring Data JPA", "Spring JDBC"]},
                {"category": "持久化框架", "terms": ["MyBatis", "Hibernate"]},
                {"category": "前端框架", "terms": ["Vue", "Vue.js", "jQuery", "Layui", "React", "React.js", "AngularJS"]},
                {"category": "服务器软件", "terms": ["Servlet", "Apache", "Nginx"]},
                {"category": "数据库", "terms": ["MySQL", "SQL Server", "MongoDB", "Redis", "PostgreSQL"]},
                {"category": "工具软件", "terms": ["Navicat Premium 15", "Sublime Text 4", "Notepad++"]},
                {"category": "开发工具", "terms": ["IntelliJ IDEA", "HBuilderX", "Eclipse", "Visual Studio Code"]},
                {"category": "开发与运行环境", "terms": ["JDK", "JRE", "Node.js"]},
                {"category": "操作系统", "terms": ["Linux", "CentOS", "Windows 10/11"]},
                {"category": "协作与版本控制", "terms": ["Git", "GitLab", "GitHub", "Gitee", "GitCode"]},
            ],
        },
        {
            "title": "二、技术与语言",
            "items": [
                {"category": "开发语言", "terms": ["Java", "Python", "PHP", "C#", "C/C++", "Kotlin", "Swift", "Scala"]},
                {"category": "Web 技术", "terms": ["JSP", "ASP", "Servlet"]},
                {"category": "概念区分说明", "terms": [
                    "不能将 JSP 称为开发语言，应表述为「JSP 技术」",
                    "HTML（超文本标记语言）、HTML5（HTML 第五个版本，技术名词）与 H5（基于 HTML5/CSS3/JavaScript 开发的移动应用或网页应用，产品名词）不可混用",
                ]},
            ],
        },
        {
            "title": "三、缩写与英文大小写",
            "items": [
                {"category": "英文缩写全部大写", "terms": ["HTML", "HTML5", "CSS", "CSS3", "MVC", "JSP", "MVVM", "JDK", "JRE", "B/S"]},
                {"category": "标准英文大小写", "terms": ["MySQL", "Servlet", "Ajax", "JavaBean", "Java Web", "JavaScript", "TypeScript", "RESTful", "ECharts"]},
            ],
        },
    ],
}

# 规范词条映射: (匹配正则, 规范写法, 分类说明)
# 注意: 跳过 URL / 邮箱 / 文件扩展名(.py/.vue/.html/.js/.css/.java等) 与长标识符内部片段
_CASE_CANONICAL: list[tuple[str, str]] = [
    # 多词/复合词优先匹配
    (r"spring\s*boot", "Spring Boot"),
    (r"spring\s*framework", "Spring Framework"),
    (r"spring\s*cloud", "Spring Cloud"),
    (r"spring\s*mvc", "Spring MVC"),
    (r"spring\s*data\s*jpa", "Spring Data JPA"),
    (r"spring\s*data", "Spring Data"),
    (r"spring\s*jdbc", "Spring JDBC"),
    (r"intellij\s*idea", "IntelliJ IDEA"),
    (r"visual\s*studio\s*code", "Visual Studio Code"),
    (r"java\s*web", "Java Web"),
    (r"sql\s*server", "SQL Server"),
    (r"vue\.js", "Vue.js"),
    (r"react\.js", "React.js"),
    (r"node\.j[is]{1,2}", "Node.js"),
    (r"nodejs", "Node.js"),
    (r"b/s", "B/S"),
    (r"c/s", "C/S"),
    # 常见 OCR / 笔误
    (r"mysol", "MySQL"),
    (r"htmls", "HTML5"),
    # 单词标准大小写
    (r"mysql", "MySQL"),
    (r"postgresql", "PostgreSQL"),
    (r"mongodb", "MongoDB"),
    (r"redis", "Redis"),
    (r"mybatis", "MyBatis"),
    (r"hibernate", "Hibernate"),
    (r"jquery", "jQuery"),
    (r"layui", "Layui"),
    (r"angularjs", "AngularJS"),
    (r"echarts", "ECharts"),
    (r"servlet", "Servlet"),
    (r"apache", "Apache"),
    (r"nginx", "Nginx"),
    (r"hbuilderx", "HBuilderX"),
    (r"eclipse", "Eclipse"),
    (r"notepad\+\+", "Notepad++"),
    (r"linux", "Linux"),
    (r"centos", "CentOS"),
    (r"gitlab", "GitLab"),
    (r"github", "GitHub"),
    (r"gitee", "Gitee"),
    (r"gitcode", "GitCode"),
    (r"javascript", "JavaScript"),
    (r"typescript", "TypeScript"),
    (r"javabean", "JavaBean"),
    (r"restful", "RESTful"),
    (r"python", "Python"),
    (r"kotlin", "Kotlin"),
    (r"scala", "Scala"),
    (r"swift", "Swift"),
    (r"java", "Java"),
    (r"vue", "Vue"),
    (r"react", "React"),
    (r"ajax", "Ajax"),
    (r"html5", "HTML5"),
    (r"html", "HTML"),
    (r"css3", "CSS3"),
    (r"css", "CSS"),
    (r"php", "PHP"),
    (r"jsp", "JSP"),
    (r"asp", "ASP"),
    (r"mvc", "MVC"),
    (r"mvvm", "MVVM"),
    (r"jdk", "JDK"),
    (r"jre", "JRE"),
    (r"git", "Git"),
]

# URL / 邮箱 / 真实文件名(如 app.py / index.vue)掩码，排除 Vue.js / React.js / Node.js 等框架专名
_SKIP_SPAN_RE = re.compile(
    r"https?://[^\s\u4e00-\u9fff]+"
    r"|[A-Za-z0-9_.-]+@[A-Za-z0-9_.-]+"
    r"|\b(?!vue\.js\b|react\.js\b|node\.js\b|node\.jis\b)[A-Za-z0-9_-]+\.(?:py|vue|html|css|js|ts|java|sql|json|md|docx|pdf|xlsx|png|jpg)\b",
    re.IGNORECASE,
)

# 概念误用规则: (正则, 自动修正目标或 None, 说明)
_CONCEPT_RULES: list[tuple[re.Pattern, str | None, str]] = [
    (
        re.compile(r"JSP\s*(?:开发|编程|脚本)?语言", re.IGNORECASE),
        "JSP 技术",
        "术语规范：JSP 属于服务端网页技术（JavaServer Pages），不能称为开发/编程语言，应表述为「JSP 技术」",
    ),
    (
        re.compile(r"ASP\s*(?:开发|编程|脚本)?语言", re.IGNORECASE),
        "ASP 技术",
        "术语规范：ASP 属于服务端网页技术，不宜称为开发语言，建议表述为「ASP 技术」",
    ),
    (
        re.compile(r"(?<![A-Za-z0-9])H5\s*(?:标签|语法|标准|规范|特性)", re.IGNORECASE),
        None,
        "概念区分：HTML5 指 HTML 第五个版本（技术名词），H5 指移动应用或网页应用（产品名词）；描述语法/标签/标准时请使用「HTML5」",
    ),
]


def _compile_case_patterns() -> list[tuple[re.Pattern, str]]:
    out = []
    for raw, canonical in _CASE_CANONICAL:
        pat = re.compile(rf"(?<![A-Za-z0-9_./-]){raw}(?![A-Za-z0-9_./-])", re.IGNORECASE)
        out.append((pat, canonical))
    return out


_COMPILED_CASE = _compile_case_patterns()


def _in_spans(start: int, end: int, spans: list[tuple[int, int]]) -> bool:
    return any((s <= start and end <= e) or (start < e and end > s) for s, e in spans)


def lint_terminology(fields: dict[str, str | None], field_labels: dict[str, str] | None = None) -> dict:
    """对多字段文本执行《毕业设计专业术语及英文大小写规范》校验，返回问题明细与一键修正结果."""
    labels = field_labels or {}
    issues: list[dict] = []
    fixed_fields: dict[str, str] = {}

    for key, raw_val in (fields or {}).items():
        text = str(raw_val or "")
        if not text.strip():
            fixed_fields[key] = text
            continue

        skip_spans = [(m.start(), m.end()) for m in _SKIP_SPAN_RE.finditer(text)]
        matched_spans: list[tuple[int, int]] = []
        replacements: list[tuple[int, int, str]] = []

        # 1. 概念误用检查
        for pat, target, message in _CONCEPT_RULES:
            for m in pat.finditer(text):
                if _in_spans(m.start(), m.end(), skip_spans):
                    continue
                matched_spans.append((m.start(), m.end()))
                issues.append({
                    "field": key,
                    "field_label": labels.get(key, key),
                    "kind": "concept",
                    "original": m.group(0),
                    "suggestion": target or "HTML5",
                    "auto_fixable": target is not None,
                    "message": message,
                })
                if target is not None:
                    replacements.append((m.start(), m.end(), target))

        # 2. 大小写与拼写规范检查
        for pat, canonical in _COMPILED_CASE:
            for m in pat.finditer(text):
                if _in_spans(m.start(), m.end(), skip_spans) or _in_spans(m.start(), m.end(), matched_spans):
                    continue
                orig = m.group(0)
                if orig == canonical:
                    matched_spans.append((m.start(), m.end()))
                    continue
                matched_spans.append((m.start(), m.end()))
                issues.append({
                    "field": key,
                    "field_label": labels.get(key, key),
                    "kind": "casing",
                    "original": orig,
                    "suggestion": canonical,
                    "auto_fixable": True,
                    "message": f"英文大小写/拼写规范：应将「{orig}」写作「{canonical}」",
                })
                replacements.append((m.start(), m.end(), canonical))

        # 从后往前替换，保证偏移稳定
        if replacements:
            replacements.sort(key=lambda r: r[0], reverse=True)
            patched = text
            for s, e, rep in replacements:
                patched = patched[:s] + rep + patched[e:]
            fixed_fields[key] = patched
        else:
            fixed_fields[key] = text

    auto_fixable_count = sum(1 for i in issues if i["auto_fixable"])
    return {
        "passed": len(issues) == 0,
        "issue_count": len(issues),
        "auto_fixable_count": auto_fixable_count,
        "issues": issues,
        "fixed_fields": fixed_fields,
    }


def terminology_prompt_clause() -> str:
    """注入全部 AI 生成/预检/辅审提示词的专业术语强约束条款."""
    return (
        "【专业术语与英文大小写硬规范】所有输出必须严格遵循学校规范："
        "1) 英文缩写全大写：HTML、HTML5、CSS、CSS3、MVC、JSP、MVVM、JDK、JRE、B/S；"
        "2) 大小写规范：Spring Boot、Spring Framework、Spring Cloud、Spring MVC、Spring Data JPA、"
        "MyBatis、Hibernate、Vue、Vue.js、React、React.js、jQuery、AngularJS、Layui、Servlet、Apache、Nginx、"
        "MySQL、SQL Server、MongoDB、Redis、PostgreSQL、IntelliJ IDEA、Visual Studio Code、Node.js、"
        "Linux、CentOS、Git、GitHub、GitLab、Gitee、Java、Python、PHP、Kotlin、Swift、Scala、Ajax、JavaBean、Java Web、ECharts；"
        "3) 概念准确：绝不可将 JSP 称为开发语言（应称「JSP 技术」）；区分 HTML5（技术名词）与 H5（移动/网页应用产品名词）。"
    )


# ---------- 二、官方《开题报告》与《任务书》模板标准选项与默认进度 ----------

OPENING_TOPIC_SOURCES = ("科研项目", "自选课题", "企业课题", "其他")
OPENING_TOPIC_CATEGORIES = ("学术研究", "社会调查", "工程实践", "其他")

DEFAULT_OPENING_SCHEDULE_TEXT = (
    "第 1 阶段（开题准备）：查阅文献资料，撰写开题报告，参加开题答辩并完成开题定稿；\n"
    "第 2 阶段（调研与设计）：在导师指导下进行学习、需求调研、系统架构与数据库设计；\n"
    "第 3 阶段（中期检查）：完成核心功能原型开发，参加毕业设计中期检查；\n"
    "第 4 阶段（初稿完成）：完善毕业设计系统及测试优化，完成毕业设计说明书（论文）初稿呈导师检查；\n"
    "第 5 阶段（预答辩检测）：完善系统与论文终稿，提交学院检测并参加毕业设计预答辩；\n"
    "第 6 阶段（定稿评阅）：完成系统及毕业设计说明书（论文）定稿，呈导师和评阅教师评阅；\n"
    "第 7 阶段（正式答辩）：准备答辩汇报材料，参加毕业设计正式答辩并完成成果归档。"
)

DEFAULT_TASK_BOOK_SCHEDULE_ITEMS: list[dict] = [
    {"seq": 1, "date_range": "第 1 周", "tasks": "1. 与指导教师深入沟通，了解毕业设计的总体要求和评分标准；\n2. 根据自身兴趣和专业方向，初步筛选并确定毕业设计题目。"},
    {"seq": 2, "date_range": "第 2-4 周", "tasks": "1. 广泛搜集国内外相关领域的文献资料，包括学术论文、专利与技术标准等；\n2. 撰写开题报告并参加开题答辩。"},
    {"seq": 3, "date_range": "第 5-8 周", "tasks": "1. 通过调研明确系统的功能需求和非功能需求；\n2. 对需求进行细化、分解和优先级排序，形成需求分析文档。"},
    {"seq": 4, "date_range": "第 9-11 周", "tasks": "1. 根据需求分析结果，选择合适的技术框架、算法与数据库；\n2. 设计系统架构、模块划分与接口定义，形成详细设计方案。"},
    {"seq": 5, "date_range": "第 12-13 周", "tasks": "1. 设计系统界面，确保界面友好、易用；\n2. 设计数据库结构，包括表结构、字段定义、索引及外键约束。"},
    {"seq": 6, "date_range": "第 14-15 周", "tasks": "1. 按照设计方案进行编码实现，确保代码质量、可读性和可维护性；\n2. 进行单元测试，及时发现并修复代码中的错误。"},
    {"seq": 7, "date_range": "第 16 周", "tasks": "1. 将各个模块集成在一起，形成完整的系统；\n2. 进行系统测试，包括功能测试、性能测试、安全性测试等。"},
    {"seq": 8, "date_range": "第 17-18 周", "tasks": "1. 根据系统设计、实现和测试过程，撰写毕业设计说明书（论文）；\n2. 确保论文内容完整、准确、条理清晰，并参加预答辩。"},
    {"seq": 9, "date_range": "第 19-20 周", "tasks": "1. 根据学校要求的查重平台对论文初稿进行查重并修改定稿；\n2. 参加毕业正式答辩并提交归档材料。"},
]


def schedule_items_to_text(items: list[dict]) -> str:
    lines = []
    for idx, it in enumerate(items, 1):
        seq = it.get("seq") or idx
        dr = str(it.get("date_range") or "").strip()
        tasks = str(it.get("tasks") or "").strip().replace("\n", " ")
        lines.append(f"{seq}. [{dr}] {tasks}" if dr else f"{seq}. {tasks}")
    return "\n".join(lines)
