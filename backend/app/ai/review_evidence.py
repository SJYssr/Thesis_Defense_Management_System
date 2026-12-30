"""报告辅审只让模型标记材料中的关注点，数据、格式要求与可见原文由服务端核对。"""
import re

from app.ai.inference import outside_reference

# 关注点是核对建议，不对学术质量打分，也不推断材料缺少某节。
FOCUS = {
    "goal": ("目标|研究问题|拟解决|目的|需求", "核对目标是否对应具体问题，并写清如何验证。"),
    "method": ("方法|调研|设计|模型|算法|实现|对照|采样", "对照研究目标，核对方法的选择理由和实施步骤。"),
    "test": ("验证|对比|实验|评估|测试|结果|准确率|命中率|样本", "核对测试条件、样本来源、对照基线和结果单位。"),
    "plan": ("阶段|计划|安排|进度|任务|时间|交付", "对照任务书，核对各阶段时间和可检查的交付物。"),
    "source": ("研究现状|综述|已有研究|文献|引用|资料", "核对文中引用能否对应到材料中列出的出处。"),
    "limits": ("局限|不足|问题|风险|改进|展望", "说明限制影响哪些结论，以及如何复查。"),
}
REVIEW_CONTRACT = (
    '只从本次给出的材料中选择最多三个值得核对的原句，按重要程度排列。仅返回 JSON 对象，'
    '用 reviews 数组，每项包含 field（输入的原始栏目名）、quote（原文中连续的 6 到 180 个字符）'
    '和 focus（goal 目标、method 方法、test 实验、plan 计划、source 引用、limits 局限）。'
    '没有可用原句时返回空数组。不要给分、评定合规、假设缺失栏目或引入学校格式要求。'
)


def supported_advice(text: str) -> bool:
    """自由表述只能提议检查动作。具体数据、规则、决定与既成事实必须另从业务记录取值。"""
    compact = "".join(text.split())
    return bool(compact and not outside_reference(compact) and not re.search(
        r"百分之|千分之|一半|[\d%‰【】\[\]<>]|[一二三四五六七八九十百千万两零〇]+(?:[年月日时分周个条份项篇次倍页磅天]|级标题)|"
        r"通过审核|审核通过|已整改|已完成|已批准|已同意|已发布|已毕业|已确认|已达标|已提交|已结束|已逾期|"
        r"已退回|不合格|不通过|驳回|批准|毕业资格|正式成绩|学校(?:规定|要求)|按校规|"
        r"必须|不得|务必|行距|字号|字体|几号字|边距|页眉|页脚|段前|段后|缩进|排版规范",
        compact,
    ))


def check_action(text: str) -> bool:
    """行动建议不承担事实陈述。数字与判断另从学校记录直接展示。"""
    compact = "".join(text.split()).rstrip("。！")
    if not supported_advice(compact) or re.search(
            r"已(?:经|达|超|交|过|审批|完成|拒绝|合格|失效|通过)|未(?:过|达|完成|上交|提交)|"
            r"延误|不合格|偏慢|严重滞后|达到要求|判定|系统显示|证实|表明|据报道|发现|截至|"
            r"不得|需要在|截止至|本周内|今天|明天|马上|立即|[。！？；;!?{}]", compact):
        return False
    return bool(re.match(
        r"^(?:请|建议|可先|可以|先|再|优先|重点|逐项|逐一|尽快|及时|从|对照|结合|按|根据|围绕|核对|查看|检查|"
        r"核实|确认|复核|验证|整理|准备|补充|补齐|明确|列出|比较|分析|联系|询问|沟通|记录|说明|标明|梳理|修改|"
        r"关注|评估|比对|对比|审阅|回顾|讨论|区分|完善|尝试|考虑|参照|标注|细化|提供|审查|查阅|制定|安排|核查)",
        compact) or re.fullmatch(r"[\u3400-\u9fff]{2,20}(?:尚需|需要|有待|待)(?:核对|核实|确认|验证|检查)", compact))


def related_to(text: str, quotes: list[str]) -> bool:
    """建议至少要涉及已核实原话中的具体教学主题，避免把任意周报当作任意分析的依据。"""
    if not quotes:
        return False
    body = "\n".join(quotes)
    topics = (
        "样本|取样|采样|统计|分组", "测试|基线|对照|实验|验证|测量", "进度|阶段|工期|安排|计划",
        "文献|综述|引用|参考资料", "系统设计|架构|接口|模块", "方法|技术路线|算法|模型",
        "数据来源|数据集|数据采集|采集", "目标|研究问题|需求", "创新|贡献|局限",
    )
    if any(re.search(pattern, text) and re.search(pattern, body) for pattern in topics):
        return True
    return any(t in body for t in re.findall(r"(?=([a-zA-Z]{3,}|[\u3400-\u9fff]{3}))", text))


def segments(text: str, limit: int = 180):
    """保留否定条件与同句数值，不允许引用连续子串改变原意。"""
    for sentence in re.split(r"(?<=[。！？；;])|[\r\n]+", text or ""):
        sentence = sentence.strip()
        if (4 <= len(sentence) <= limit and not outside_reference(sentence)
                and not re.match(r"^(?:参考文献|来源[：:]|\[\d+\]|【来源)", sentence)):
            yield sentence


def review_points(payload, fields: dict[str, str]) -> list[dict]:
    """拒绝错栏、伪造的原句及无关主题。保留原句而非模型对原句的自由改写。"""
    items = payload.get("reviews") if isinstance(payload, dict) else None
    if not isinstance(items, list):
        return []
    points, seen = [], set()
    for item in items[:12]:
        if not isinstance(item, dict):
            continue
        field, quote, focus = (item.get(k) for k in ("field", "quote", "focus"))
        if not all(isinstance(v, str) for v in (field, quote, focus)) or focus not in FOCUS:
            continue
        quote = quote.strip()
        if (not 6 <= len(quote) <= 180 or quote not in fields.get(field, "") or outside_reference(quote)
                or not re.search(FOCUS[focus][0], quote) or quote in seen):
            continue
        quote = next((s for s in segments(fields[field]) if quote in s), "")
        if not quote or quote in seen:
            continue
        seen.add(quote)
        points.append({"field": field, "quote": quote, "focus": focus, "tip": FOCUS[focus][1]})
        if len(points) == 3:
            break
    return points


def layout_issues(report: dict) -> tuple[list[str], list[dict]]:
    """只报告有实测位置、要求值和已启用条款的差异。未能识别的项目不作结论。"""
    standard = report.get("standard")
    if not standard:
        return [], []
    issues, notes = [], []
    for metric in report["measurements"]:
        if metric["status"] != "mismatch" or not metric["clause"]:
            continue
        for group in metric["observed"]:
            if group["matches"] is not False or not group["locations"]:
                continue
            where = "、".join(group["locations"][:3])
            name = metric["target"] + metric["field"]
            issues.append(f"{where}的{name}实测为{group['value']}，条款要求{metric['expected']}。")
            notes.append({
                "label": name, "source": f"{standard['source']} · {standard['version']} · {metric['clause']}",
                "detail": f"{report['file_name']} · {where} · 实测{group['value']}，要求{metric['expected']}",
            })
            if len(issues) >= 8:
                return issues, notes
    return issues, notes
