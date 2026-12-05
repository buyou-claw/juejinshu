# -*- coding: utf-8 -*-
"""票 12 · 真窗口门：设置真的改了、主题真的记住了（真实内核 + headless Edge）。

宿主是 `analysis/uiapp.py`（起 `python -m juejinshu serve`、开 Edge、按 `data-id` 点、
按 `data-test` 读）。这里只验**用户能看见的结果**：

1. 设置屏三段显示的是内核真值（路径 + 大小 / 包状态 / 存档目录 / 版本）；
2. 改一个训练字段 → 落到 `cache/config.json` → **重起内核**后还是新值；
3. 切主题 + 改强调色 → CSS 变量变 → **重起内核**后 `body[data-theme]` 与变量都还在
   （浏览器的 localStorage 是新的，所以这只能来自内核的 `cache/theme.json`）；
4. 数据包格式不认识 → 明确中文提示（不静默失败）；只验得了文件头时**不许**说「已校验」
   （票 12：`adr/0017` 的两层校验，摘要没验过就不能报验过）；
5. 关于页的 12 组键与版本号来自快照。
"""
from __future__ import annotations

import base64
import json
import re
import struct
import sys
from pathlib import Path

import pytest

import juejinshu
from analysis import uiapp

pytestmark = pytest.mark.ui

ROOT = Path(__file__).resolve().parents[2]
DOC03 = ROOT / "docs" / "03-实现架构与接口契约.md"


def _fake_resource_lib(base: Path) -> Path:
    """最小可用资源库：`ready` 的唯一判据是存在 coverage.db（`data/resource.py`）。"""
    lib = base / "resource_lib"
    lib.mkdir(parents=True, exist_ok=True)
    (lib / "coverage.db").write_bytes(b"\0" * 4096)
    return lib


def _open_settings(app: uiapp.App, tab: str) -> None:
    """点开设置屏并切到 `tab` 段，**两次等待都得成立**才算打开。

    以前这两行 `wait_until` 的返回值是被丢掉的：机器一慢（`--lane full` 前面已经跑过
    1200 多条用例）屏就没打开，接着 `_field_value` 读到空串，红在一条**跟原因无关**的
    断言上（2026-11-28 全量门里就是这么红了一次）。等不到就点名，别让下一个人去猜。
    超时按 `docs/05` §10 的老规矩放宽（等，不是断言放宽）。
    """
    app.click("nav.settings")
    assert app.wait_until(
        lambda: app.eval_js("document.body.dataset.screen") == "settings",
        timeout=15), "设置屏没打开（screen=%r）" % app.eval_js("document.body.dataset.screen")
    app.eval_js("JJS.selectTab && JJS.selectTab('%s')" % tab)
    assert app.wait_until(
        lambda: app.eval_js(
            "(function(){var el=document.querySelector('[data-pane=\"%s\"]');"
            "return !!(el && el.hidden === false);})()" % tab),
        timeout=10), "设置页 %s 没展开" % tab


def _field_text(app: uiapp.App, name: str) -> str:
    return app.eval_js(
        "(document.querySelector('[data-id=\"settings.field.%s\"]') || {}).textContent || ''" % name
    ).strip()


def _field_value(app: uiapp.App, name: str) -> str:
    return str(app.eval_js(
        "(document.querySelector('[data-id=\"settings.field.%s\"]') || {}).value || ''" % name
    ))


def _set_input(app: uiapp.App, data_id: str, value: str) -> None:
    """模拟用户改一格再松手：`input` + `change`（app.js 在 change 上提交命令）。"""
    app.eval_js(
        """(()=>{const el=document.querySelector('[data-id="%s"]');
        el.value=%s;
        el.dispatchEvent(new Event('input',{bubbles:true}));
        el.dispatchEvent(new Event('change',{bubbles:true}));
        return el.value;})()""" % (data_id, json.dumps(value))
    )


def _css_var(app: uiapp.App, name: str) -> str:
    return str(app.eval_js(
        "getComputedStyle(document.body).getPropertyValue('%s')" % name
    )).strip()


# ---------------------------------------------------------------- 设置四段


def test_settings_screen_shows_kernel_values(tmp_path, monkeypatch):
    """三段里的数字必须与快照一致（不是界面自己编的）。"""
    # 本机有真库时 `YF_RESOURCE_LIB` 优先级最高，会盖掉 `uiapp` 传的夹具库
    # （`data/resource.py` 的解析顺序），数据段就显示真库的「全量」而不是夹具的「未导入」。
    monkeypatch.delenv("YF_RESOURCE_LIB", raising=False)
    base = tmp_path
    lib = _fake_resource_lib(base)
    (lib / "minute.bin").write_bytes(b"\0" * 2048)
    with uiapp.App(root=base / "run", resource_lib=lib) as app:
        app.wait_for("train.start", timeout=15)
        snap = app.snapshot()
        settings = snap["settings"]

        _open_settings(app, "training")
        assert _field_value(app, "initial_cash") == "100000"
        assert _field_value(app, "span_days") == "313"
        assert _field_text(app, "allow_short") == "关"

        _open_settings(app, "data")
        # 轮询 4 Hz：等界面这一拍真的拿到带体积的那份快照，再把四个读数**一次**取完
        # （分几次往返会被下一次轮询覆盖，红得毫无道理）。
        assert app.wait_until(
            lambda: bool(app.eval_js("(JJS.state.snap||{}).settings && "
                                     "JJS.state.snap.settings.resource_size")), timeout=8)
        shown = app.eval_js(
            """(()=>{const q=function(n){const el=document.querySelector('[data-id="settings.field.'+n+'"]');
            return el ? el.textContent.trim() : null;};
            return {path:q('resource_path'),records:q('records_dir'),pack:q('minute_pack')};})()"""
        )
        assert settings["resource_path"] in shown["path"], "资源库路径没显示出来：%r" % shown["path"]
        assert settings["resource_size"] in shown["path"], "资源库大小没显示出来：%r" % shown["path"]
        assert shown["records"] == settings["records_dir"]
        assert shown["pack"] == settings["minute_pack"]

        _open_settings(app, "about")
        assert _field_text(app, "version") == snap["version"] == juejinshu.__version__


def test_about_page_has_twelve_key_groups(tmp_path):
    """关于页的键表是 12 组（`docs/03` §6），不是票 02 留下的 10 组。"""
    text = DOC03.read_text(encoding="utf-8")
    m = re.search(r"\*\*12 键 = 12 组\*\*.*?：(.*?)；", text, re.S)
    groups = re.findall(r"`([^`]+)`", m.group(1))
    assert len(groups) == 12

    with uiapp.App(root=tmp_path / "run", resource_lib=_fake_resource_lib(tmp_path)) as app:
        app.wait_for("train.start", timeout=15)
        _open_settings(app, "about")
        shown = app.eval_js(
            "Array.from(document.querySelectorAll('#about-keys [data-keys]'))"
            ".map(function (el) { return el.getAttribute('data-keys'); })"
        )
        assert shown == groups
        body = app.eval_js("document.querySelector('[data-pane=\"about\"]').innerText")
        for word in ("许可", "免责"):
            assert word in body, "关于页缺「%s」" % word


# ------------------------------------------------ 改设置 → 重起内核仍在


def test_change_setting_then_restart_kernel(tmp_path):
    """改训练字段 → `cache/config.json` 变 → 重起内核后仍是新值（票面判据 1）。"""
    base = tmp_path
    lib = _fake_resource_lib(base)
    run = base / "run"
    with uiapp.App(root=run, resource_lib=lib) as app:
        app.wait_for("train.start", timeout=15)
        _open_settings(app, "training")
        _set_input(app, "settings.field.initial_cash", "50000")
        assert app.wait_until(
            lambda: app.snapshot()["settings"]["initial_cash"] == 50000.0, timeout=5
        ), "改初始资金没落到内核"
        assert app.wait_until(
            lambda: app.snapshot()["start"]["cash"] == 50000.0, timeout=5
        ), "开局面板读的 start.cash 没跟着变"
        on_disk = json.loads((run / "config.json").read_text(encoding="utf-8"))
        assert on_disk["initial_cash"] == 50000.0

        # 布尔与枚举各改一次，证明三类控件都通
        app.click("settings.field.allow_short")
        assert app.wait_until(
            lambda: app.snapshot()["settings"]["allow_short"] is True, timeout=5
        ), "开关键没发出去"
        app.click("settings.field.pool_filter")
        assert app.wait_until(
            lambda: app.snapshot()["settings"]["pool_filter"] == "all", timeout=5
        ), "枚举键没发出去"

    # 内核关掉、重起：新的 KernelContext 读同一个 JJS_ROOT
    with uiapp.App(root=run, resource_lib=lib) as again:
        again.wait_for("train.start", timeout=15)
        snap = again.snapshot()
        assert snap["settings"]["initial_cash"] == 50000.0
        assert snap["settings"]["allow_short"] is True
        assert snap["settings"]["pool_filter"] == "all"
        _open_settings(again, "training")
        assert _field_value(again, "initial_cash") == "50000"


# ------------------------------------ 切主题 + 调色 → 重起内核仍在（判据 2）


def test_theme_and_accent_survive_kernel_restart(tmp_path):
    """真窗口：切夜间 + 改强调色 → 关内核 → 重起 → `body[data-theme]` 与 CSS 变量都在。"""
    base = tmp_path
    lib = _fake_resource_lib(base)
    run = base / "run"
    with uiapp.App(root=run, resource_lib=lib) as app:
        app.wait_for("train.start", timeout=15)
        assert app.eval_js("document.body.dataset.theme") == "day"

        app.click("theme.toggle")
        assert app.wait_until(
            lambda: app.eval_js("document.body.dataset.theme") == "night", timeout=5
        )
        assert app.wait_until(
            lambda: app.snapshot()["theme"]["theme"] == "night", timeout=5
        ), "内核没记住主题"

        _open_settings(app, "appearance")
        app.click("theme.tweaks")
        app.eval_js(
            """(()=>{const el=document.querySelector('[data-id="theme.color.accent"]');
            el.value='#22cc88';
            el.dispatchEvent(new Event('input',{bubbles:true}));
            el.dispatchEvent(new Event('change',{bubbles:true}));
            return el.value;})()"""
        )
        assert app.wait_until(
            lambda: app.snapshot()["theme"]["tokens"]["night"]["accent"].lower() == "#22cc88",
            timeout=5,
        ), "强调色没写回内核"
        saved = json.loads((run / "theme.json").read_text(encoding="utf-8"))
        assert saved["theme"] == "night"
        assert saved["night"]["accent"].lower() == "#22cc88"

    with uiapp.App(root=run, resource_lib=lib) as again:
        again.wait_for("train.start", timeout=15)
        # 浏览器 profile 是新的（localStorage 空）：能变回来只可能是内核的 theme.json
        assert again.wait_until(
            lambda: again.eval_js("document.body.dataset.theme") == "night", timeout=8
        ), "重起后主题丢了"
        assert again.wait_until(lambda: _css_var(again, "--accent").lower() == "#22cc88",
                                timeout=8), "重起后强调色丢了（CSS 变量是 %r）" % _css_var(again, "--accent")
        assert json.loads((run / "theme.json").read_text(encoding="utf-8"))["night"]["accent"].lower() \
            == "#22cc88"


def test_theme_import_from_the_window_applies_new_tokens(tmp_path):
    """`theme.import` 走界面这条路：命令 → 校验 → 落盘 → 下一次快照换掉 CSS 变量。"""
    base = tmp_path
    lib = _fake_resource_lib(base)
    theme = json.loads((ROOT / "docs" / "02-界面规格.md").read_text(encoding="utf-8")
                       .split("## 10 `cache/theme.json`")[1].split("```json")[1].split("```")[0])
    theme["day"]["accent"] = "#123abc"

    with uiapp.App(root=base / "run", resource_lib=lib) as app:
        app.wait_for("train.start", timeout=15)
        result = app.eval_js(
            "JJS.send('theme.import', {text: %s}).then(function (d) {"
            " if (d.ok) JJS.acceptKernelTheme(); return d.ok; })" % json.dumps(json.dumps(theme))
        )
        assert result is True
        assert app.wait_until(
            lambda: _css_var(app, "--accent").lower() == "#123abc", timeout=8
        ), "导入的主题没画到界面上"


# ---------------------------------------------------------------- 数据包


def test_unsupported_pack_format_is_explicit_not_silent(tmp_path):
    """不认识的包格式 → 中文提示（含「支持什么」），界面照它弹提示条。

    票 12 起判据从 `filepack` 来（`adr/0017`）：错误码是 `PACK_BAD_MAGIC`，
    提示里写的是真格式名（`JJSPACK1`）。头**对**但只有头（浏览器文件选择器那条路）
    也不许说「已校验」—— 索引与整文件摘要验不了，内核会把这条说清。
    """
    base = tmp_path
    lib = _fake_resource_lib(base)
    with uiapp.App(root=base / "run", resource_lib=lib) as app:
        app.wait_for("train.start", timeout=15)
        bad = base64.b64encode(b"NOTAPACK" + b"\0" * 8).decode("ascii")
        ok = app.eval_js(
            "JJS.send('data.import_pack', {name: 'x.pack', head_b64: %s, bytes: 4096})"
            ".then(function (d) { return d.ok; })" % json.dumps(bad)
        )
        assert ok is False
        assert app.wait_until(
            lambda: app.eval_js(
                "document.querySelector('[data-id=\"app.toast\"]').hidden === false"
            ), timeout=5,
        ), "内核报错但界面没弹提示（静默失败）"
        text = app.text("toast.text")
        assert "JJSPACK1" in text, "提示里没写支持哪种格式：%r" % text

        # 头是对的（160 字节头的前 12 字节 = magic + 版本）→ 仍然不许记「已校验」
        head = b"JJSPACK1" + struct.pack(">I", 1)
        data = app.command("data.import_pack", {"name": "minute-10y.pack",
                                                "head_b64": base64.b64encode(head).decode("ascii"),
                                                "bytes": 8192})
        assert data["ok"] is False
        assert "path" in data["error"]["text"]
        assert data["snapshot"]["settings"]["minute_pack"] == "未导入", (
            "只验了文件头，界面却显示已导入：%r" % data["snapshot"]["settings"]["minute_pack"])


def test_pack_export_is_greyed_out_with_a_reason(tmp_path):
    """导出存档包归票 11：没落地就置灰 + 写明原因（`docs/03` §11）。"""
    with uiapp.App(root=tmp_path / "run", resource_lib=_fake_resource_lib(tmp_path)) as app:
        app.wait_for("train.start", timeout=15)
        cap = app.snapshot()["settings"]["pack_export"]
        _open_settings(app, "data")
        # 4 Hz 轮询：按钮的 disabled 由 `settings.pack_export.available` 画上去，
        # 打开设置页后要等那一帧落地再读（否则读到的是 HTML 里的初始 disabled）。
        assert app.wait_until(
            lambda: app.eval_js(
                "document.querySelector('[data-id=\"settings.data.pack_export\"]').disabled"
            ) is (not cap["available"]),
            timeout=10,
        ), "按钮的可点状态和 settings.pack_export.available 不一致"
        disabled = app.eval_js(
            "document.querySelector('[data-id=\"settings.data.pack_export\"]').disabled")
        assert disabled is (not cap["available"])
        if not cap["available"]:
            title = app.eval_js(
                "document.querySelector('[data-id=\"settings.data.pack_export\"]').title")
            assert title.strip(), "置灰必须给原因"
            assert "11" in title


if __name__ == "__main__":  # pragma: no cover
    sys.stdout.reconfigure(encoding="utf-8")
    raise SystemExit(pytest.main([__file__, "-q"]))
