"""HTTP 契约（`docs/03` §4）：health / snapshot / command / 静态资源 / ready 文件。"""
from __future__ import annotations

import json
import urllib.error
import urllib.request

import pytest

import juejinshu
from juejinshu.kernel import api, server

pytestmark = pytest.mark.kernel


def _get(port, path):
    url = f"http://127.0.0.1:{port}{path}"
    with urllib.request.urlopen(url, timeout=5) as resp:
        return resp.status, dict(resp.headers), resp.read()


def _post(port, path, payload):
    url = f"http://127.0.0.1:{port}{path}"
    data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(url, data=data, method="POST",
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=5) as resp:
            return resp.status, json.loads(resp.read())
    except urllib.error.HTTPError as exc:  # 4xx/5xx 也要能读 body
        return exc.code, json.loads(exc.read() or b"{}")


@pytest.fixture()
def ui_dir(tmp_path):
    ui = tmp_path / "ui"
    ui.mkdir()
    (ui / "index.html").write_text("<!doctype html><title>jjs</title>", encoding="utf-8")
    (ui / "app.js").write_text("console.log(1)", encoding="utf-8")
    return ui


@pytest.fixture()
def live_server(tmp_path, ui_dir, monkeypatch):
    monkeypatch.setenv("JJS_ROOT", str(tmp_path / "root"))
    srv = server.KernelServer(api.KernelContext(root=tmp_path / "root"), ui_dir=ui_dir)
    srv.start()
    yield srv
    srv.shutdown()


def test_health(live_server):
    status, headers, body = _get(live_server.port, "/api/health")
    assert status == 200
    assert json.loads(body) == {"ok": True, "version": juejinshu.__version__}
    assert "application/json" in headers["Content-Type"]


def test_snapshot_is_not_cached(live_server):
    status, headers, body = _get(live_server.port, "/api/snapshot")
    assert status == 200
    assert headers["Cache-Control"] == "no-store"
    snap = json.loads(body)
    assert snap["version"] == juejinshu.__version__
    assert snap["phase"] == "idle"
    assert "session" in snap and "chart" in snap


def test_unknown_command_error_envelope(live_server):
    status, body = _post(live_server.port, "/api/command", {"cmd": "nope"})
    assert status == 200
    assert body["ok"] is False
    assert body["error"]["code"] == "UNKNOWN_CMD"
    assert body["error"]["text"]
    assert body["snapshot"]["version"] == juejinshu.__version__


def test_known_unimplemented_command(live_server):
    """清单内有、但此刻没人接的命令 → `NOT_IMPLEMENTED`（不是 500，也不是静默成功）。

    命令按票逐条落地，所以这里临时摘掉处理器来稳定地造出「没人接」的状态；
    已接上的命令由各自的票测行为（`docs/03` §5 的归属表）。
    """
    from juejinshu.kernel import bridge

    saved = dict(bridge._HANDLERS)
    bridge._HANDLERS.clear()
    try:
        status, body = _post(live_server.port, "/api/command",
                             {"cmd": "train.start", "args": {"cash": 100000}})
    finally:
        bridge._HANDLERS.update(saved)
    assert status == 200 and body["ok"] is False
    assert body["error"]["code"] == "NOT_IMPLEMENTED"


def test_bad_json_body(live_server):
    url = f"http://127.0.0.1:{live_server.port}/api/command"
    req = urllib.request.Request(url, data=b"{oops", method="POST",
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=5) as resp:
        body = json.loads(resp.read())
    assert body["ok"] is False and body["error"]["code"] == "BAD_REQUEST"


def test_root_serves_index_and_static(live_server):
    status, headers, body = _get(live_server.port, "/")
    assert status == 200 and b"<title>jjs" in body
    assert "text/html" in headers["Content-Type"]
    status, headers, body = _get(live_server.port, "/ui/app.js")
    assert status == 200 and b"console.log" in body
    assert "javascript" in headers["Content-Type"]


def test_missing_index_is_not_a_crash(tmp_path, monkeypatch):
    monkeypatch.setenv("JJS_ROOT", str(tmp_path / "root"))
    empty = tmp_path / "empty_ui"
    empty.mkdir()
    srv = server.KernelServer(api.KernelContext(root=tmp_path / "root"), ui_dir=empty)
    srv.start()
    try:
        with pytest.raises(urllib.error.HTTPError) as exc:
            _get(srv.port, "/")
        assert exc.value.code == 404
        # 内核还活着
        status, _headers, _body = _get(srv.port, "/api/health")
        assert status == 200
    finally:
        srv.shutdown()


def test_path_traversal_is_blocked(live_server):
    with pytest.raises(urllib.error.HTTPError) as exc:
        _get(live_server.port, "/ui/../secret.txt")
    assert exc.value.code in (400, 403, 404)


def test_ready_file_written_with_actual_port(tmp_path, ui_dir, monkeypatch):
    ready = tmp_path / "ready.json"
    monkeypatch.setenv("JJS_ROOT", str(tmp_path / "root"))
    monkeypatch.setenv("JJS_READY_FILE", str(ready))
    srv = server.KernelServer(api.KernelContext(root=tmp_path / "root"), ui_dir=ui_dir)
    srv.start()
    try:
        assert ready.is_file()
        payload = json.loads(ready.read_text(encoding="utf-8"))
        assert payload["port"] == srv.port
        assert payload["url"].endswith(f":{srv.port}/")
    finally:
        srv.shutdown()


def test_no_ready_file_when_env_unset(tmp_path, ui_dir, monkeypatch):
    monkeypatch.setenv("JJS_ROOT", str(tmp_path / "root"))
    monkeypatch.delenv("JJS_READY_FILE", raising=False)
    srv = server.KernelServer(api.KernelContext(root=tmp_path / "root"), ui_dir=ui_dir)
    srv.start()
    try:
        assert srv.port > 0
    finally:
        srv.shutdown()
