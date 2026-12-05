"""没有行情数据时的首页（`tablet-p3b` 票 05：首页照常、训练置灰、一行提示）。

## 判据（票面）

* `data.ready === false` 时**首页照常渲染**：参数卡 5 个 chip、最近存档容器、设置入口都在，
  **不出现**「找不到行情资源库」那种错误块（`state.error` 那一层留给「连不上内核」）；
* `train.start` 置灰；置灰原因写在页面上一行固定提示里（不是只有 `title` 悬停提示）；
* 那一句是设备中性的一行中文：`还没有行情数据`（没有环境变量名、没有「资源库」这种开发词）；
* 票 13：那一行下面**有**「装数据」入口（`start.install`）与一句门槛
  （`start.pack_gate`，文字 = 内核 `settings.pack_import.gate.text`：7.4 GB / 约 15 GB
  这一份数字只在内核里写一次，`adr/0022`）；
* 数据就位后（**同一个内核、不重启**）提示与入口一起消失、训练可点，点下去真的开出一局。

## 怎么造「没有数据」

照 `test_data_home_section.py` 的做法：摘掉 `YF_RESOURCE_LIB`（四跳里优先级最高，会盖掉
`uiapp` 传进去的空目录），再把 `JJS_RESOURCE_LIB` 指到一个**空目录**。`coverage.db` 一出现，
`ResourceLibrary.ready` 就翻转（T2 的唯一判据）—— 这就是「数据刚装好」那一刻。

## 为什么自己造一个小库

「数据就位 → 训练可点」要能被**真点击**验到底（点下去开出一局），所以库里得真有日线：
没有资源库的机器上这条也要能跑，就不去碰 7 GB 的真库，用合成的 500 根日线写一份
`YF5M` 载荷（格式照 `docs/04` §10；本文件里的编码器**独立于** `data/resource.py` 的解码器，
写错了 `unpack_lib_bars` 会回空表，症状是开局报「取不到日线」，不会静默变绿）。
"""
from __future__ import annotations

import json
import struct
import zlib

import pytest

from analysis import uiapp

pytestmark = pytest.mark.ui

#: 页面上那一句（`docs/02` §9）：设备中性、PC 与平板同一句。测试里写死，不许被"美化"。
HINT = "还没有行情数据"
#: 小库里的那一只票（`sh600001` 是沪深主板，`pool.is_stock` 认它）
CODE = "sh600001"

#: 一次 `eval_js` 拿全要判断的值（T5：分两次读，中间那次 4 Hz 重绘会把状态换掉）
_PROBE = """(() => {
  const q = (sel) => document.querySelector(sel);
  const vis = (el) => {
    if (!el || el.hidden) return false;
    const r = el.getBoundingClientRect();
    return r.width > 0 && r.height > 0;
  };
  const btn = q('[data-id="train.start"]');
  const hint = q('[data-test="start.hint"]');
  const err = q('[data-id="state.error"]');
  const install = q('[data-id="start.install"]');
  const gate = q('[data-test="start.pack_gate"]');
  const chips = ["cash", "span", "short", "hide", "random"].filter(
    (name) => vis(q('[data-id="train.chip.' + name + '"]'))).length;
  return {
    screen: document.body.dataset.screen || "",
    start_disabled: btn ? !!btn.disabled : null,
    start_title: btn ? (btn.getAttribute("title") || "") : "",
    hint_visible: vis(hint),
    hint_text: hint ? (hint.textContent || "").trim() : null,
    error_visible: !!(err && !err.hidden && vis(err)),
    bar_visible: vis(q(".data-bar")),
    chips: chips,
    settings_entry: vis(q('[data-id="nav.settings"]')),
    archive_slot: !!q('.state-slot[data-slot="archive"]'),
    install_buttons: document.querySelectorAll(
      '[data-test="start.install"], [data-id="start.install"], [data-test="start.install.slot"]'
    ).length,
    install_visible: vis(install),
    install_text: install ? (install.textContent || "").trim() : null,
    gate_visible: vis(gate),
    gate_text: gate ? (gate.textContent || "").trim() : null,
    body: document.body.innerText || ""
  };
})()"""


# ---------------------------------------------------------------- 小库（合成日线）

def _payload(dates: list[int], closes: list[float]) -> bytes:
    """`docs/04` §10 的 YF5M 载荷：头 + 索引 `n×12` + 数据 `n×20` + 扩展 `n×16`（带 pre_close）。

    日线 `flags=1`（涨跌停判据要 `pre_close`）；四价都取收盘价，形态不重要 ——
    这条用例只看「有没有数据 / 能不能开局」，不看 K 线长什么样。
    """
    n = len(dates)
    head = b"YF5M" + struct.pack("<HHI", 1, 1, n)
    index, data, ext = b"", b"", b""
    for i, (date, close) in enumerate(zip(dates, closes)):
        index += struct.pack("<III", date, 0, i * 20)
        data += struct.pack("<5f", close, close, close, close, 1000.0)
        ext += struct.pack("<4f", 0.0, 0.0, close, 0.0)      # turnover/vol_ratio/pre_close/float
    return head + index + data + ext


def _write_lib(lib_dir, bars) -> None:
    """把「数据装好了」这件事写到盘上：`coverage.db` + 清单 + 日线（T2 的四件）。"""
    lib_dir.mkdir(parents=True, exist_ok=True)
    (lib_dir / "coverage.db").write_bytes(b"")             # ready 的唯一判据（空表 = 不做分钟过滤）
    (lib_dir / "stocks.json").write_text(
        json.dumps([{"code": CODE, "name": "测试票", "market": "sh"}], ensure_ascii=False),
        encoding="utf-8")
    (lib_dir / "calendar.json").write_text(
        json.dumps([bar.date for bar in bars]), encoding="utf-8")
    daily = lib_dir / "daily"
    daily.mkdir(exist_ok=True)
    (daily / f"{CODE}.bin.z").write_bytes(zlib.compress(
        _payload([bar.date for bar in bars], [bar.close for bar in bars])))


# ---------------------------------------------------------------- 用例

def test_no_data_keeps_home_and_lifts_the_hint_when_data_lands(tmp_path, monkeypatch):
    """无数据 → 首页照常 + 一行提示 + 置灰；数据就位（不重启）→ 提示消失、训练可点、真的开局。"""
    from sample_bars import daily

    # `YF_RESOURCE_LIB` 优先级最高，会盖掉 uiapp 传的空目录 —— 本机有真库时先摘掉
    monkeypatch.delenv("YF_RESOURCE_LIB", raising=False)
    monkeypatch.delenv("JJS_RESOURCE_LIB", raising=False)
    lib_dir = tmp_path / "lib"
    lib_dir.mkdir()                                        # 目录在、数据没装
    bars = daily(500)                                      # 跨度 313 + WARMUP 121 都装得下

    with uiapp.App(root=tmp_path / "run", resource_lib=lib_dir,
                   window_size=(1440, 900)) as app:
        app.wait_for("train.start", timeout=20)
        empty = app.expect(
            lambda: app.eval_js(_PROBE),
            lambda got: bool(got) and got["start_disabled"] is True and got["hint_visible"],
            timeout=20, what="无数据时首页（置灰 + 提示行）")

        # ① 首页照常渲染：参数卡、存档列表、设置入口都在
        assert empty["screen"] == "home"
        assert empty["chips"] == 5, "参数卡 5 个 chip 少了一个：%r" % (empty["chips"],)
        assert empty["archive_slot"] is True
        assert empty["settings_entry"] is True
        assert "还没有训练记录，开始第一局" in empty["body"]
        # 统计位是真值（此刻 0 局），不是空壳
        assert "0 局" in empty["body"]

        # ② 不出现「找不到资源库」那种错误块，也不出现开发话
        assert empty["error_visible"] is False, "无数据不该摆错误块"
        assert "找不到行情资源库" not in empty["body"]
        assert "YF_RESOURCE_LIB" not in empty["body"]
        assert "资源库" not in empty["body"], "界面上不许出现「资源库」这种开发词"

        # ③ 一行固定提示，就是那一句；按钮的悬停提示也是同一句（不再只有 title）
        assert empty["hint_text"] == HINT
        assert empty["start_title"] == HINT, "置灰原因只在 title 里不够：%r" % (empty["start_title"],)

        # ④ 装数据入口就在这一行：按钮 + 门槛一句，文字来自内核（`adr/0022`，票 13）
        gate = app.snapshot()["settings"]["pack_import"]["gate"]
        assert empty["install_buttons"] == 1, "空态没有「装数据」入口（首装三步的第二步走不通）"
        assert empty["install_visible"] is True, "入口在 DOM 里但没显示出来"
        assert empty["install_text"] == "装数据"
        assert empty["gate_visible"] is True, "门槛那一句没显示"
        assert empty["gate_text"] == gate["text"], (
            "界面上的门槛不是内核那一句：%r vs %r" % (empty["gate_text"], gate["text"]))
        assert gate["full_text"] in empty["gate_text"] and gate["free_text"] in empty["gate_text"]
        assert "7.4 GB" in empty["gate_text"] and "15 GB" in empty["gate_text"]

        # ④b PC 上没有系统文件选择器：点了要说明走哪条路（不是点了没反应）
        app.click("start.install")
        assert app.wait_until(lambda: "JJS_PACK" in app.text("toast.text"), timeout=8), (
            "PC 上点「装数据」没有任何交代：%r" % (app.text("toast.text"),))

        # ⑤ 数据就位：提示消失、入口一起消失、训练可点（同一个内核，不重启）
        _write_lib(lib_dir, bars)
        ready = app.expect(
            lambda: app.eval_js(_PROBE),
            lambda got: bool(got) and got["start_disabled"] is False
            and got["hint_visible"] is False,
            timeout=30, what="数据就位后的首页（提示消失 + 可点）")
        assert ready["bar_visible"] is True, "有数据时数据条照常报数"
        assert ready["hint_text"] == HINT, "提示行只是藏起来，文案不变"
        assert ready["install_visible"] is False, "有数据了「装数据」入口还在"
        assert ready["gate_visible"] is False, "有数据了门槛那一句还在"

        # ⑥ 真点击：这一局真的开出来（不是「点了没反应」）
        app.click("train.start")
        assert app.wait_until(lambda: app.snapshot()["phase"] == "training", timeout=20), \
            "点下去没开出一局"
        assert app.wait_until(
            lambda: app.eval_js("document.body.dataset.screen") == "live", timeout=10)
