"""统一 API 响应: {code, message, data} 及分页结构.

D11: 错误响应不再一律 200, 由业务 code 映射到真实 HTTP 状态码, 传输层可区分.
响应体结构保持 {code, message, data} 不变, 调用方仍可只读 body.
"""
import re
from datetime import datetime
from typing import Any, Generic, TypeVar
from urllib.parse import quote

from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel

T = TypeVar("T")

_ISO_FRACTIONAL_RE = re.compile(
    r"^(\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2})\.\d+([Zz]|[+-]\d{2}:?\d{2})?$"
)


def strip_datetime_microseconds(value: Any) -> Any:
    """递归裁剪响应载荷中的微秒/小数秒，保证全局时间展示最小精度为秒。"""
    if isinstance(value, datetime):
        return value.replace(microsecond=0).isoformat(timespec="seconds")
    if isinstance(value, str):
        m = _ISO_FRACTIONAL_RE.match(value)
        if m:
            return f"{m.group(1)}{m.group(2) or ''}"
        return value
    if isinstance(value, dict):
        return {k: strip_datetime_microseconds(v) for k, v in value.items()}
    if isinstance(value, list):
        return [strip_datetime_microseconds(item) for item in value]
    if isinstance(value, tuple):
        return tuple(strip_datetime_microseconds(item) for item in value)
    return value

# 显式映射: 语义明确、且不能由 code//100 推导的业务码
EXPLICIT_HTTP_STATUS: dict[int, int] = {
    40100: 401,  # 认证失败/令牌失效
    40300: 403,  # 权限不足
    40400: 404,  # 资源不存在
    40900: 409,  # 数据冲突
    42200: 422,  # 参数校验失败(显式业务码)
    42901: 429,  # 登录限流
    50000: 500,  # 服务器内部错误
    50001: 500,  # AI 服务失败
}


def http_status_for_code(code: int) -> int:
    """业务码 -> HTTP 状态码. 40100->401 / 40300->403 / 40400->404 / 400xx->400 / 42200->422 / 500xx->500."""
    if code in EXPLICIT_HTTP_STATUS:
        return EXPLICIT_HTTP_STATUS[code]
    if code >= 40000:
        derived = code // 100  # 40001 -> 400, 40010 -> 400, 42201 -> 422, 500xx -> 500
        if 400 <= derived <= 599:
            return derived
        return 400
    if 400 <= code <= 599:
        # 兼容历史调用方直接传 HTTP 状态码(如 ResponseUtil.error(msg, 400))
        return code
    return 400


class PageData(BaseModel, Generic[T]):  # noqa: UP046 - pydantic 泛型基类保持 Generic[T] 写法
    items: list[T]
    page: int
    page_size: int
    total: int


class ResponseUtil:
    @staticmethod
    def success(data: Any = None, message: str = "success") -> JSONResponse:
        return JSONResponse({"code": 0, "message": message, "data": strip_datetime_microseconds(data)})

    @staticmethod
    def error(message: str, code: int = 400) -> JSONResponse:
        """错误响应: body 结构不变, HTTP 状态码按 code 映射."""
        return JSONResponse(
            {"code": code, "message": message, "data": None},
            status_code=http_status_for_code(code),
        )

    @staticmethod
    def page(items: list[Any], total: int, page: int, page_size: int) -> JSONResponse:
        return ResponseUtil.success({"items": items, "page": page, "page_size": page_size, "total": total})


def docx_attachment(content: bytes, filename: str) -> Response:
    """按当前配置生成的 Word 文件不应被浏览器或共享缓存复用。"""
    return Response(
        content=content,
        media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        headers={
            "Content-Disposition": f"attachment; filename*=UTF-8''{quote(filename, safe='')}",
            "Cache-Control": "private, no-store",
        },
    )


def page_dict(items: list[Any], total: int, page: int, page_size: int) -> dict:
    """非 JSONResponse 场景(如嵌套在 service 返回值中)的分页结构."""
    return {"items": items, "page": page, "page_size": page_size, "total": total}
