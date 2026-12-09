"""联网入口：死代理看门 + 直连兜底。

``urlopen``、云端 SDK 的 ``requests`` / ``aiohttp``、装运行环境用的 ``uv``，在本平台
都会读系统代理：环境变量之外，Windows 上连「Internet 选项」里的设置也算。代理软件
关了、系统代理还留着，是终端机器上很常见的一种残局——此后每一次联网都被本机那个
早已没人监听的端口拒绝（WinError 10061「目标计算机积极拒绝」）：模型下载、本地
运行环境安装、云端转写/配音、文案大模型调用一并失败。开发机不配代理，永远复现
不出来（2026-12-08 以「代理指向死端口」实测：ModelScope、HF 镜像、PyPI 镜像全部
被拒，显式直连则全部正常）。

对策不是替用户关代理，而是「代理活着照常走，确认死了才绕开」，分两层：

1. 看门（``guard``）：量一下配置的代理端口有没有人应答。全部不应答即判死，在本
   进程环境写 ``NO_PROXY=*``——上述网络库与子进程都认这一个开关，一处生效全处
   生效；代理恢复后自动撤掉，照常回到走代理。
2. 传感器（``ProxyFallbackOpener``）：替下 ``urlopen`` 的全局入口。访问非本机
   地址且配置了代理时先照常走代理；「和代理的连接根本没建立起来」就当场看门并
   直连重试这一次——第一个受影响的请求当次就成功，不用等看门发现。连接建上了
   才失败的请求不重试：云端合成、文案调用这些按次计费的 POST 不能重复提交。

本机回环地址（llama-server 健康检查等）一律直连，不依赖免代理名单里有没有 ``<local>``。
"""

from __future__ import annotations

import copy
import http.client
import ipaddress
import logging
import os
import socket
import ssl
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import urllib.response
from typing import Any, cast

_LOGGER = logging.getLogger(__name__)

#: 与 ``urlopen`` 同一个缺省值：沿用全局默认超时（存根没登记这个哨兵对象）。
_DEFAULT_TIMEOUT: Any = getattr(socket, "_GLOBAL_DEFAULT_TIMEOUT", None)

#: 判死后隔多久再量一次：代理恢复后最迟这么久回到走代理。看门线程平时就按这个节拍
#: 醒来看一眼代理配置有没有变（只读配置，不去连）。
_TICK = 20.0
#: 判活后的复查间隔。平时不去连用户的代理，只给「代理中途死了、却没有请求经过
#: 传感器」（比如一开机就只用了云端转写）留一条慢路。
_RECHECK_ALIVE = 600.0
_PROBE_TIMEOUT = 1.5
_BYPASS_ENV = ("NO_PROXY", "no_proxy")
#: 只认这些 scheme 是「代理」。标准库的 ``getproxies_environment`` 把所有
#: ``*_proxy`` 变量都收进来，宿主进程注入的 ``doubao_office_forward`` 这类
#: 转发地址会被当成代理去探测——它指向的公网地址是活的，于是死代理永远判活，
#: 看门形同虚设（2026-12-08 本机实测：NO_PROXY 一直写不进去）。
_PROXY_SCHEMES = ("http", "https", "all", "socks", "socks4", "socks5")
_LOCK = threading.Lock()
_STOP = threading.Event()
_CONNECTED = threading.local()
_BYPASS_SAVED: dict[str, str | None] | None = None


class _Verdict:
    """上一次看门的结论（受 ``_LOCK`` 保护）。"""

    def __init__(self) -> None:
        self.endpoints: tuple[tuple[str, int], ...] = ()
        self.dead = False
        self.checked: float | None = None

    def reset(self) -> None:
        self.endpoints, self.dead, self.checked = (), False, None


_VERDICT = _Verdict()


def is_loopback(host: str) -> bool:
    if host.lower() == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def _parts(fullurl: Any) -> tuple[str, str]:
    """(协议, 主机)；fullurl 可以是字符串或 Request。"""
    url = fullurl.full_url if isinstance(fullurl, urllib.request.Request) else str(fullurl)
    split = urllib.parse.urlsplit(url)
    return split.scheme.lower(), (split.hostname or "").lower()


def goes_through_proxy(fullurl: Any) -> bool:
    """这个地址当前是否会被交给代理（没配代理 / 回环 / 在免代理名单里都算否）。"""
    scheme, host = _parts(fullurl)
    if not host or is_loopback(host):
        return False
    if not urllib.request.getproxies().get(scheme):
        return False
    try:
        return not urllib.request.proxy_bypass(host)
    except Exception:  # noqa: BLE001 - 免代理名单读不出来按「没免」处理，多试一次无害
        return True


def configured_proxies() -> dict[str, str]:
    """用户配置的代理（协议 → 地址），不含免代理名单。

    取舍同标准库：环境变量优先，没配才读系统设置（Windows 注册表）。免代理名单
    不算「配置了代理」——否则看门自己写下的 ``NO_PROXY=*`` 会被当成「环境里有代理
    配置」，把系统代理挡在外面，判死与恢复来回翻转。
    """
    from_env = {
        scheme: value
        for scheme, value in urllib.request.getproxies_environment().items()
        if scheme in _PROXY_SCHEMES
    }
    if from_env:
        return from_env
    reader = getattr(urllib.request, "getproxies_registry", None)
    return dict(reader()) if reader is not None else {}


def proxy_endpoints(proxies: dict[str, str]) -> tuple[tuple[str, int], ...]:
    """代理地址 → (主机, 端口)，去重排序；格式解析不了的条目跳过。"""
    found: set[tuple[str, int]] = set()
    for scheme, value in proxies.items():
        if scheme not in _PROXY_SCHEMES:
            continue
        parts = urllib.parse.urlsplit(value if "://" in value else f"http://{value}")
        try:
            port = parts.port
        except ValueError:
            continue
        if port is None:
            port = 443 if parts.scheme in ("https", "wss") else 80
        if parts.hostname:
            found.add((parts.hostname, port))
    return tuple(sorted(found))


def _answers(host: str, port: int) -> bool:
    try:
        with socket.create_connection((host, port), timeout=_PROBE_TIMEOUT):
            return True
    except OSError:
        return False


def _restore_bypass() -> None:
    global _BYPASS_SAVED
    if _BYPASS_SAVED is None:
        return
    for key, value in _BYPASS_SAVED.items():
        if value is None:
            os.environ.pop(key, None)
        else:
            os.environ[key] = value
    _BYPASS_SAVED = None


def _record(endpoints: tuple[tuple[str, int], ...], dead: bool) -> None:
    """记下结论并同步进程环境；只在「死 ↔ 活」切换的那一次写日志。"""
    global _BYPASS_SAVED
    was_dead = _VERDICT.dead
    _VERDICT.endpoints, _VERDICT.dead = endpoints, dead
    _VERDICT.checked = time.monotonic() if endpoints else None
    if not dead:
        if was_dead:
            _LOGGER.info("代理已恢复应答，回到照常走代理")
        _restore_bypass()
        return
    if _BYPASS_SAVED is None:
        _BYPASS_SAVED = {key: os.environ.get(key) for key in _BYPASS_ENV}
        for key in _BYPASS_ENV:
            os.environ[key] = "*"
    if not was_dead:
        shown = "、".join(f"{host}:{port}" for host, port in endpoints)
        _LOGGER.warning(
            "配置的代理（%s）不应答，本进程内已绕开代理直连；代理恢复后自动回到走代理", shown
        )


def _fresh(endpoints: tuple[tuple[str, int], ...]) -> bool:
    if endpoints != _VERDICT.endpoints or _VERDICT.checked is None:
        return False
    wait = _TICK if _VERDICT.dead else _RECHECK_ALIVE
    return time.monotonic() - _VERDICT.checked < wait


def guard(*, force: bool = False) -> bool:
    """代理是否已死（配置的代理全部不应答）。判死即写 ``NO_PROXY=*``，恢复即撤。

    结论带缓存：判死后 ``_TICK`` 秒内不重量；判活后要等代理配置变了或过了
    ``_RECHECK_ALIVE`` 才再量——平时不去连用户的代理。``force`` 无视「判活」的
    缓存当场量（多线程同时撞上死代理时，第一个量完，其余直接沿用，不排长队）。
    """
    endpoints = proxy_endpoints(configured_proxies())
    with _LOCK:
        if _fresh(endpoints) and (not force or _VERDICT.dead):
            return _VERDICT.dead
        _record(endpoints, bool(endpoints) and not any(_answers(h, p) for h, p in endpoints))
        return _VERDICT.dead


def _resendable(data: Any) -> bool:
    """请求体能原样再发一次（字节串）；文件流、生成器发过就没了，不重试。"""
    return data is None or isinstance(data, (bytes, bytearray, memoryview))


def _copy_request(request: urllib.request.Request) -> urllib.request.Request:
    """留一份走代理之前的 Request：第一次尝试会改写它（Host 头、目标主机改成
    代理），直连重试必须拿原始的那份。"""
    clone = copy.copy(request)
    clone.headers = dict(request.headers)
    clone.unredirected_hdrs = dict(request.unredirected_hdrs)
    return clone


class _NotingHTTPConnection(http.client.HTTPConnection):
    """连上之后记一笔：区分「没连上」与「连上了才断」，重试与否全看它。"""

    def connect(self) -> None:
        super().connect()
        _CONNECTED.value = True


class _NotingHTTPSConnection(http.client.HTTPSConnection):
    """同上；与代理的隧道（CONNECT）也在 connect 里建完，建完才算连上。"""

    def connect(self) -> None:
        super().connect()
        _CONNECTED.value = True


class _NotingHTTPHandler(urllib.request.HTTPHandler):
    # 不重写 http_open：只在这一层把连接类换成记账的那个，标准库传给 do_open 的
    # 参数原样透传。标准库这两个方法的参数签名在补丁版间变过（3.12 的 https_open
    # 只传 context、实例上也不存 check_hostname）——照抄一份等于把私有细节钉进
    # 自己的代码，2026-12-08 两批出片因此全灭。这里对签名零假设。
    def do_open(
        self, http_class: Any, req: urllib.request.Request, **http_conn_args: Any
    ) -> http.client.HTTPResponse:
        if http_class is http.client.HTTPConnection:
            http_class = _NotingHTTPConnection
        return super().do_open(http_class, req, **http_conn_args)


class _NotingHTTPSHandler(urllib.request.HTTPSHandler):
    # 同上：证书校验、主机名校验都在标准库自己建的 context 上，这里一个字不碰。
    def do_open(
        self, http_class: Any, req: urllib.request.Request, **http_conn_args: Any
    ) -> http.client.HTTPResponse:
        if http_class is http.client.HTTPSConnection:
            http_class = _NotingHTTPSConnection
        return super().do_open(http_class, req, **http_conn_args)


class ProxyFallbackOpener(urllib.request.OpenerDirector):
    """替下 ``urlopen`` 的全局入口：语义与默认一致，只多「没连上代理就直连重试」。

    每次调用现建 opener 而不是复用：默认 opener 把代理设置缓存在第一次调用里，
    现建能跟上看门写下的 ``NO_PROXY`` 与用户中途改的系统代理。
    """

    def open(
        self,
        fullurl: str | urllib.request.Request,
        data: Any = None,
        timeout: Any = _DEFAULT_TIMEOUT,
    ) -> urllib.response.addinfourl:
        through_proxy = goes_through_proxy(fullurl)
        if not through_proxy or not _resendable(data):
            # 不走代理，或者请求体发过就没了（文件流）：照常发这一次，不重试。
            return self._one(fullurl, data, timeout, proxied=through_proxy)
        retry: str | urllib.request.Request = (
            _copy_request(fullurl) if isinstance(fullurl, urllib.request.Request) else fullurl
        )
        _CONNECTED.value = False
        try:
            return self._one(fullurl, data, timeout, proxied=True)
        except urllib.error.HTTPError:
            raise
        except urllib.error.URLError as exc:
            if getattr(_CONNECTED, "value", False) or not isinstance(exc.reason, OSError):
                raise
            try:
                guard(force=True)  # 全部代理都不应答时把整个进程切到直连
            except Exception:  # noqa: BLE001 - 看门失手不耽误这一次的直连重试
                _LOGGER.warning("代理看门失败", exc_info=True)
            _LOGGER.warning(
                "代理连接失败（%s），本次改为不走代理直连：%s %s", exc.reason, *_parts(fullurl)
            )
            try:
                return self._one(retry, data, timeout, proxied=False)
            except urllib.error.HTTPError:
                raise  # 直连连上了：服务端的应答（4xx/5xx）照常交给调用方
            except urllib.error.URLError as again:
                raise urllib.error.URLError(
                    f"{exc.reason}；已绕开代理直连仍失败：{again.reason}"
                ) from exc

    @staticmethod
    def _one(
        fullurl: str | urllib.request.Request, data: Any, timeout: Any, *, proxied: bool
    ) -> urllib.response.addinfourl:
        handlers: tuple[urllib.request.BaseHandler, ...] = (
            _NotingHTTPHandler(),
            _NotingHTTPSHandler(context=_default_ssl_context()),
        )
        opener = (
            urllib.request.build_opener(*handlers)
            if proxied
            else urllib.request.build_opener(urllib.request.ProxyHandler({}), *handlers)
        )
        return cast(
            urllib.response.addinfourl, opener.open(fullurl, data, timeout)
        )


_SSL_LOCK = threading.Lock()
_SSL_CONTEXT: ssl.SSLContext | None = None


def _default_ssl_context() -> ssl.SSLContext:
    """默认校验上下文（证书链 + 主机名校验），进程内只建一次。

    Windows 上建一次要枚举系统证书库（本机实测 16 毫秒）。入口每次请求现建
    opener，上下文不缓存就等于给每一次云端 HTTPS 调用加一笔固定开销；标准库的
    全局入口同样是只建一次。``context`` 是 HTTPSHandler 的公开构造参数。
    """
    global _SSL_CONTEXT
    with _SSL_LOCK:
        if _SSL_CONTEXT is None:
            _SSL_CONTEXT = ssl.create_default_context()
        return _SSL_CONTEXT


def _watch() -> None:
    while True:
        try:
            guard()
        except Exception:  # noqa: BLE001 - 看门线程不许死：任何异常下一轮重来
            _LOGGER.warning("代理看门失败", exc_info=True)
        if _STOP.wait(_TICK):
            return


def install() -> None:
    """进程入口调用一次：``urlopen`` 带上直连兜底，并起看门线程。"""
    urllib.request.install_opener(ProxyFallbackOpener())
    _STOP.clear()
    threading.Thread(target=_watch, name="dramaclip-proxy-guard", daemon=True).start()


def _reset() -> None:
    """测试用：停下看门线程，还原看门结论、进程环境里的 ``NO_PROXY`` 与证书上下文缓存。"""
    global _SSL_CONTEXT
    _STOP.set()
    with _LOCK:
        _restore_bypass()
        _VERDICT.reset()
    _SSL_CONTEXT = None
