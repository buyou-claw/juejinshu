# -*- coding: utf-8 -*-
"""票 01 · 真窗口门：首页参数卡（11 项直接可改、改了就记住、旧的 chip 真的没了）。

宿主是 `analysis/uiapp.py`（起 `python -m juejinshu serve`、开 headless Edge、按 `data-id`
点、按 `data-test` 读），与 `test_settings_ui.py` 同一条接缝。只断言**用户能看见的结果**：

1. 11 个 `train.field.*` 一次全部可见（没点过任何东西就能查到）；
2. 点一个开关 → 快照变 → **刷新页面**后仍是新值（写的是 `cache/config.json`）；
3. DOM 里再没有 `train.chip*` / `train.advanced` / `train.span.313` / `#chip-panel`；
4. 每项的解释逐字等于 `docs/02` §3 那张表（期望值从文档解析，不从实现反推）；
5. 跨度的 300 / 500 生效，299 / 501 被拒并给出说明范围的中文提示；
6. 首页与设置页显示同一份数据；
7. 存档行整行 → `review.open`（此刻内核回 NOT_IMPLEMENTED，属预期）；行尾「详情」开抽屉，
   点它不会顺带发一次 `review.open`。

不断言 CSS 类名、不靠坐标。
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

import pytest

from analysis import uiapp

ROOT = Path(__file__).resolve().parents[2]
DOC02 = ROOT / "docs" / "02-界面规格.md"

FIELD_IDS = ("train.field.initial_cash", "train.field.span_days", "train.field.allow_short",
             "train.field.hide_date", "train.field.hide_name", "train.field.random_stock",
             "train.field.fee_rate", "train.field.allow_t0", "train.field.price_limit",
             "train.field.pool_filter", "train.field.set_stop_on_buy")


# ---------------------------------------------------------------- 夹具 / 小工具


def _fake_resource_lib(base: Path) -> Path:
    """最小可用资源库：`ready` 的唯一判据是存在 coverage.db（`data/resource.py`）。"""
    lib = base / "resource_lib"
    lib.mkdir(parents=True, exist_ok=True)
    (lib / "coverage.db").write_bytes(b"\0" * 4096)
    return lib


def _reload(app: uiapp.App) -> None:
    """刷新页面（= 用户按 F5）：localStorage 还在，但内存里的界面状态全丢。"""
    app.cdp.navigate(app.url)
    app.wait_for("train.start", timeout=15)


def _visible(app: uiapp.App, data_id: str) -> bool:
    return bool(app.eval_js(
        "(() => { const el = document.querySelector('[data-id=\"%s\"]');"
        " if (!el) return false;"
        " if (el.hidden) return false;"
        " const r = el.getBoundingClientRect();"
        " return r.width > 0 && r.height > 0; })()" % data_id))


def _count(app: uiapp.App, selector: str) -> int:
    return int(app.eval_js("document.querySelectorAll(%s).length" % json.dumps(selector)))


def _set_input(app: uiapp.App, data_id: str, value: str) -> None:
    """模拟用户改一格再松手：`input` + `change`（app.js 在 change 上提交命令）。"""
    app.eval_js(
        """(()=>{const el=document.querySelector('[data-id="%s"]');
        el.value=%s;
        el.dispatchEvent(new Event('input',{bubbles:true}));
        el.dispatchEvent(new Event('change',{bubbles:true}));
        return el.value;})()""" % (data_id, json.dumps(value)))


def _snapshot_settings(app: uiapp.App) -> dict:
    return app.snapshot()["settings"]


def _snapshot_start(app: uiapp.App) -> dict:
    return app.snapshot()["start"]


def _toast_text(app: uiapp.App) -> str:
    return str(app.eval_js(
        "document.querySelector('[data-test=\"toast.text\"]').textContent || ''"))


def _toast_visible(app: uiapp.App) -> bool:
    return bool(app.eval_js("document.querySelector('[data-id=\"app.toast\"]').hidden === false"))


def _sent(app: uiapp.App) -> list[dict]:
    return list(app.eval_js("(JJS.state.sent || []).slice(-20)") or [])


def doc02_explanations() -> list[tuple[str, str]]:
    """`docs/02` §3 的参数表 → [(参数, 一句解释)]（逐字，去掉首尾空白）。"""
    text = DOC02.read_text(encoding="utf-8")
    head = text.index("| 参数 | 控件 | 一句解释（就印在标签下面） |")
    body = text[head:].split("\n\n", 1)[0]
    rows = []
    for line in body.splitlines():
        if not line.startswith("|"):
            continue
        cells = [cell.strip() for cell in line.strip().strip("|").split("|")]
        if len(cells) != 3 or cells[0] in ("参数", "---"):
            continue
        rows.append((cells[0], cells[2]))
    return rows


@pytest.fixture()
def app(tmp_path):
    base = tmp_path
    lib = _fake_resource_lib(base)
    with uiapp.App(root=base / "run", resource_lib=lib, window_size=(1440, 980)) as instance:
        instance.wait_for("train.start", timeout=20)
        yield instance


# ---------------------------------------------------------------- 1 一次全部可见


def test_all_eleven_fields_are_visible_before_any_click(app):
    """打开首页就都在：11 个 `train.field.*`，一个不少、一个不多、全都看得见。"""
    if not app.wait_until(
            lambda: _count(app, '[data-id^="train.field."]') == 11, timeout=10):
        have = app.eval_js(
            "Array.from(document.querySelectorAll('[data-id^=\"train.field.\"]'))"
            ".map(function (el) { return el.getAttribute('data-id'); })")
        raise AssertionError("首页参数卡不是 11 项：%r" % (have,))
    hidden = [data_id for data_id in FIELD_IDS if not _visible(app, data_id)]
    assert not hidden, "这些参数没露出来（要展开才看得见？）：%r" % (hidden,)
    assert _count(app, '[data-id^="train.field."]') == 11


def test_card_has_the_two_sections_and_the_title(app):
    """标题「这一局怎么练」，两段小标题「常用」「规则」（`docs/02` §3）。"""
    text = app.eval_js("document.querySelector('.param-card').innerText")
    assert "这一局怎么练" in text, text[:200]
    for head in ("常用", "规则"):
        assert head in text, "参数卡缺小标题：%s" % head


# ---------------------------------------------------------------- 2 改了就记住


def test_toggle_changes_snapshot_and_survives_a_page_reload(app):
    """点「允许做空」→ 快照变 true → 刷新页面后仍是 true（写的是盘上的 config.json）。"""
    assert _snapshot_settings(app)["allow_short"] is False
    app.click("train.field.allow_short")
    assert app.wait_until(
        lambda: _snapshot_settings(app)["allow_short"] is True, timeout=10
    ), "点 train.field.allow_short 后快照没变成 true"
    # 4 Hz 重绘：快照先变、下一拍才画到控件上，所以这里等「画上去」而不是立刻读
    assert app.wait_until(
        lambda: app.attr("train.field.allow_short", "aria-pressed") == "true", timeout=10
    ), "开关没画成开（aria-pressed 仍 %r）" % app.attr("train.field.allow_short", "aria-pressed")

    _reload(app)
    assert app.wait_until(
        lambda: _snapshot_settings(app)["allow_short"] is True, timeout=10
    ), "刷新后「允许做空」丢了"
    assert app.wait_until(
        lambda: app.attr("train.field.allow_short", "aria-pressed") == "true", timeout=10
    ), "刷新后开关画回去的还是旧值"
    assert _snapshot_start(app)["allow_short"] is True


def test_each_control_kind_lands_in_the_same_settings_as_the_settings_page(app):
    """初始资金三档 / 费率数字框 / 选股池：改一个，设置页显示同一个值（同一份数据）。"""
    app.click("train.cash.500000")
    assert app.wait_until(
        lambda: _snapshot_settings(app)["initial_cash"] == 500000.0, timeout=10
    ), "点 50 万那一档没落到内核"

    _set_input(app, "train.field.fee_rate", "0.002")
    assert app.wait_until(
        lambda: _snapshot_settings(app)["fee_rate"] == 0.002, timeout=10
    ), "改费率没落到内核"

    app.click("train.field.pool_filter")
    assert app.wait_until(
        lambda: _snapshot_settings(app)["pool_filter"] == "all", timeout=10
    ), "点选股池没切到「全部」"

    app.click("nav.settings")
    assert app.wait_until(
        lambda: app.eval_js("document.body.dataset.screen") == "settings", timeout=10)
    app.eval_js("JJS.selectTab && JJS.selectTab('training')")
    shown = app.eval_js(
        """(()=>{const q=function(n){const el=document.querySelector(
        '[data-id="settings.field.' + n + '"]');
        return el ? (el.value !== undefined && el.value !== null && el.value !== ''
          ? el.value : el.textContent.trim()) : null;};
        return {cash:q('initial_cash'), fee:q('fee_rate'), pool:q('pool_filter')};})()""")
    assert str(shown["cash"]) == "500000", "设置页的初始资金没跟着变：%r" % (shown,)
    assert str(shown["fee"]) == "0.002", "设置页的费率没跟着变：%r" % (shown,)
    assert shown["pool"] == "全部", "设置页的选股池没跟着变：%r" % (shown,)


def test_a_rejected_value_shows_the_kernel_reason_and_paints_back(app):
    """坏值 → 内核的中文原因弹出来 + 控件画回快照值（不静默、也不假装改成功）。"""
    before = _snapshot_settings(app)["fee_rate"]
    _set_input(app, "train.field.fee_rate", "9")
    assert app.wait_until(lambda: _toast_visible(app), timeout=10), "坏值没弹提示（静默失败）"
    text = _toast_text(app)
    assert "交易费率" in text, "提示里没说是哪一项：%r" % text
    assert "0" in text, "提示里没写范围：%r" % text
    assert _snapshot_settings(app)["fee_rate"] == before
    assert app.wait_until(
        lambda: str(app.value("train.field.fee_rate")) == str(before), timeout=10
    ), "控件没画回快照值（还停在 9 上）"


# ---------------------------------------------------------------- 3 旧的都没了


def test_chips_advanced_panel_and_span_313_are_gone_from_the_dom(app):
    """`train.chip*` / `train.advanced` / `train.span.313` / 两个面板节点都不在 DOM 里。"""
    for selector in ('[data-id^="train.chip"]', '[data-id="train.advanced"]',
                     '[data-id="train.span.313"]', '[data-id^="train.toggle"]',
                     '#chip-panel', '#advanced-panel'):
        assert _count(app, selector) == 0, "%s 还在 DOM 里" % selector
    body = app.body_text()
    for gone in ("高级设置", "保留画线"):
        assert gone not in body, "首页正文里还有「%s」" % gone


def test_settings_page_no_longer_offers_keep_lines(app):
    """设置页的训练段里也没有「保留画线」（它是 v0.1 删掉的参数）。"""
    app.click("nav.settings")
    assert app.wait_until(
        lambda: app.eval_js("document.body.dataset.screen") == "settings", timeout=10)
    app.eval_js("JJS.selectTab && JJS.selectTab('training')")
    pane = app.eval_js("document.querySelector('[data-pane=\"training\"]').innerText")
    assert "保留画线" not in pane, pane
    assert _count(app, '[data-id="settings.field.keep_lines"]') == 0


# ---------------------------------------------------------------- 4 解释文案逐字


def test_every_explanation_is_verbatim_from_docs02(app):
    """11 条解释与 `docs/02` §3 的表格逐字相等（不是「意思差不多」）。"""
    rows = doc02_explanations()
    if len(rows) != 11:
        raise AssertionError("docs/02 §3 的参数表解析出 %d 行（期望 11）：%r" % (len(rows), rows))
    body = app.body_text()
    missing = [desc for _label, desc in rows if desc not in body]
    assert not missing, "这些解释文案与 docs/02 §3 不一致（或被截断/改写）：%r" % (missing,)


# ---------------------------------------------------------------- 5 跨度的三档


def test_span_custom_accepts_300_and_500_and_rejects_299_and_501(app):
    """自定义 300–500：300 与 500 生效；299 / 501 被拒并说明范围。"""
    app.click("train.span.custom")
    for value in (300, 500):
        _set_input(app, "train.span.input", str(value))
        assert app.wait_until(
            lambda v=value: _snapshot_start(app)["span_days"] == v, timeout=10
        ), "自定义跨度 %d 没生效：%r" % (value, _snapshot_start(app)["span_days"])

    for value in (299, 501):
        _set_input(app, "train.span.input", str(value))
        assert app.wait_until(lambda: _toast_visible(app), timeout=10), "%d 被静默接受了" % value
        text = _toast_text(app)
        assert "300" in text and "500" in text, "%d 的提示没写范围：%r" % (value, text)
        assert _snapshot_start(app)["span_days"] == 500, "%d 竟然生效了" % value
        app.eval_js("document.querySelector('[data-id=\"app.toast\"]').hidden = true")


def test_span_unlimited_sends_zero_and_313_sends_313(app):
    """「不限」发 0；点回 313 那一段发 313（内核取值范围仍是 v1 的 -100000..5000）。"""
    app.click("train.span.unlimited")
    assert app.wait_until(
        lambda: _snapshot_start(app)["span_days"] == 0, timeout=10
    ), "「不限」没有发 0"
    app.click("train.field.span_days")
    assert app.wait_until(
        lambda: _snapshot_start(app)["span_days"] == 313, timeout=10
    ), "点 313 那一段没发 313"


# ---------------------------------------------------------------- 6 存档行


def _seed_one_archive(root: Path) -> None:
    """在 `JJS_ROOT` 下造一条真存档（用真域代码 + 假资源库，不起第二个内核）。"""
    from analysis.tests import archive_lab as lab
    from juejinshu.kernel import bridge

    root.mkdir(parents=True, exist_ok=True)
    ctx = lab.make_ctx(root)
    lab.start_session(ctx)
    lab.advance(ctx, 2)
    bridge.dispatch(ctx, "archive.save", {})


def test_archive_row_opens_review_and_detail_opens_the_drawer(tmp_path):
    """行尾「详情」只开抽屉（不重复发 `review.open`）；整行点击 = 复盘。

    顺序是「先详情、再整行」：进了复盘就换屏了，首页的控件不该再去点。
    """
    base = tmp_path
    run = base / "run"
    lib = _fake_resource_lib(base)
    _seed_one_archive(run)

    with uiapp.App(root=run, resource_lib=lib, window_size=(1440, 980)) as app:
        app.wait_for("train.start", timeout=20)
        assert app.wait_until(
            lambda: _count(app, '[data-id="home.archive.row"]') == 1, timeout=15
        ), "存档行没渲染出来（home.archives 空？）"

        # 1) 行尾「详情」：开 11 列抽屉，**不**顺手发 review.open
        app.click("home.archive.detail")
        assert app.wait_until(
            lambda: app.eval_js("document.getElementById('archive-drawer').hidden === false"),
            timeout=10,
        ), "点「详情」没打开 11 列抽屉"
        assert app.eval_js(
            "document.querySelectorAll('#dd-columns-body tr').length") >= 1, "抽屉里没有 11 列的值"
        assert not [i for i in _sent(app) if i.get("cmd") == "review.open"], (
            "点「详情」顺手发了 review.open（整行被一起触发了）：%r" % (_sent(app),))
        app.click("archive.close")
        assert app.wait_until(
            lambda: app.eval_js("document.getElementById('archive-drawer').hidden === true"),
            timeout=10)

        # 2) 整行：发 review.open；命令落地了就进复盘，没落地就要有明确的错误码
        app.click("home.archive.row")
        assert app.wait_until(
            lambda: any(item.get("cmd") == "review.open" for item in _sent(app)), timeout=10
        ), "整行点击没发 review.open：%r" % (_sent(app),)
        hit = [item for item in _sent(app) if item.get("cmd") == "review.open"][-1]
        if hit.get("ok"):
            assert app.wait_until(
                lambda: app.snapshot()["phase"] == "reviewing", timeout=15
            ), "review.open 成功了却没进复盘（phase=%r）" % app.snapshot()["phase"]
            assert "review.open" in [s.get("cmd") for s in _sent(app)]
        else:
            # 票 02 落地之前：内核没有这条命令（`bridge` 回 UNKNOWN_CMD）或挂了桩（NOT_IMPLEMENTED）
            assert hit.get("code") in ("NOT_IMPLEMENTED", "UNKNOWN_CMD"), (
                "review.open 还没实现时应当明确报错，实际回了 %r" % hit.get("code"))


if __name__ == "__main__":  # pragma: no cover
    sys.stdout.reconfigure(encoding="utf-8")
    raise SystemExit(pytest.main([__file__, "-q"]))
