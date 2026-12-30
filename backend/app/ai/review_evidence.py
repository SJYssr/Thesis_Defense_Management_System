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
        r"[\d%‰【】\[\]<>]|[一二三四五六七八九十百千万两零〇]+(?:[年月日时分周个条份项篇次倍页磅天]|级标题)|"
        r"通过审核|审核通过|已整改|已完成|已批准|已同意|已发布|已毕业|已确认|已达标|已提交|已结束|已逾期|"
        r"已退回|不合格|不通过|驳回|批准|毕业资格|正式成绩|学校(?:规定|要求)|按校规|"
        r"必须|不得|务必|行距|字号|字体|几号字|边距|页眉|页脚|段前|段后|缩进|排版规范",
        compact,
    ))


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
        seen.add(quote)
        points.append({"field": field, "quote": quote, "tip": FOCUS[focus][1]})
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
