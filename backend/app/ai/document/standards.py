"""学校排版规范。无内置校规，只读取管理员启用并标明出处的条款。"""
import json
import re
from typing import Annotated, Literal
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.ai.inference import outside_reference
from app.core.exceptions import BusinessException, ConflictException
from app.models.system import OperationLog, SystemConfig

Scope = Literal["opening", "midterm", "final", "thesis", "practice"]
SCOPES = {"opening": "开题报告", "midterm": "中期报告", "final": "终期材料", "thesis": "毕业论文", "practice": "练习报告"}
TARGETS = {"body": "正文", "h1": "一级标题", "h2": "二级标题", "h3": "三级标题", "page": "页面", "outline": "标题层级"}
PAGE_FIELDS = {
    "top": "上边距", "bottom": "下边距", "left": "左边距", "right": "右边距", "gutter": "装订线",
    "header": "页眉距边界", "footer": "页脚距边界", "width": "纸张宽度", "height": "纸张高度",
}
LABELS = {
    "font": "中文字体", "western_font": "西文字体", "size": "字号", "spacing": "行距", "before": "段前间距",
    "after": "段后间距", "indent": "首行缩进", "alignment": "对齐方式", **PAGE_FIELDS, "continuous": "标题连续性",
}
PAIR_FIELDS = ("spacing", "before", "after", "indent")
ALIGNMENTS = {"left": "左对齐", "center": "居中", "right": "右对齐", "both": "两端对齐", "distribute": "分散对齐"}
Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=96)]
Number = Annotated[float, Field(strict=True, gt=0, le=300, allow_inf_nan=False, multiple_of=0.01)]
Distance = Annotated[float, Field(strict=True, ge=0, le=300, allow_inf_nan=False, multiple_of=0.01)]
PageLength = Annotated[float, Field(strict=True, gt=0, le=2000, allow_inf_nan=False, multiple_of=0.01)]


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    @model_validator(mode="after")
    def internal_text(self):
        for value in self.model_dump().values():
            if isinstance(value, str) and (outside_reference(value) or re.search(r"://|[<>\[\]\x00-\x1f]", value)):
                raise ValueError("请填写校内规范名称和条款位置，不可使用外部链接或标记")
        return self


class LayoutRule(_Model):
    target: Literal["body", "h1", "h2", "h3", "page", "outline"]
    clause: Text
    font: str | None = Field(None, min_length=1, max_length=48)
    western_font: str | None = Field(None, min_length=1, max_length=48)
    size: Number | None = None
    spacing: Number | None = None
    spacing_unit: Literal["multiple", "pt", "at_least"] | None = None
    before: Distance | None = None
    before_unit: Literal["pt", "line"] | None = None
    after: Distance | None = None
    after_unit: Literal["pt", "line"] | None = None
    indent: Distance | None = None
    indent_unit: Literal["pt", "char"] | None = None
    alignment: Literal["left", "center", "right", "both", "distribute"] | None = None
    top: Distance | None = None
    bottom: Distance | None = None
    left: Distance | None = None
    right: Distance | None = None
    gutter: Distance | None = None
    header: Distance | None = None
    footer: Distance | None = None
    width: PageLength | None = None
    height: PageLength | None = None
    continuous: Literal[True] | None = None

    @model_validator(mode="after")
    def relevant_fields(self):
        allowed = {"page": set(PAGE_FIELDS), "outline": {"continuous"}}.get(
            self.target, {"font", "western_font", "size", "alignment", *PAIR_FIELDS,
                          *(field + "_unit" for field in PAIR_FIELDS)})
        values = self.model_dump(exclude_none=True, exclude={"target", "clause"})
        if not values or not set(values) <= allowed:
            raise ValueError("请为相应的规范项目填写适用的核对值")
        for field in PAIR_FIELDS:
            if (getattr(self, field) is None) != (getattr(self, field + "_unit") is None):
                raise ValueError(f"{LABELS[field]}需要同时填写数值和单位")
        return self

    def values(self):
        result = self.model_dump(exclude_none=True, exclude={"target", "clause"})
        for field in PAIR_FIELDS:
            if field in result:
                result[field] = (result[field], result.pop(field + "_unit"))
        return result


class Standard(_Model):
    source: Text
    version: str = Field(min_length=1, max_length=48)
    active: bool = Field(strict=True)
    revision: str | None = Field(None, pattern=r"^[0-9a-f]{32}$")
    rules: list[LayoutRule] = Field(min_length=1, max_length=len(TARGETS))

    @model_validator(mode="after")
    def no_duplicates(self):
        if len({r.target for r in self.rules}) != len(self.rules):
            raise ValueError("同一规范项目不可重复录入")
        return self


def display_value(field: str, value) -> str:
    if value is None:
        return "无法确认"
    if field == "continuous":
        return "层级连续" if value else "出现跳级"
    if field == "spacing":
        number, unit = value
        return f"{number:g} " + {"pt": "磅（固定）", "multiple": "倍", "at_least": "磅（最小）"}[unit]
    if field in {"before", "after", "indent"}:
        number, unit = value
        prefix = "悬挂 " if field == "indent" and number < 0 else ""
        return prefix + f"{abs(number):g} " + {"pt": "磅", "line": "行", "char": "字符"}[unit]
    if field == "alignment":
        return ALIGNMENTS[value]
    if field in {"font", "western_font"}:
        return value
    return f"{value:g} " + ("磅" if field == "size" else "毫米")


def _rows(db: Session, scope: Scope, *, lock=False):
    prefix = "layout." + scope + "."
    stmt = select(SystemConfig).where(SystemConfig.key.startswith(prefix)).order_by(SystemConfig.key)
    if lock:
        stmt = stmt.with_for_update().execution_options(populate_existing=True)
    return {r.key[len(prefix):]: r for r in db.scalars(stmt)}


def read_standard(db: Session, scope: Scope, *, include_inactive=False) -> Standard | None:
    rows = _rows(db, scope)
    if "source" not in rows:
        return None
    meta = json.loads(rows["source"].value)
    if not include_inactive and not meta["active"]:
        return None
    return Standard(**meta, rules=[LayoutRule.model_validate_json(rows[k].value) for k in TARGETS if k in rows])


def save_standard(db: Session, scope: Scope, body: Standard, updater_id: int) -> Standard:
    # 与普通系统配置隔离，按段保存，保证每个值适配 system_config.value(500)。
    rows = _rows(db, scope, lock=True)
    old_revision = json.loads(rows["source"].value)["revision"] if "source" in rows else None
    if old_revision != body.revision:
        raise ConflictException("规范已被其他管理员修改，请重新读取后再保存")
    saved = body.model_copy(update={"revision": uuid4().hex})
    parts = {"source": saved.model_dump_json(exclude={"rules"})}
    parts.update({r.target: r.model_dump_json(exclude_none=True) for r in saved.rules})
    for key, value in parts.items():
        if len(value) > 500:
            raise BusinessException("规范文字过长，请缩短文件或条款名称", 40001)
        row = rows.pop(key, None) or SystemConfig(key=f"layout.{scope}.{key}")
        row.value, row.updater_id = value, updater_id
        db.add(row)
    for old in rows.values():
        db.delete(old)
    db.add(OperationLog(user_id=updater_id, module="SYSTEM_CONFIG", action="SAVE_LAYOUT_STANDARD", result="SUCCESS",
                        detail=json.dumps({"scope": scope, "revision": saved.revision, "active": saved.active,
                                           "version": saved.version}, ensure_ascii=False)))
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise ConflictException("规范已更新，请重新读取后再保存") from None
    return saved
