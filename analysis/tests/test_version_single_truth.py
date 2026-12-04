# -*- coding: utf-8 -*-
"""票 14 · 版本单一真值：**改真值，四处一起变**（不是四处各写一个 `1.0.0`）。

四条判据（`docs/03` §4.1）：

1. **机制**：把 `juejinshu.__version__` 换成哨兵值，健康检查 / 快照（含 `settings.version`
   —— 关于页那一格的数据源）/ 关于页静态首帧 / `--version` 四处**同时**跟着变。
   谁写死了字面量，谁就留在旧号上，这条就红。
2. **首帧不闪**：内核**发出去**的 `index.html`（真文件，不是夹具）里关于页那一格与同一时刻
   快照里的 `version` 逐字相等，且没有 `{{version}}` 残留 —— 静态首帧与运行时值同源。
3. **没有第二份真值**：`juejinshu/**` 的 `.py/.js/.html` 里，产品版本字面量只许出现在
   `__init__.py`（唯一真值）。把 `1.0.0` 抄进 HTML/JS/Python 的第二处就红。
4. **发布号**：`__version__` 是 `1.0.0` 这一条在 `test_skeleton.py`（全仓库唯一的产品版本
   字面量），这里不重复写。

为什么哨兵值能测出「同源」：`juejinshu.version()` 每次调用都读模块全局 `__version__`，
而 `from .. import __version__` 会在导入那一刻把字符串绑死、改真值改不到它。所以这条用
`monkeypatch.setattr(juejinshu, "__version__", …)` 是在验**取值路径**，不是在比字符串。
"""
from __future__ import annotations

import json
import re
import urllib.request
from pathlib import Path

import pytest

import juejinshu
from juejinshu.kernel import api, server

pytestmark = pytest.mark.kernel

ROOT = Path(__file__).resolve().parents[2]
PKG = ROOT / "juejinshu"

#: 哨兵版本：只活在这一条用例里，跟发布号无关（发布号见 `test_skeleton.py`）
SENTINEL = "9.9.9-sentinel"

#: 关于页那一格在 HTML 里的标记（`data-id` 与 `data-test` 是同一格）
VERSION_CELL = re.compile(
    r'data-test="settings\.field\.version"\s*>\s*([^<]*?)\s*<')


def _get(port: int, path: str) -> tuple[int, dict, bytes]:
    url = f"http://127.0.0.1:{port}{path}"
    with urllib.request.urlopen(url, timeout=10) as resp:
        return resp.status, dict(resp.headers), resp.read()


@pytest.fixture()
def kernel(tmp_path, monkeypatch):
    """一个真内核：临时根 + 临时界面目录（带占位符），不碰资源库、不闯慢盘。"""
    monkeypatch.setenv("JJS_ROOT", str(tmp_path / "root"))
    monkeypatch.delenv("YF_RESOURCE_LIB", raising=False)
    monkeypatch.delenv("JJS_RESOURCE_LIB", raising=False)
    ui = tmp_path / "ui"
    ui.mkdir()
    (ui / "index.html").write_text(
        '<!doctype html><span data-id="settings.field.version" '
        'data-test="settings.field.version">{{version}}</span>', encoding="utf-8")
    srv = server.KernelServer(api.KernelContext(root=tmp_path / "root"), ui_dir=ui)
    srv.start()
    yield srv
    srv.shutdown()


# ---------------------------------------------------------------- 1 机制


def test_four_references_follow_the_single_truth(kernel, monkeypatch):
    """改真值 → 健康检查 / 快照 / 关于页首帧 / CLI 四处一起变。"""
    monkeypatch.setattr(juejinshu, "__version__", SENTINEL)
    assert juejinshu.version() == SENTINEL, "`version()` 必须每次读 `__version__`"

    # ① 健康检查
    status, headers, body = _get(kernel.port, "/api/health")
    assert status == 200
    assert json.loads(body) == {"ok": True, "version": SENTINEL}, "健康检查没跟真值走"
    assert headers["Server"].startswith(f"juejinshu/{SENTINEL}"), \
        "响应头 Server 还是旧写法：%r" % headers["Server"]

    # ② 快照（`settings.version` 就是关于页那一格的数据源）
    snap = json.loads(_get(kernel.port, "/api/snapshot")[2])
    assert snap["version"] == SENTINEL, "快照没跟真值走"
    assert snap["settings"]["version"] == SENTINEL, "设置分区（关于）没跟真值走"

    # ③ 关于页静态首帧：内核发出去的那一份字节
    html = _get(kernel.port, "/")[2].decode("utf-8")
    assert VERSION_CELL.search(html), "关于页那一格不在发出去的 HTML 里"
    assert VERSION_CELL.search(html).group(1) == SENTINEL, "静态首帧没跟真值走"
    assert "{{version}}" not in html, "占位符原样发给了浏览器（首帧会显示 {{version}}）"


def test_cli_version_reads_the_same_truth(monkeypatch, capsys):
    """④ `--version`：同一条取值路径（`juejinshu.version()`），不是另一个字面量。"""
    from juejinshu import __main__ as cli

    monkeypatch.setattr(juejinshu, "__version__", SENTINEL)
    with pytest.raises(SystemExit) as exc:
        cli.main(["--version"])
    assert exc.value.code == 0
    assert capsys.readouterr().out.strip() == SENTINEL, "CLI 的 --version 没跟真值走"


# ---------------------------------------------------------------- 2 首帧 = 运行时值


def test_served_index_first_frame_equals_runtime_value(tmp_path, monkeypatch):
    """真 `juejinshu/ui/index.html`：发出去的静态首帧与同一时刻快照逐字相等（刷新不闪）。"""
    monkeypatch.setenv("JJS_ROOT", str(tmp_path / "root"))
    monkeypatch.delenv("YF_RESOURCE_LIB", raising=False)
    monkeypatch.delenv("JJS_RESOURCE_LIB", raising=False)
    srv = server.KernelServer(api.KernelContext(root=tmp_path / "root"))  # 默认 ui_dir
    srv.start()
    try:
        raw = _get(srv.port, "/")[2]
        text = raw.decode("utf-8")
        assert b"{{version}}" not in raw, "产品 index.html 的占位符没被替换"
        shown = VERSION_CELL.search(text)
        assert shown, "关于页那一格不在发出去的 HTML 里（`settings.field.version`）"
        assert shown.group(1) == json.loads(
            _get(srv.port, "/api/snapshot")[2])["version"], "静态首帧与运行时值不是一个数字"
        assert shown.group(1), "关于页版本是空的"
    finally:
        srv.shutdown()


def test_source_index_carries_the_token_not_a_number():
    """磁盘上的 `index.html` 写的是占位符：抄一个数字进去，刷新就会闪一下旧号。"""
    text = (PKG / "ui" / "index.html").read_text(encoding="utf-8")
    assert "{{version}}" in text, "index.html 里没有版本占位符"
    assert VERSION_CELL.search(text).group(1) == "{{version}}", \
        "关于页那一格写死了一个数字（应写 {{version}}，由内核发出去前替换）"


# ---------------------------------------------------------------- 3 不许有第二份真值


def test_no_second_product_version_literal_in_product_code():
    """产品代码里除 `__init__.py` 外不许出现产品版本字面量。

    这条不是洁癖：四处各写一个数字时，「改了一处忘了另一处」就只能靠人眼发现；
    而版本号恰恰是只在发版那天动一次、最容易被忘掉的那一类改动。
    """
    version_text = juejinshu.__version__
    offenders: list[str] = []
    for path in sorted(PKG.rglob("*")):
        if not path.is_file() or path.suffix not in (".py", ".js", ".html"):
            continue
        if path == PKG / "__init__.py":      # 唯一真值在这里
            continue
        if version_text in path.read_text(encoding="utf-8"):
            offenders.append(str(path.relative_to(ROOT)))
    assert not offenders, (
        "产品代码里出现第二份产品版本字面量 %r（应只经 juejinshu.version()）：%s"
        % (version_text, "、".join(offenders)))
