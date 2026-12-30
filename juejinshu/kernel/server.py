"""HTTP 内核：静态界面 + `/api/health` `/api/snapshot` `/api/command`（`docs/03` §4）。

- 端口默认 0（随机 loopback）；`JJS_PORT` 可指定；
- 起好后若有 `JJS_READY_FILE`，把**实际端口**写进去（门靠它拿到地址）；
- 静态目录默认 `juejinshu/ui/`（票 02 产）；目录还没有时 `/` 回 404，内核照活；
- 只有 `/api/snapshot` 认 `Accept-Encoding`（`tablet-p1` 票 03）：客户端要了才压，
  不要就逐字节回原文。`/api/health`、`/api/command` 与静态文件一律不压 —— 静态文件
  本来就走浏览器缓存，最大的那一包（每帧 264.6 KiB 的图数据）才值得付压缩的 CPU。
"""
from __future__ import annotations

import gzip
import json
import logging
import mimetypes
import os
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlsplit

from .. import version
from ..core import paths
from ..core.errors import KernelError
from . import api, bridge

UI_DIR = Path(__file__).resolve().parents[1] / "ui"
_LOG = logging.getLogger("juejinshu.kernel.server")


def _client_error(exc: KernelError) -> dict[str, Any]:
    """HTTP 边界错误脱敏：INTERNAL 异常只写本地日志，绝不向界面/用户泄露底层堆栈与本机路径。"""
    if exc.code == "INTERNAL":
        _LOG.error("内核内部异常已脱敏拦截：%s", exc.text)
        return {"code": "INTERNAL", "text": "操作未能完成，请重试（详情已记入本地日志）"}
    return exc.to_dict()

#: 关于页静态首帧里的版本占位符（`ui/index.html`）。**发出去之前**由 `render_index_html()`
#: 换成 `juejinshu.version()`：静态首帧与运行时值是同一个来源，刷新/首帧都不闪，
#: 而且 `index.html` 里不用抄一个版本数字（抄了就是第二份真值，`docs/03` §4.1）。
VERSION_TOKEN = b"{{version}}"

MIME_OVERRIDES = {
    ".js": "text/javascript; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".html": "text/html; charset=utf-8",
    ".json": "application/json; charset=utf-8",
    ".svg": "image/svg+xml",
    ".ico": "image/x-icon",
    ".woff2": "font/woff2",
}


def _mime(path: Path) -> str:
    return MIME_OVERRIDES.get(path.suffix.lower()) or \
        (mimetypes.guess_type(path.name)[0] or "application/octet-stream")


def render_index_html(body: bytes) -> bytes:
    """把 `index.html` 里的 `{{version}}` 换成产品版本（`docs/03` §4.1）。

    只替换**发出去的这一份字节**，磁盘上的文件不动：关于页的静态首帧因此在任何容器里
    （PC 的 Edge、平板的 WebView）都与快照里的 `version` 一字不差，第一帧就不会闪一下旧号。
    文件里没有占位符（测试夹具的迷你 `index.html`）时原样返回。
    """
    return body.replace(VERSION_TOKEN, version().encode("utf-8"))


#: `/api/snapshot` 的压缩级别（`tablet-p1` 票 03）。级别是拿实测曲线挑的，不是默认值：
#: 1902 根的最长训练态、同一份 270972 B 的帧（**同一数据根下**逐字节可复现 —— 快照里有四处
#: 根目录派生的绝对路径串（`home.records_dir` / `settings.records_dir` /
#: `settings.theme_export_default` / `tools.orig_detail.path`），换个根目录就换字节：四份历史
#: 读数 270956 / 270972 / 270980 / 270996 差的就是它们，评审 S10），本机实测 ——
#:
#:   level 1: 112.5 KiB  p95 2.1 ms   （超 100 KiB 的预算，弃）
#:   level 3:  73.6 KiB  p95 5.0 ms
#:   level 4:  72.0 KiB  p95 6.1 ms   ← 用这个
#:   level 6:  69.6 KiB  p95 10–18 ms （只多省 2.4 KiB，机器一忙就顶到 15 ms 的判据线上）
#:   level 9:  65.3 KiB  p95 21.8 ms  （违反本票的耗时判据）
#:
#: 一帧 4 Hz（播放 10 Hz）的路径上，省 2.4 KiB 不值多花一倍 CPU。
#: 改这个常量要先重测：`analysis/tests/test_kernel_server_gzip.py` 用 `GZIP_LEVEL` 量 p95。
GZIP_LEVEL = 4

#: 同一份快照有两种线形态（原文 / gzip），中间层缓存必须按这个请求头分键。
ACCEPT_ENCODING_VARY = "Accept-Encoding"

#: 认的 gzip 名字：`gzip` 是浏览器发的，`x-gzip` 是历史别名；`*` 是「别的都行」。
GZIP_TOKENS = frozenset({"gzip", "x-gzip"})
#: 「别的都行」那条通配；只在**没有**显式 `gzip` / `x-gzip` 条目时才轮到它（评审 N3）。
WILDCARD_TOKEN = "*"


def _quality(params: str) -> float:
    """`Accept-Encoding` 条目里 `;q=0.5` 的值；没有 q、或写坏了就按 RFC 的默认 1.0。"""
    quality = 1.0
    for param in params.split(";"):
        key, _, value = param.partition("=")
        if key.strip().lower() == "q":
            try:
                quality = float(value.strip())
            except ValueError:
                quality = 1.0
    return quality


def accepts_gzip(header: str | None) -> bool:
    """`Accept-Encoding` 里有没有能用的 gzip（`q=0` 视为明确拒绝，不猜客户端意图）。

    优先级照 RFC 9110 §12.5.3 的「最精确匹配」：显式的 `gzip` / `x-gzip` 条目压过 `*`
    —— `gzip;q=0, *` 是**拒绝** gzip，不能走 `*` 那条分支返回 True（评审 N3：原来的写法
    与 docstring 和 RFC 都相反）。同一 token 写了两遍时认第一条（浏览器不发这种头，
    真发了也没有「哪条为准」的共识，不猜）。

    只在 `/api/snapshot` 上问这一句：`Accept-Encoding: gzip, deflate, br` 是浏览器的默认头，
    认 `br` / `deflate` 就要多引编码实现，本票只用标准库 gzip（`spec.md` 的「不做」）。
    """
    if not header:
        return False
    explicit: float | None = None
    wildcard: float | None = None
    for chunk in header.split(","):
        name, _, params = chunk.partition(";")
        token = name.strip().lower()
        if token not in GZIP_TOKENS and token != WILDCARD_TOKEN:
            continue
        quality = _quality(params)
        if token == WILDCARD_TOKEN:
            if wildcard is None:
                wildcard = quality
        elif explicit is None:
            explicit = quality
    if explicit is not None:
        return explicit > 0
    if wildcard is not None:
        return wildcard > 0
    return False


class KernelServer:
    """一把 HTTPServer 的壳：`start()` 起线程，`shutdown()` 收摊。"""

    def __init__(
        self,
        ctx: api.KernelContext | None = None,
        ui_dir: Path | str | None = None,
        host: str = "127.0.0.1",
        port: int | None = None,
    ) -> None:
        self.ctx = ctx if ctx is not None else api.KernelContext()
        self.ui_dir = Path(ui_dir) if ui_dir is not None else UI_DIR
        self.host = host
        self._wanted_port = _env_port() if port is None else int(port)
        handler = _make_handler(self.ctx, self.ui_dir)
        self._httpd = ThreadingHTTPServer((host, self._wanted_port), handler)
        self._httpd.daemon_threads = True
        self._thread: threading.Thread | None = None

    @property
    def port(self) -> int:
        return int(self._httpd.server_address[1])

    @property
    def url(self) -> str:
        return f"http://{self.host}:{self.port}/"

    def start(self) -> int:
        """绑定后调用：写 ready 文件、起服务线程，返回实际端口。"""
        self._write_ready_file()
        self._thread = threading.Thread(target=self._httpd.serve_forever,
                                        name="jjs-kernel", daemon=True)
        self._thread.start()
        return self.port

    def serve_forever(self) -> None:
        self._httpd.serve_forever()

    def shutdown(self) -> None:
        self._httpd.shutdown()
        self._httpd.server_close()
        if self._thread is not None:
            self._thread.join(timeout=5)
            self._thread = None

    def _write_ready_file(self) -> None:
        target = os.environ.get(paths.ENV_READY_FILE, "").strip()
        if not target:
            return
        path = Path(target)
        entry = {"port": self.port, "url": self.url, "pid": os.getpid()}
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            tmp = path.with_name(path.name + ".tmp")
            tmp.write_text(json.dumps(entry), encoding="utf-8")
            os.replace(tmp, path)
        except OSError:
            pass


def _env_port() -> int:
    raw = os.environ.get(paths.ENV_PORT, "").strip()
    try:
        return int(raw) if raw else 0
    except ValueError:
        return 0


def snapshot_payload(ctx: api.KernelContext) -> dict[str, Any]:
    """要发出去的快照：持 `bridge._LOCK` 组装（`api.snapshot`）+ 序列化前的瘦身（`api.slim`）。

    只此一处出口：`GET /api/snapshot` 与 `/api/command` 的回包都走它 —— 界面看到的每一帧
    精度只有一种（`tablet-p1` 票 02），且并发 HTTP 线程绝不读到命令执行中途的撕裂态（ADR-0032）。
    """
    with bridge._LOCK:
        return api.slim(api.snapshot(ctx))


def _make_handler(ctx: api.KernelContext, ui_dir: Path) -> type[BaseHTTPRequestHandler]:
    """每个服务器一份 handler 类（把 ctx / ui_dir 挂在类上，不用全局）。"""

    class Handler(BaseHTTPRequestHandler):
        #: 响应头 `Server:` 里的版本，与产品版本同源（别写死字面量）。
        #: 用 property 而不是类属性：类属性在 handler 类造出来那一刻就绑死了，
        #: 「改真值 → 一起变」在那条路径上就不成立（`test_version_single_truth.py` 会验）。
        @property
        def server_version(self) -> str:
            return f"juejinshu/{version()}"

        protocol_version = "HTTP/1.1"

        # -- 基础 ---------------------------------------------------
        def log_message(self, fmt: str, *args: Any) -> None:  # 静音：日志走 app.log
            return

        def _send(self, status: int, payload: bytes, content_type: str,
                  extra: dict[str, str] | None = None) -> None:
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(payload)))
            for key, value in (extra or {}).items():
                self.send_header(key, value)
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(payload)

        def _json(self, status: int, data: Any,
                  extra: dict[str, str] | None = None,
                  *, compressible: bool = False) -> None:
            """JSON 回包。`compressible=True` 时才看 `Accept-Encoding`（只有 `/api/snapshot`）。

            两种形态的**响应体语义完全一致**：解压后与原文逐字节相等（同一份 `json.dumps`）。
            `Vary` 两种情况都发 —— 不压的那一路也要发，否则中间层会把 gzip 那份发给不要压缩的
            客户端（票 03 的判据 5）。
            """
            body = json.dumps(data, ensure_ascii=False).encode("utf-8")
            headers = dict(extra or {})
            if compressible:
                headers["Vary"] = ACCEPT_ENCODING_VARY
                if accepts_gzip(self.headers.get("Accept-Encoding")):
                    # mtime=0：同一帧压出来的字节每次都一样，体积判据与回滚比对才可复现
                    body = gzip.compress(body, GZIP_LEVEL, mtime=0)
                    headers["Content-Encoding"] = "gzip"
            self._send(status, body, "application/json; charset=utf-8", headers)

        def _text(self, status: int, text: str) -> None:
            self._send(status, text.encode("utf-8"), "text/plain; charset=utf-8")

        # -- 路由 ---------------------------------------------------
        def do_GET(self) -> None:  # noqa: N802 (http.server 约定)
            path = unquote(urlsplit(self.path).path)
            if path == "/api/health":
                self._json(200, {"ok": True, "version": version()})
                return
            if path == "/api/snapshot":
                # 唯一认 Accept-Encoding 的端点（票 03）：客户端要了才压，不要就逐字节照旧
                self._json(200, snapshot_payload(ctx), {"Cache-Control": "no-store"},
                           compressible=True)
                return
            if path == "/":
                self._serve_static("index.html")
                return
            if path.startswith("/ui/"):
                self._serve_static(path[len("/ui/"):])
                return
            self._text(404, "not found")

        def do_POST(self) -> None:  # noqa: N802
            path = unquote(urlsplit(self.path).path)
            if path != "/api/command":
                self._text(404, "not found")
                return
            try:
                payload = self._read_json_body()
                cmd = payload.get("cmd")
                if not isinstance(cmd, str) or not cmd:
                    raise KernelError("BAD_REQUEST", "缺少 cmd")
                args = payload.get("args") or {}
                if not isinstance(args, dict):
                    raise KernelError("BAD_REQUEST", "args 必须是对象")
            except KernelError as exc:
                self._json(200, {"ok": False, "error": exc.to_dict(),
                                 "snapshot": snapshot_payload(ctx)})
                return
            with bridge._LOCK:
                try:
                    bridge.dispatch(ctx, cmd, args)
                except KernelError as exc:
                    snap = snapshot_payload(ctx)
                    self._json(200, {"ok": False, "error": _client_error(exc), "snapshot": snap})
                    return
                snap = snapshot_payload(ctx)
            self._json(200, {"ok": True, "snapshot": snap})

        # -- 细节 ---------------------------------------------------
        def _read_json_body(self) -> dict[str, Any]:
            try:
                length = int(self.headers.get("Content-Length") or 0)
            except ValueError:
                raise KernelError("BAD_REQUEST", "Content-Length 不合法") from None
            raw = self.rfile.read(length) if length > 0 else b""
            if not raw:
                raise KernelError("BAD_REQUEST", "请求体是空的")
            try:
                data = json.loads(raw.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError):
                raise KernelError("BAD_REQUEST", "请求格式不正确，请重试") from None
            if not isinstance(data, dict):
                raise KernelError("BAD_REQUEST", "请求体必须是 JSON 对象")
            return data

        def _serve_static(self, rel: str) -> None:
            target = (ui_dir / rel).resolve()
            root = ui_dir.resolve()
            if not target.is_relative_to(root) or not target.is_file():
                self._text(404, "not found")
                return
            try:
                body = target.read_bytes()
            except OSError:
                self._text(500, "read error")
                return
            if target.name == "index.html":
                # 关于页静态首帧：占位符在这里换成真值（`/` 与 `/ui/index.html` 同一份）
                body = render_index_html(body)
            self._send(200, body, _mime(target))

    return Handler


def serve(port: int | None = None) -> int:
    """CLI `serve`：起内核并阻塞（门用它）。"""
    srv = KernelServer(api.KernelContext(), port=port)
    srv.start()
    print(f"[juejinshu] kernel on {srv.url}", flush=True)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        srv.shutdown()
    return 0
