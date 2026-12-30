"""出网策略: 本机回环地址必须绕过系统代理.

macOS 的系统级代理(Clash/Surge 等)会被 urllib 与 httpx 默认读取(httpx 的 trust_env),
于是探测 http://127.0.0.1:11434 被代理转发并返回 502 —— 真实的本地 ollama 被误判为
"不可达", auto 策略随即失败。云端地址仍走系统代理(访问外网正需要它), 只有回环地址禁用。

实测现场(本机): urllib.request.getproxies() = {'http': 'http://127.0.0.1:12000'},
ollama 探测得到 "HTTP Error 502: Bad Gateway" 而不是 Connection refused。
"""
import urllib.request
from contextlib import contextmanager
from urllib.parse import urlparse

LOOPBACK_HOSTS = frozenset({"127.0.0.1", "::1", "localhost", "0.0.0.0"})


def is_loopback_url(url: str) -> bool:
    """base_url 是否指向本机(只有本机才必须绕代理)."""
    try:
        host = (urlparse(url or "").hostname or "").strip().lower()
    except ValueError:  # 非法 URL 交给调用方按原样处理
        return False
    if not host:
        return False
    return host in LOOPBACK_HOSTS or host.startswith("127.")


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """供应商探测只读取已绑定地址，跳转视作不可用。"""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


_direct_opener: urllib.request.OpenerDirector | None = None


def direct_opener() -> urllib.request.OpenerDirector:
    """不带任何代理的 urllib opener(回环地址专用, 进程内复用)."""
    global _direct_opener
    if _direct_opener is None:
        _direct_opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect())
    return _direct_opener


def open_url(url: str | urllib.request.Request, timeout: float):
    """只向管理员配置的模型服务请求模型列表，回环直连，其余可使用系统代理。"""
    from app.ai.inference import validate_endpoint

    target = url.full_url if isinstance(url, urllib.request.Request) else url
    validate_endpoint(target)
    opener = direct_opener() if is_loopback_url(target) else urllib.request.build_opener(_NoRedirect())
    return opener.open(url, timeout=timeout)


def openai_http_client(base_url: str):
    """只调用管理员指定的推理地址，不随 30x 响应改去其他地址。回环请求不走代理。"""
    import httpx

    from app.ai.inference import validate_endpoint

    validate_endpoint(base_url)
    return httpx.Client(trust_env=not is_loopback_url(base_url), follow_redirects=False)


@contextmanager
def provider_errors(capability: str):
    """只公开可操作的故障原因，避免 SDK 响应正文进入学生提示或探测详情。"""
    from openai import APIError

    from app.core.exceptions import BusinessException

    try:
        yield
    except APIError as exc:
        status = getattr(exc, "status_code", None)
        if status in (401, 403):
            detail = "认证失败，请联系管理员检查供应商绑定"
        elif status == 429:
            detail = "调用受限，请稍后重试或联系管理员检查供应商配额"
        else:
            detail = "暂时不可用，请稍后重试，持续失败时请联系管理员"
        raise BusinessException(f"{capability}服务{detail}", 50303) from None
