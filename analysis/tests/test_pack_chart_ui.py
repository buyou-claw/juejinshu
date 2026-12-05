# -*- coding: utf-8 -*-
"""票 03 · 界面半边：切 8 个周期后图上读数来自**包**（进 `ui` 车道）。

## 判据

* `data.source == "pack"`：这一局的数据源就是数据包（`adr/0017` §6 的唯一那条缝）；
* 8 个周期按钮（`chart.period.5m` … `chart.period.1M`）真点下去都切得动，`chart.bars` 都有读数；
* **每一根显示出来的数就是包里那根数**：拿包里同一时间戳的 `Bar`（`periods.wire(FilePack)`
  在测试进程里现读）逐字段对照 —— 图上读数只可能来自包，不来自目录。

## 为什么这样造「只可能来自包」

1. `uiapp.App(resource_lib=<空目录>)`：资源库四跳都指向那个没有 `coverage.db` 的空目录；
2. 再把 `YF_RESOURCE_LIB` / `JJS_RESOURCE_LIB` 从环境里摘掉（本机有真库，不摘就说不清）；
3. `JJS_PACK` 指向包。

于是「图上有数」这件事本身就只有一条来源：包。包里那几只票还必须是**训练池里的票**，
所以假资源的分钟必须覆盖到最新交易日（`adr/0013` 的完整性过滤），否则池子是空的、开不了局。

合成数据（`sample_bars`，11 年日线 + 每天 48 根 5 分钟）而不是 7 GB 真库：这条用例判的是「界面读数来自包」，与数据规模无关；
`test_pack_periods.py` 的真库那几条负责「包与目录逐根相等」。
"""
from __future__ import annotations

from pathlib import Path

import pytest

from juejinshu.data import filepack
from juejinshu.data.pack import Bar
from juejinshu.domain import periods

from analysis import uiapp

from sample_bars import _minutes_of_session, daily

pytestmark = pytest.mark.ui

#: 一只票够用：池子里有票就能开局，图上的数一样来自包
CODE = "sh600000"
#: 8 个周期键（`docs/02` 的 `chart.period.<key>`，顺序即票面顺序）
PERIODS = ("5m", "15m", "30m", "60m", "120m", "1d", "1w", "1M")
#: 开局跨度（默认的 313 也装得下；这里取小一点：图上一屏够判「读数来自包」，跑得也快）
SPAN = 120

#: 一次 `eval_js` 拿全（T5：分两次读，中间那次 4 Hz 重绘会把状态换掉）
_PROBE = """(() => {
  const btn = document.querySelector('[data-id="chart.period.%s"]');
  return {found: !!btn, on: btn ? btn.classList.contains("on") : false,
          label: btn ? (btn.textContent || "").trim() : ""};
})()"""


# ---------------------------------------------------------------- 合成资源库 → 包

def _minutes(bars: list[Bar]) -> list[Bar]:
    """每个交易日 48 根 5 分钟，收盘对齐当日日线收盘（`docs/04` §4.1 的桶表）。"""
    times = _minutes_of_session(48)
    out: list[Bar] = []
    for bar in bars:
        prev = bar.open
        for index, time in enumerate(times):
            close = bar.close if index == len(times) - 1 else round(
                prev + (bar.close - prev) * 0.1, 4)
            out.append(Bar(bar.date, time, prev, max(prev, close) + 0.01,
                           min(prev, close) - 0.01, close, 1000.0 + index, prev, 1))
            prev = close
    return out


class FakeLib:
    """打包器只认这几个方法（`stocks / daily_bars / minute_bars / calendar_values` …）。"""

    def __init__(self, days: int = 2700) -> None:
        self.daily = daily(days, first=20130102)      # ≈ 11 年：`minute_pack` 落 `full`
        self.minute = _minutes(self.daily)
        self.path = Path("fake-resource-lib")

    def stocks(self) -> list[dict[str, str]]:
        return [{"code": CODE, "name": "浦发银行", "market": "sh"}]

    def calendar_values(self) -> list[int]:
        return [bar.date for bar in self.daily]

    def daily_bars(self, code: str) -> list[Bar]:
        return list(self.daily) if code == CODE else []

    def minute_bars(self, code: str, day=None, start=None, end=None) -> list[Bar]:
        return list(self.minute) if code == CODE else []

    def minute_ranges(self) -> dict[str, tuple[int, int]]:
        return {CODE: (self.minute[0].date, self.minute[-1].date)}

    def daily_ranges(self) -> dict[str, tuple[int, int]]:
        return {CODE: (self.daily[0].date, self.daily[-1].date)}

    def trade_day_last(self) -> int | None:
        return self.daily[-1].date


@pytest.fixture(scope="module")
def pack_path(tmp_path_factory) -> Path:
    """模块级：打包一次给这一条用例用（包是只读的，多点几次周期不会改它）。"""
    from tools import pack_build

    out = tmp_path_factory.mktemp("pack-ui") / "ui.jjspack"
    pack_build.build_pack(FakeLib(), [CODE], out)
    return out


# ---------------------------------------------------------------- 工具

def _pack_cell(packed, period: str, stamp: str, every: int) -> tuple[float, ...] | None:
    """包里与快照 `t` 同一时间戳那一**列**：按 `every` 根合并（同 `live._merge_cells`）。

    票 19 起 `chart.bars` 是这一帧的**图元**：一列盖 `chart.frame.every` 根真 bar，
    `o` = 组内首开、`h`/`l` = 极值、`c` = 末收、`v` = 求和（`docs/03` §7）。所以对照物
    不能只取「那个时间戳的那一根」—— 得取**这一列覆盖的那几根**再按同一规矩合成
    （分组从末根往前对齐，`every == 1` 时就是那一根本身）。
    票 21 起柱子全精度（`api.slim()` 不再动它），所以这里是**逐位相等**，不带容差。
    """
    date, _, clock = str(stamp).partition(" ")
    day = int(date.replace("-", ""))
    moment = int(clock.replace(":", "")) if clock else 0
    series = list(packed.bars(CODE, period, None, date))
    end = None
    for index, bar in enumerate(series):
        if bar.date == day and bar.time == moment:
            end = index
    if end is None:
        return None
    start = max(0, end - int(every) + 1)
    group = series[start: end + 1]
    if not group:
        return None
    return (float(group[0].open),
            max(float(bar.high) for bar in group),
            min(float(bar.low) for bar in group),
            float(group[-1].close),
            sum(float(bar.volume) for bar in group))


def _start(app: uiapp.App) -> dict:
    """开一局（走命令而不是鼠标：要指定票与跨度；周期切换那一段一律真点击）。"""
    app.command("train.start", {"cash": 100000, "span_days": SPAN, "allow_short": False,
                                "hide_date": False, "hide_name": True,
                                "random_pick": False, "symbol": CODE})
    assert app.wait_until(lambda: app.snapshot()["phase"] == "training", 20), "没开出一局"
    assert app.wait_until(
        lambda: app.eval_js("document.body.dataset.screen") == "live", 10), "没切到实战屏"
    return app.snapshot()


# ---------------------------------------------------------------- 用例

def test_eight_periods_draw_numbers_that_come_from_the_pack(tmp_path, monkeypatch, pack_path):
    """8 个周期各点一次：`chart.period` 到位、图上有数，且末根逐字段等于包里那根。"""
    monkeypatch.delenv("YF_RESOURCE_LIB", raising=False)
    monkeypatch.delenv("JJS_RESOURCE_LIB", raising=False)
    empty_lib = tmp_path / "lib"
    empty_lib.mkdir()                                   # 目录在、一只票都没有（ready=False）
    packed = periods.wire(filepack.FilePack(pack_path))

    with uiapp.App(root=tmp_path / "run", resource_lib=empty_lib, seed=20260101,
                   window_size=(1440, 900), env={"JJS_PACK": str(pack_path)}) as app:
        app.wait_for("train.start", timeout=20)
        ready = app.snapshot()["data"]
        assert ready["source"] == "pack", "这一局的数据源必须是包"
        assert Path(ready["pack_path"]) == pack_path
        assert ready["ready"] is True

        # 设置页「数据」那一段的读数也是包自己说的（`settings.field.minute_pack`；
        # 票 12 起这一行报**导入状态**：内核正在读这只包 → 「已校验 · 包名 · v1 · 体积 · 摘要」，
        # 数字来自包文件头，界面不加一个字）
        header = filepack.read_header(pack_path)
        app.click("nav.settings")
        app.click("settings.tab.data")
        app.expect(lambda: app.text("settings.field.minute_pack"),
                   lambda got: (got.startswith("已校验") and pack_path.name in got
                                and "v%d" % header.format_version in got
                                and header.file_digest.hex()[:8] in got),
                   timeout=10,
                   what="设置页 minute_pack 读数")
        app.click("nav.home")
        assert app.wait_until(
            lambda: app.eval_js("document.body.dataset.screen") == "home", 10), "没回到首页"

        snap = _start(app)
        assert snap["data"]["source"] == "pack"
        for period in PERIODS:
            app.click("chart.period." + period)
            # 界面终态只读一次（`expect` 里是等，不算「读早了」，`docs/05` §6）
            app.expect(lambda: app.eval_js(_PROBE % period),
                       lambda got: bool(got) and got["found"] is True and got["on"] is True,
                       timeout=15, what="%s 按钮选中" % period)
            assert app.wait_until(
                lambda: app.snapshot()["chart"]["period"] == period, 15), \
                "切到 %s 没生效" % period
            chart = app.snapshot()["chart"]
            bars = chart["bars"]
            assert bars, "%s 图上没有读数（包里有数据，说明读数不是从包来的）" % period

            last = bars[-1]
            every = max(1, int(chart["frame"]["every"]))
            want = _pack_cell(packed, period, last["t"], every)
            assert want is not None, "%s 的末根 %r 在包里找不到对应那根" % (period, last["t"])
            assert (last["o"], last["h"], last["l"], last["c"], last["v"]) == want, \
                "%s 的末列与包里那 %d 根合出来的不是同一份数：图上 %r / 包里 %r" % (
                    period, every,
                    (last["o"], last["h"], last["l"], last["c"], last["v"]), want)

        # 每一次切换都还是同一个数据源（没有中途退回目录）
        assert app.snapshot()["data"]["source"] == "pack"
