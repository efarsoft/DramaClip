"""联网入口：死代理看门 + 直连兜底。

夹具：本地真实站点（访问目标；用非回环主机名、经 getaddrinfo 映射到本机——
回环地址一律直连，测不到代理这条路）、记录型代理（不转发，只留痕并回自己的
应答，响应体就是「走了代理」的证据）、没人应答的代理地址。每条用例都从「没配
代理」起步：清掉本机代理环境变量与系统代理读数。

没人应答的地址用回环 0 端口：连接被系统当场拒绝（0 秒）。真实场景「代理软件
关了、端口没人监听」在 Windows 上要等约 2 秒才报拒绝（系统会重发连接请求），
只用一条端到端用例原样钉住，其余用例不陪它等。
"""

from __future__ import annotations

import asyncio
import contextlib
import datetime
import http.client
import io
import os
import socket
import socketserver
import ssl
import threading
import time
import urllib.error
import urllib.request
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import pytest

from dramaclip.infra import net

_SITE_HOST = "site.test"
_DEAD_PROXY = "127.0.0.1:0"
_PROXY_ENV_KEYS = ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "NO_PROXY")
_ORIGIN_HITS: list[tuple[str, str | None]] = []  # (路径, Host 头)
_PROXY_HITS: list[str] = []


class _Origin(BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        _ORIGIN_HITS.append((self.path, self.headers.get("Host")))
        if self.path != "/ok.txt":
            self.send_error(404)
            return
        self._reply(b"from-origin")

    def _reply(self, body: bytes, status: int = 200) -> None:
        self.send_response(status)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args: Any) -> None:
        return


class _RecordingProxy(_Origin):
    """代替真代理：不转发，只留痕并回自己的应答。"""

    def do_GET(self) -> None:
        _PROXY_HITS.append(self.requestline)
        self._reply(b"from-proxy")


class _ErroringProxy(_RecordingProxy):
    def do_GET(self) -> None:
        _PROXY_HITS.append(self.requestline)
        self._reply(b"bad gateway", status=502)


class _StallingProxy(_RecordingProxy):
    """收下请求后不应答（代理活着但上游卡死）。"""

    def do_GET(self) -> None:
        _PROXY_HITS.append(self.requestline)
        time.sleep(3)


def _closed_port() -> int:
    """确认此刻没人监听的端口（真实场景：代理软件关了）。"""
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return int(probe.getsockname()[1])


class _Server(ThreadingHTTPServer):
    def server_bind(self) -> None:
        # 同 HTTPServer.server_bind，只少一步反向域名解析（getfqdn 在本机要 1.5 秒）
        socketserver.TCPServer.server_bind(self)
        host, port = self.server_address[:2]
        self.server_name = str(host)
        self.server_port = port


@contextlib.contextmanager
def _serving(
    handler: type[BaseHTTPRequestHandler],
    port: int = 0,
    tls: tuple[Path, Path] | None = None,
) -> Iterator[str]:
    """起一个本地站点；给了 (证书, 私钥) 就走 TLS。返回 host:port。"""
    httpd = _Server(("127.0.0.1", port), handler)
    if tls is not None:
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.load_cert_chain(str(tls[0]), str(tls[1]))
        httpd.socket = context.wrap_socket(httpd.socket, server_side=True)
    threading.Thread(target=httpd.serve_forever, args=(0.05,), daemon=True).start()
    try:
        yield f"127.0.0.1:{httpd.server_address[1]}"
    finally:
        httpd.shutdown()
        httpd.server_close()


@pytest.fixture()
def tls_origin(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Iterator[str]:
    """本地 HTTPS 站点：自签一张给 site.test 的证书，并让默认校验上下文信任它。

    信任走 SSL_CERT_FILE（OpenSSL 的默认信任文件入口），不关证书校验、不碰
    私有函数——要测的就是「入口发得出一个通过完整校验的 HTTPS 请求」。
    """
    x509 = pytest.importorskip("cryptography.x509")
    hashes = pytest.importorskip("cryptography.hazmat.primitives.hashes")
    serialization = pytest.importorskip("cryptography.hazmat.primitives.serialization")
    ec = pytest.importorskip("cryptography.hazmat.primitives.asymmetric.ec")

    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(x509.NameOID.COMMON_NAME, _SITE_HOST)])
    now = datetime.datetime.now(datetime.UTC)
    cert = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - datetime.timedelta(days=1))
        .not_valid_after(now + datetime.timedelta(days=1))
        .add_extension(x509.SubjectAlternativeName([x509.DNSName(_SITE_HOST)]), critical=False)
        .sign(key, hashes.SHA256())
    )
    cert_path = tmp_path / "test-ca.pem"
    key_path = tmp_path / "test-key.pem"
    cert_path.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    key_path.write_bytes(
        key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
    )
    monkeypatch.setenv("SSL_CERT_FILE", str(cert_path))
    with _serving(_Origin, tls=(cert_path, key_path)) as address:
        yield f"{_SITE_HOST}:{address.split(':', 1)[1]}"


@pytest.fixture(autouse=True)
def _clean(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    for key in _PROXY_ENV_KEYS:
        for name in (key, key.lower()):
            monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(urllib.request, "getproxies_registry", dict, raising=False)
    _ORIGIN_HITS.clear()
    _PROXY_HITS.clear()
    net._reset()
    yield
    net._reset()  # 还原看门结论与进程环境，不串到别的用例


@pytest.fixture()
def origin() -> Iterator[str]:
    with _serving(_Origin) as address:
        yield f"{_SITE_HOST}:{address.split(':', 1)[1]}"


@pytest.fixture()
def opener(monkeypatch: pytest.MonkeyPatch) -> Iterator[Any]:
    """装上带兜底的入口，并把测试主机名映射到本机；用例结束还原全局入口。"""
    previous = urllib.request._opener
    real_getaddrinfo = socket.getaddrinfo

    def getaddrinfo(host: Any, port: Any, *args: Any, **kwargs: Any) -> Any:
        mapped = "127.0.0.1" if host == _SITE_HOST else host
        return real_getaddrinfo(mapped, port, *args, **kwargs)

    monkeypatch.setattr(socket, "getaddrinfo", getaddrinfo)
    urllib.request.install_opener(net.ProxyFallbackOpener())
    yield net
    urllib.request.install_opener(previous)


def _use_proxy(monkeypatch: pytest.MonkeyPatch, address: str = _DEAD_PROXY) -> None:
    for scheme in ("HTTP", "HTTPS"):
        monkeypatch.setenv(f"{scheme}_PROXY", f"http://{address}")


def _count_attempts(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    calls: list[str] = []
    original = net.ProxyFallbackOpener._one

    def counting(fullurl: Any, data: Any, timeout: Any, *, proxied: bool) -> Any:
        calls.append("proxied" if proxied else "direct")
        return original(fullurl, data, timeout, proxied=proxied)

    monkeypatch.setattr(net.ProxyFallbackOpener, "_one", staticmethod(counting))
    return calls


def _count_probes(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, int]]:
    calls: list[tuple[str, int]] = []
    original = net._answers

    def counting(host: str, port: int) -> bool:
        calls.append((host, port))
        return original(host, port)

    monkeypatch.setattr(net, "_answers", counting)
    return calls


def _get(url: str, data: Any = None, timeout: float = 10) -> bytes:
    with urllib.request.urlopen(url, data=data, timeout=timeout) as resp:
        body: bytes = resp.read()
    return body


# ---- 传感器：urlopen 的直连重试 ----


def test_dead_proxy_falls_back_to_direct(
    opener: Any, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture, origin: str
) -> None:
    """原样复现真实场景：代理软件关了，系统代理还指着那个没人监听的端口。"""
    _use_proxy(monkeypatch, f"127.0.0.1:{_closed_port()}")
    monkeypatch.setattr(net, "_PROBE_TIMEOUT", 0.3)  # Windows 报拒绝要约 2 秒，不等它
    attempts = _count_attempts(monkeypatch)
    with caplog.at_level("WARNING", logger="dramaclip.infra.net"):
        assert _get(f"http://{origin}/ok.txt") == b"from-origin"
    assert attempts == ["proxied", "direct"]
    assert "本次改为不走代理直连" in caplog.text
    assert os.environ["NO_PROXY"] == "*", "当场看门判死：此后各网络库都不再撞死代理"
    attempts.clear()
    assert _get(f"http://{origin}/ok.txt") == b"from-origin"
    assert attempts == ["direct"], "已判死后直接走直连，不再先撞一次"


def test_working_proxy_is_still_used(
    opener: Any, monkeypatch: pytest.MonkeyPatch, origin: str
) -> None:
    with _serving(_RecordingProxy) as proxy:
        _use_proxy(monkeypatch, proxy)
        attempts = _count_attempts(monkeypatch)
        assert _get(f"http://{origin}/ok.txt") == b"from-proxy"  # 靠代理出网的用户不受影响
    hits = _PROXY_HITS
    assert hits == [f"GET http://{origin}/ok.txt HTTP/1.1"]
    assert attempts == ["proxied"]
    assert _ORIGIN_HITS == []


def test_loopback_never_goes_through_proxy(opener: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    """llama-server 健康检查这类访问本机的请求，不依赖免代理名单里有没有 <local>。"""
    attempts = _count_attempts(monkeypatch)
    with _serving(_Origin) as target, _serving(_RecordingProxy) as proxy:
        _use_proxy(monkeypatch, proxy)
        assert _get(f"http://{target}/ok.txt") == b"from-origin"
    assert _PROXY_HITS == []
    assert attempts == ["direct"]


def test_server_error_reached_directly_is_raised_as_is(
    opener: Any, monkeypatch: pytest.MonkeyPatch, origin: str
) -> None:
    """直连连上了：服务端的 4xx 照常交给调用方，不被当成「网络失败」吞掉。"""
    _use_proxy(monkeypatch)
    attempts = _count_attempts(monkeypatch)
    with pytest.raises(urllib.error.HTTPError) as raised:
        _get(f"http://{origin}/missing.txt")
    assert raised.value.code == 404
    hits = _ORIGIN_HITS
    assert hits == [("/missing.txt", origin)]
    assert attempts == ["proxied", "direct"]


def test_proxy_http_error_is_not_retried(
    opener: Any, monkeypatch: pytest.MonkeyPatch, origin: str
) -> None:
    """HTTP 错误码是代理的应答（网络是通的）：不绕开代理重试。"""
    attempts = _count_attempts(monkeypatch)
    with _serving(_ErroringProxy) as proxy:
        _use_proxy(monkeypatch, proxy)
        with pytest.raises(urllib.error.HTTPError) as raised:
            _get(f"http://{origin}/ok.txt")
    assert raised.value.code == 502
    assert attempts == ["proxied"]
    assert "NO_PROXY" not in os.environ, "代理活着：看门不该把它判死"


def test_request_sent_over_established_connection_is_never_replayed(
    opener: Any, monkeypatch: pytest.MonkeyPatch, origin: str
) -> None:
    """连接建上了才断：请求可能已经送达，按次计费的 POST 不能重复提交。"""

    def send_then_drop(self: http.client.HTTPConnection, data: Any) -> None:
        self.connect()
        raise ConnectionResetError("连接被重置")

    attempts = _count_attempts(monkeypatch)
    with _serving(_RecordingProxy) as proxy:
        _use_proxy(monkeypatch, proxy)
        monkeypatch.setattr(http.client.HTTPConnection, "send", send_then_drop)
        with pytest.raises(urllib.error.URLError):
            _get(f"http://{origin}/ok.txt", data=b"{}")
    assert attempts == ["proxied"]


def test_read_timeout_is_never_replayed(opener: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    """等应答超时同样不重放——请求已经发出去了。"""
    attempts = _count_attempts(monkeypatch)
    with _serving(_StallingProxy) as proxy:
        _use_proxy(monkeypatch, proxy)
        with pytest.raises(TimeoutError):
            _get(f"http://{_SITE_HOST}:9/ok.txt", timeout=0.5)
    assert attempts == ["proxied"]


def test_direct_failure_names_both_attempts(
    opener: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """直连也不通：报错带上两次的原因，且仍是下载器认得的 URLError。"""
    _use_proxy(monkeypatch)
    attempts = _count_attempts(monkeypatch)
    with pytest.raises(urllib.error.URLError) as raised:
        _get(f"http://{_SITE_HOST}:0/ok.txt")
    text = str(raised.value)
    assert "已绕开代理直连仍失败" in text
    assert "urlopen error" in text
    assert attempts == ["proxied", "direct"]


def test_no_proxy_configured_means_no_second_attempt(
    opener: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    attempts = _count_attempts(monkeypatch)
    with pytest.raises(urllib.error.URLError):
        _get(f"http://{_SITE_HOST}:0/ok.txt")
    assert attempts == ["direct"]


def test_bypassed_host_goes_straight_to_direct(
    opener: Any, monkeypatch: pytest.MonkeyPatch, origin: str
) -> None:
    """免代理名单里的地址本来就不走代理：直连一次，不再多试。"""
    _use_proxy(monkeypatch)
    monkeypatch.setenv("NO_PROXY", _SITE_HOST)
    attempts = _count_attempts(monkeypatch)
    assert _get(f"http://{origin}/ok.txt") == b"from-origin"
    assert attempts == ["direct"]


def test_request_object_keeps_original_target_on_retry(
    opener: Any, monkeypatch: pytest.MonkeyPatch, origin: str
) -> None:
    """走代理那一次会改写 Request（Host 头、目标主机）；直连重试必须发原始目标。"""
    _use_proxy(monkeypatch)
    request = urllib.request.Request(f"http://{origin}/ok.txt", headers={"X-Trace": "abc"})
    with urllib.request.urlopen(request, timeout=10) as resp:
        assert resp.read() == b"from-origin"
    assert _ORIGIN_HITS[-1] == ("/ok.txt", origin)


def test_stream_body_is_not_replayed(
    opener: Any, monkeypatch: pytest.MonkeyPatch, origin: str
) -> None:
    """文件流、生成器发过就没了：照常走代理发一次，失败原样抛出，不拿空请求体重试。"""
    _use_proxy(monkeypatch)
    attempts = _count_attempts(monkeypatch)
    with pytest.raises(urllib.error.URLError):
        _get(f"http://{origin}/ok.txt", data=io.BytesIO(b"payload"))
    assert attempts == ["proxied"]


# ---- 看门：一处判死，全进程绕开 ----


def test_guard_marks_dead_proxy_and_recovers(monkeypatch: pytest.MonkeyPatch) -> None:
    dead = _closed_port()
    monkeypatch.setattr(net, "_PROBE_TIMEOUT", 0.3)
    _use_proxy(monkeypatch, f"127.0.0.1:{dead}")
    probes = _count_probes(monkeypatch)
    assert net.guard() is True
    assert os.environ["NO_PROXY"] == "*"
    assert net.goes_through_proxy("https://example.com/a") is False
    assert net.guard() is True, "还没到复查间隔：沿用结论"
    assert net.guard(force=True) is True, "已判死：并发的其它请求直接沿用，不排着队再量"
    assert len(probes) == 1
    with _serving(_RecordingProxy, dead):  # 代理软件被打开：同一个端口有人应答了
        monkeypatch.setattr(net, "_TICK", 0.0)
        time.sleep(0.01)
        assert net.guard() is False, "过了复查间隔自己再量，不用谁催"
    assert "NO_PROXY" not in os.environ
    assert net.goes_through_proxy("https://example.com/a") is True


def test_guard_leaves_working_proxy_alone(monkeypatch: pytest.MonkeyPatch) -> None:
    with _serving(_RecordingProxy) as proxy:
        _use_proxy(monkeypatch, proxy)
        assert net.guard() is False
        assert net.guard(force=True) is False
    assert "NO_PROXY" not in os.environ


def test_guard_restores_users_own_bypass_list(monkeypatch: pytest.MonkeyPatch) -> None:
    dead = _closed_port()
    monkeypatch.setattr(net, "_PROBE_TIMEOUT", 0.3)
    _use_proxy(monkeypatch, f"127.0.0.1:{dead}")
    monkeypatch.setenv("NO_PROXY", "localhost,127.0.0.1")
    assert net.guard() is True
    assert os.environ["NO_PROXY"] == "*"
    with _serving(_RecordingProxy, dead):
        monkeypatch.setattr(net, "_TICK", 0.0)
        time.sleep(0.01)
        assert net.guard() is False
    assert os.environ["NO_PROXY"] == "localhost,127.0.0.1", "用户自己的免代理名单原样还回去"


def test_guard_without_proxies_touches_nothing(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("NO_PROXY", "localhost")
    assert net.guard() is False
    assert net.guard(force=True) is False
    assert os.environ["NO_PROXY"] == "localhost"


def test_guard_sees_system_proxy_behind_own_bypass(monkeypatch: pytest.MonkeyPatch) -> None:
    """看门自己写的 NO_PROXY=* 不能把系统代理挡在外面，否则判死与恢复来回翻转。"""
    monkeypatch.setattr(
        urllib.request, "getproxies_environment", lambda: {"no": "*"}, raising=False
    )
    system = {"http": f"http://{_DEAD_PROXY}", "https": f"http://{_DEAD_PROXY}"}
    monkeypatch.setattr(urllib.request, "getproxies_registry", lambda: system, raising=False)
    assert net.configured_proxies() == system
    assert net.guard() is True


def test_guard_does_not_keep_poking_a_working_proxy(monkeypatch: pytest.MonkeyPatch) -> None:
    with _serving(_RecordingProxy) as proxy:
        _use_proxy(monkeypatch, proxy)
        probes = _count_probes(monkeypatch)
        assert net.guard() is False
        assert net.guard() is False
        assert len(probes) == 1, "判活后不去连用户的代理"
        monkeypatch.setattr(net, "_RECHECK_ALIVE", 0.0)
        assert net.guard() is False
        assert len(probes) == 2, "过了复查间隔才再量一次"


def test_guard_reprobes_when_proxy_config_changes(monkeypatch: pytest.MonkeyPatch) -> None:
    with _serving(_RecordingProxy) as proxy:
        _use_proxy(monkeypatch, proxy)
        assert net.guard() is False
        _use_proxy(monkeypatch)
        assert net.guard() is True, "代理换了地址：不看旧结论，当场量"


def test_guard_partial_outage_is_not_death(monkeypatch: pytest.MonkeyPatch) -> None:
    """配了两个代理、只死一个：不算死，不替用户改走法（照常走代理，坏了的那条报错）。"""
    with _serving(_RecordingProxy) as alive:
        monkeypatch.setenv("HTTP_PROXY", f"http://{alive}")
        monkeypatch.setenv("HTTPS_PROXY", f"http://{_DEAD_PROXY}")
        assert net.guard() is False
    assert "NO_PROXY" not in os.environ


def test_install_marks_dead_proxy_without_any_request(monkeypatch: pytest.MonkeyPatch) -> None:
    """一开机只用了云端 SDK（不经过 urlopen）也该被覆盖：看门线程自己会量。"""
    _use_proxy(monkeypatch)
    previous = urllib.request._opener
    try:
        net.install()
        assert isinstance(urllib.request._opener, net.ProxyFallbackOpener)
        deadline = time.monotonic() + 5
        while os.environ.get("NO_PROXY") != "*" and time.monotonic() < deadline:
            time.sleep(0.05)
        assert os.environ.get("NO_PROXY") == "*"
    finally:
        net._reset()
        urllib.request.install_opener(previous)
    deadline = time.monotonic() + 5
    while any(t.name == "dramaclip-proxy-guard" and t.is_alive() for t in threading.enumerate()):
        assert time.monotonic() < deadline, "看门线程应随 _reset 退出"
        time.sleep(0.05)


# ---- 其它网络栈认同一个开关 ----


def test_requests_sdk_path_follows_the_bypass(
    opener: Any, monkeypatch: pytest.MonkeyPatch, origin: str
) -> None:
    """云端 SDK 的同步栈读的也是同一份系统代理设置与 NO_PROXY。"""
    requests = pytest.importorskip("requests")
    _use_proxy(monkeypatch)
    with pytest.raises(requests.exceptions.ProxyError):
        requests.get(f"http://{origin}/ok.txt", timeout=10)
    assert net.guard() is True
    assert requests.get(f"http://{origin}/ok.txt", timeout=10).content == b"from-origin"


def test_aiohttp_trust_env_follows_the_bypass(
    opener: Any, monkeypatch: pytest.MonkeyPatch, origin: str
) -> None:
    """云端 SDK 的异步栈与 edge-tts 都是 aiohttp(trust_env=True)。"""
    aiohttp = pytest.importorskip("aiohttp")
    previous_policy = asyncio.get_event_loop_policy()
    selector_policy = getattr(asyncio, "WindowsSelectorEventLoopPolicy", None)
    if selector_policy is not None:
        # aiohttp 不支持 Windows 的 Proactor 循环；只在本用例内换，结束还原
        asyncio.set_event_loop_policy(selector_policy())

    async def fetch() -> bytes:
        async with (
            aiohttp.ClientSession(trust_env=True) as session,
            session.get(f"http://{origin}/ok.txt") as resp,
        ):
            body: bytes = await resp.read()
            return body

    try:
        _use_proxy(monkeypatch)
        with pytest.raises(aiohttp.ClientConnectorError):
            asyncio.run(fetch())
        assert net.guard() is True
        assert asyncio.run(fetch()) == b"from-origin"
    finally:
        asyncio.set_event_loop_policy(previous_policy)


# ---- 纯函数 ----


@pytest.mark.parametrize(
    ("host", "expected"),
    [
        ("127.0.0.1", True),
        ("127.5.6.7", True),
        ("::1", True),
        ("localhost", True),
        ("LOCALHOST", True),
        ("example.com", False),
        ("127.evil.com", False),  # 以 127. 开头的主机名不是回环地址
        ("192.168.1.1", False),
        ("", False),
    ],
)
def test_is_loopback(host: str, expected: bool) -> None:
    assert net.is_loopback(host) is expected


@pytest.mark.parametrize(
    ("address", "expected"),
    [
        ("http://127.0.0.1:0", ("127.0.0.1", 0)),  # 0 是写了的端口，不当成「没写」
        ("127.0.0.1:7890", ("127.0.0.1", 7890)),
        ("http://proxy.corp", ("proxy.corp", 80)),  # 没写端口按协议默认
        ("https://proxy.corp", ("proxy.corp", 443)),
        ("socks5://[::1]:1080", ("::1", 1080)),
        ("http://user:pw@10.0.0.1:3128", ("10.0.0.1", 3128)),  # 带账号密码的写法
        ("http://127.0.0.1:notaport", None),  # 端口格式不对：跳过，不当成默认端口
    ],
)
def test_proxy_endpoints(address: str, expected: tuple[str, int] | None) -> None:
    assert net.proxy_endpoints({"https": address}) == (() if expected is None else (expected,))


def test_proxy_endpoints_dedupes_and_skips_unparseable() -> None:
    proxies = {
        "http": "127.0.0.1:7890",
        "https": "http://user:pw@10.0.0.1:3128",
        "ftp": "127.0.0.1:21",
        "no": "*",
        "socks": "127.0.0.1:7890",
        "wss": "bad:host:port",
    }
    assert net.proxy_endpoints(proxies) == (("10.0.0.1", 3128), ("127.0.0.1", 7890))
    assert net.proxy_endpoints({}) == ()


# ---- HTTPS：真发请求 ----
#
# 2026-12-08 的事故面：入口的 HTTPS 处理器照抄了旧版标准库的参数签名，读一个 3.12
# 已经不存在的属性，每一次 HTTPS 请求都抛 AttributeError，两批出片全灭。当时 40 条
# 用例全是本地明文 HTTP，没有一条真发 HTTPS。下面几条补的就是这个洞，并钉住
# 「不对标准库这两个方法的签名做任何假设」。


def test_https_request_passes_full_certificate_checks(
    opener: Any, monkeypatch: pytest.MonkeyPatch, tls_origin: str
) -> None:
    """证书链与主机名校验照常生效，请求照常成功。"""
    attempts = _count_attempts(monkeypatch)
    assert _get(f"https://{tls_origin}/ok.txt") == b"from-origin"
    assert attempts == ["direct"]


def test_https_handler_never_rewrites_stdlib_open_methods() -> None:
    """入口只在 do_open 换连接类：http_open / https_open 必须还是标准库原版。"""
    assert "http_open" not in vars(net._NotingHTTPHandler)
    assert "https_open" not in vars(net._NotingHTTPSHandler)
    assert net._NotingHTTPHandler.do_open is not urllib.request.HTTPHandler.do_open


def test_https_still_rejects_untrusted_certificate(
    opener: Any, monkeypatch: pytest.MonkeyPatch, tls_origin: str
) -> None:
    """信任库里没有这张证书：必须是证书校验失败，不能悄悄放行。"""
    monkeypatch.setenv("SSL_CERT_FILE", str(Path(__file__).with_name("no-such-ca.pem")))
    with pytest.raises(urllib.error.URLError) as raised:
        _get(f"https://{tls_origin}/ok.txt")
    assert isinstance(raised.value.reason, ssl.SSLCertVerificationError)


def test_https_falls_back_to_direct_when_proxy_is_dead(
    opener: Any, monkeypatch: pytest.MonkeyPatch, tls_origin: str
) -> None:
    """https 目标走代理要先建隧道（CONNECT）：代理连不上，直连重试照样过完整校验。"""
    _use_proxy(monkeypatch)
    attempts = _count_attempts(monkeypatch)
    assert _get(f"https://{tls_origin}/ok.txt") == b"from-origin"
    assert attempts == ["proxied", "direct"]


def test_https_falls_back_when_proxy_refuses_tunnel(
    opener: Any, monkeypatch: pytest.MonkeyPatch, tls_origin: str
) -> None:
    """代理活着但不肯建隧道（请求还没送到目标站点）：同样直连重试。"""
    attempts = _count_attempts(monkeypatch)
    with _serving(_RecordingProxy) as proxy:  # 普通站点没有 do_CONNECT，对 CONNECT 回 501
        _use_proxy(monkeypatch, proxy)
        assert _get(f"https://{tls_origin}/ok.txt") == b"from-origin"
    assert attempts == ["proxied", "direct"]


def test_default_ssl_context_is_built_once_per_process(
    monkeypatch: pytest.MonkeyPatch, tls_origin: str
) -> None:
    """Windows 上建一次证书上下文要枚举系统证书库：进程内复用，不按请求重建。"""
    calls: list[int] = []
    real = ssl.create_default_context

    def counting() -> ssl.SSLContext:
        calls.append(1)
        return real()

    monkeypatch.setattr(net.ssl, "create_default_context", counting)
    first = net._default_ssl_context()
    assert net._default_ssl_context() is first
    assert len(calls) == 1
