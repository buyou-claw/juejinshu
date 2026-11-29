# -*- coding: utf-8 -*-
"""票 03 · 全量包服务整个产品：8 周期 / 分钟覆盖 / 池子同口径 / `minute_pack`。

判据（票面 7 条 + `adr/0017` §1.2）：

1. **8 个周期在包上都成立且与目录逐根相等**（`5m/15m/30m/60m/120m/1d/1w/1M`）。
   聚合只有一份实现（`periods.aggregate_bars`），包里没有第二份 —— 判据就是「同一份
   数据、两种读法给出同一串 `Bar`」：先整表 `==`，不等时逐根比「目录值投影到 f32」
   （`adr/0017` §1.2：包记录是 `>f`；被 `_scale_minutes` 折算过的票在目录那侧是双精度乘积）。
2. **分钟覆盖如实报**：包里每只票 `minute_range()` 与目录同值；包里没有这只票 → `None`；
   缺口提示该出现时出现、不该出现时不出（判据仍是 provider 里那条 `_minute_coverage`）。
3. **训练池同口径**：`pool.build_pool(FilePack.catalog)` 与 `pool.build_pool(lib)` 名单相同
   （同票数、同 `excluded` 分类与原因）；**代码一行不改**，改了就说明契约漏了口子。
4. **快照 `minute_pack` 从包自己说的覆盖算**：长包 `full`、`--since` 那种短包 `near10y`、
   没有包仍是 `none`；设置页那一行（`settings.minute_pack`）跟着走。
5. 边界区间（只给起点 / 只给终点 / 越界）在包上与目录一致。

真库只用在 `requires_lib` 的那几条（拿真库自己的票与覆盖当对照）；结构性判据
（池子四类原因、`near10y`、缺口提示的两个方向）用合成资源库，不碰 7 GB。

等价判据的实现在 `test_pack_file._same_bars`（票 02 的用例）里 —— 同一份口径只写一次。
"""
from __future__ import annotations

from pathlib import Path

import pytest

from juejinshu.core import paths
from juejinshu.core.errors import KernelError
from juejinshu.data import filepack, resource
from juejinshu.data.pack import Bar
from juejinshu.domain import periods, pool
from juejinshu.kernel import api, bridge
from juejinshu.kernel.providers import home

from sample_bars import _minutes_of_session, daily
from test_pack_file import _same_bars
from v1_golden import LIB_PATH, requires_lib

pytestmark = pytest.mark.domain

#: 真库那一组的票：长史完整（5490 个交易日）、短史完整、分钟止于 2001（缺口票）。
#: 三只票覆盖「覆盖得住 / 覆盖不住 / 只到 2001」三种形态，8 周期都要在它们身上成立。
REAL_CODES = ("sh600004", "sh600025", "sh600000")
#: 真库里没打进包的票（目录报得出覆盖、包必须报 `None`）
REAL_ABSENT = "sh600519"
#: 真库分钟止于 2001 的那只票的覆盖（`docs/04` §10 的「一次性断代」那批）
REAL_GAP_SPAN = (20000104, 20011231)


# ---------------------------------------------------------------- 合成资源库

def _minutes(bars: list[Bar], every: int = 1) -> list[Bar]:
    """每个交易日 48 根 5 分钟（`_minutes_of_session(48)`），收盘对齐当日日线收盘。"""
    times = _minutes_of_session(48)
    out: list[Bar] = []
    for bar in bars[::every]:
        prev = bar.open
        for index, time in enumerate(times):
            close = bar.close if index == len(times) - 1 else round(
                prev + (bar.close - prev) * 0.1, 4)
            out.append(Bar(bar.date, time, prev, max(prev, close) + 0.01,
                           min(prev, close) - 0.01, close, 1000.0, prev, 1))
            prev = close
    return out


def _dash(date: int) -> str:
    text = str(int(date))
    return f"{text[:4]}-{text[4:6]}-{text[6:]}"


def _date(value) -> int | None:
    if value is None:
        return None
    return int(str(value).replace("-", ""))


class FakeLib:
    """鸭子类型的资源库：`stocks` / `calendar_values` / `daily_bars` / `minute_bars` /
    `minute_ranges` / `daily_ranges` / `trade_day_last` / `summary`。

    与 `test_pack_file.FakeLib` 的差别：这里按「一票一表」给数据，好让训练池的四类排除
    原因各有票可用；也给 `summary()` —— `ResourceProbe` 会问它（包那侧是
    `PackCatalog.summary()`，两者要能对上）。
    """

    def __init__(self, daily: dict[str, list[Bar]], minute: dict[str, list[Bar]],
                 stocks: list[dict[str, str]], calendar: list[int] | None = None) -> None:
        self._daily = {code: list(bars) for code, bars in daily.items()}
        self._minute = {code: list(bars) for code, bars in minute.items()}
        self._stocks = [dict(row) for row in stocks]
        days = {int(bar.date) for bars in self._daily.values() for bar in bars}
        self._calendar = sorted(days if calendar is None else calendar)
        self.path = Path("fake-resource-lib")

    # -- 位置与元数据 ------------------------------------------------
    @property
    def ready(self) -> bool:
        return True

    def stocks(self) -> list[dict[str, str]]:
        return [dict(row) for row in self._stocks]

    def calendar_values(self) -> list[int]:
        return list(self._calendar)

    def summary(self) -> dict:
        minutes = [bar.date for bars in self._minute.values() for bar in bars]
        dailies = [bar.date for bars in self._daily.values() for bar in bars]
        return {
            "symbols": len(self._stocks),
            "daily_start": _dash(min(dailies)) if dailies else None,
            "daily_end": _dash(max(dailies)) if dailies else None,
            "minute_start": _dash(min(minutes)) if minutes else None,
            "minute_end": _dash(max(minutes)) if minutes else None,
            "resource_path": str(self.path),
            "bytes": 0,
        }

    # -- 取数 ---------------------------------------------------------
    def daily_bars(self, code: str) -> list[Bar]:
        return list(self._daily.get(code, ()))

    def minute_bars(self, code: str, day=None, start=None, end=None) -> list[Bar]:
        if day is not None:
            lo = hi = _date(day)
        else:
            lo, hi = _date(start), _date(end)
        return [bar for bar in self._minute.get(code, ())
                if (lo is None or bar.date >= lo) and (hi is None or bar.date <= hi)]

    def minute_ranges(self) -> dict[str, tuple[int, int]]:
        return {code: (bars[0].date, bars[-1].date)
                for code, bars in self._minute.items() if bars}

    def daily_ranges(self) -> dict[str, tuple[int, int]]:
        return {code: (bars[0].date, bars[-1].date)
                for code, bars in self._daily.items() if bars}

    def trade_day_last(self) -> int | None:
        return self._calendar[-1] if self._calendar else None


def _bars(days: list[int], first_close: float = 10.0) -> list[Bar]:
    """`days` 上的日线：每天收在一条缓升的斜线上（数值不重要，两种读法吃同一份）。"""
    return [Bar(day, 0, first_close + index * 0.01, first_close + index * 0.01 + 0.05,
                first_close + index * 0.01 - 0.05, first_close + index * 0.01 + 0.02,
                1000.0 + index, first_close + index * 0.01 - 0.02)
            for index, day in enumerate(days)]


def _pool_lib() -> FakeLib:
    """训练池四类原因各一只票 + 一只入池票（`adr/0013` 的两个叠加口径）。

    * `sh600000` 分钟到最新交易日 → 入池；
    * `sh600004` 分钟断在 2023-01-04 → `minute_truncated`；
    * `sz000002` 分钟止于 2001 → `minute_ends_2001`；
    * `sh510050` 是 ETF（代码段 51）→ `pool_filter_market`；
    * `sh600009` 压根没有分钟表 → `minute_missing`。
    """
    days = [bar.date for bar in daily(40, first=20230102)]
    daily_bars = {code: _bars(days) for code in
                  ("sh600000", "sh600004", "sz000002", "sh510050", "sh600009")}
    minute = {
        "sh600000": _minutes(daily_bars["sh600000"]),
        "sh600004": _minutes(daily_bars["sh600004"][:3]),          # 断在第三个交易日
        "sz000002": [Bar(20011231, 935, 5.0, 5.1, 4.9, 5.0, 100.0, 5.0, 1)],
        "sh510050": _minutes(daily_bars["sh510050"]),
    }
    stocks = [{"code": code, "name": f"测试{code[2:]}", "market": code[:2]}
              for code in sorted(daily_bars)]
    return FakeLib(daily_bars, minute, stocks)


def _wide_lib(minute_from: int | None = None) -> FakeLib:
    """跨 11 年的票：`minute_from` 给下标 → 分钟只从那天起（= `--since` 造出来的短包）。"""
    days = [bar.date for bar in daily(3000, first=20130102)]      # ≈ 2013-01 ~ 2024-12
    code = "sh600000"
    bars = _bars(days)
    minute = _minutes(bars, every=40)                             # 每 40 个交易日取一天
    if minute_from is not None:
        edge = days[minute_from]
        minute = [bar for bar in minute if bar.date >= edge]
    return FakeLib({code: bars}, {code: minute},
                   [{"code": code, "name": "测试600000", "market": "sh"}])


def _gap_lib(covered_days: int | None) -> FakeLib:
    """分钟只覆盖前 `covered_days` 个交易日（`None` = 全覆盖）：缺口提示的两个方向。"""
    code = "sh600000"
    bars = daily(400)
    minute = _minutes(bars if covered_days is None else bars[:covered_days])
    return FakeLib({code: bars}, {code: minute},
                   [{"code": code, "name": "测试600000", "market": "sh"}])


def _build(lib, out: Path, codes=None, **kwargs) -> Path:
    """把资源库（真的或假的）打成包；同一个库反过来包成 `DirectoryPack` 就是对照物。"""
    from tools import pack_build

    wanted = codes or [row["code"] for row in lib.stocks()]
    pack_build.build_pack(lib, wanted, out, **kwargs)
    return out


def _ctx(tmp_path: Path, pack: Path, monkeypatch, name: str = "run"):
    """按 `JJS_PACK` 起一个内核（`format.md` §7 唯一那条缝），等探测线程读完包摘要。"""
    monkeypatch.setenv("JJS_PACK", str(pack))
    context = api.KernelContext(root=tmp_path / name, seed=20260101)
    api.snapshot(context)                       # 起探测线程（`_data_section` 里那次）
    probe = getattr(context, "_jjs_data_probe", None)
    assert probe is not None and probe.wait(20), "包摘要的探测线程没跑完"
    return context


def _start(ctx, code: str = "sh600000", span: int = 120) -> dict:
    """开一局指定票（真代码，双盲关掉日期遮罩 —— 本文件要看的是值，不是遮罩）。"""
    bridge.dispatch(ctx, "train.start",
                    {"symbol": code, "span_days": span, "hide_date": False})
    return api.snapshot(ctx)


# ---------------------------------------------------------------- 1 8 个周期（真库）

@pytest.fixture(scope="module")
def real(tmp_path_factory):
    """真库的三只票打成一个包（模块级）：8 周期 × 3 票共用一份，省掉三遍打包。"""
    if LIB_PATH is None:                                  # pragma: no cover - 无库的机器
        pytest.skip("本机没有行情资源库（跳过实测）")
    lib = resource.ResourceLibrary(LIB_PATH)
    out = tmp_path_factory.mktemp("pack-eight") / "eight.jjspack"
    _build(lib, out, REAL_CODES)
    return lib, out


@requires_lib
@pytest.mark.parametrize("period", periods.PERIODS)
@pytest.mark.parametrize("code", REAL_CODES[1:])
def test_every_period_reads_the_same_from_the_pack(real, code, period):
    """8 个周期逐根相等：包的读法与目录的读法在同一份真数据上给出同一串 `Bar`。"""
    lib, out = real
    packed = periods.wire(filepack.FilePack(out))
    directory = periods.directory_pack(lib)
    got = packed.bars(code, period)
    assert got, f"{code} 的 {period} 在包上一根都没有"
    _same_bars(got, directory.bars(code, period), where=f"{code} {period} 整表")


@requires_lib
@pytest.mark.parametrize("period", ("5m", "1d", "1w", "1M"))
def test_the_long_history_code_matches_on_the_raw_and_daily_periods(real, period):
    """长史票（5490 个交易日）：原始 `5m` 与日线级三个周期同样逐根相等。

    四个分钟聚合不再对它各跑一遍：那 4 次全表聚合要 8 s，而聚合口径本身在
    `test_periods_aggregate.py` 有独立断言，短史票那条走的是同一段代码。
    """
    lib, out = real
    packed = periods.wire(filepack.FilePack(out))
    directory = periods.directory_pack(lib)
    code = REAL_CODES[0]
    _same_bars(packed.bars(code, period), directory.bars(code, period),
               where=f"{code} {period} 整表")


@requires_lib
def test_the_pack_only_aggregates_in_one_place(real):
    """聚合只有一份实现：包实现不给 8 级别（只认 5m / 1d），聚合仍由 `wire()` 注入。"""
    _lib, out = real
    raw = filepack.FilePack(out)
    for period in ("15m", "30m", "60m", "120m", "1w", "1M"):
        with pytest.raises(KernelError) as caught:
            raw.bars(REAL_CODES[0], period, "2020-01-02", "2020-01-03")
        assert caught.value.code == "BAD_REQUEST", period
    wired = periods.wire(filepack.FilePack(out))
    assert wired.bars(REAL_CODES[0], "1M"), "套上 `wire()` 之后 1M 才有读数"


@requires_lib
@pytest.mark.parametrize("period", periods.PERIODS)
def test_boundary_windows_match_for_every_period(real, period):
    """只给起点 / 只给终点 / 越界（早、晚）—— 8 个周期在包上都与目录一致。"""
    lib, out = real
    packed = periods.wire(filepack.FilePack(out))
    directory = periods.directory_pack(lib)
    code = REAL_CODES[2]                                  # 分钟只到 2001 的票：窗口矩阵跑得快
    whole = directory.bars(code, "5m")
    middle = _dash(whole[len(whole) // 2].date)
    windows = {
        "只给起点": (middle, None),
        "只给终点": (None, middle),
        "越界(早)": ("1990-01-01", "1990-12-31"),
        "越界(晚)": ("2099-01-01", "2099-12-31"),
    }
    for label, (start, end) in windows.items():
        _same_bars(packed.bars(code, period, start, end),
                   directory.bars(code, period, start, end),
                   where=f"{code} {period} {label}")


# ---------------------------------------------------------------- 2 分钟覆盖

@requires_lib
def test_minute_range_is_reported_for_every_packed_code(real):
    """包对**每只**票如实报覆盖；包外的票报 `None`（不编区间，`adr/0015`）。"""
    lib, out = real
    packed = filepack.FilePack(out)
    directory = periods.directory_pack(lib)
    spans = lib.minute_ranges()
    for code in REAL_CODES:
        assert packed.minute_range(code) == directory.minute_range(code) == spans[code], code
    assert packed.minute_range("sh600000") == REAL_GAP_SPAN, "只到 2001 也要如实报"
    # 包里没有这只票：目录说得出覆盖，包必须 `None`
    assert directory.minute_range(REAL_ABSENT) is not None
    assert packed.minute_range(REAL_ABSENT) is None
    # 两边都没有的票：都不编
    assert directory.minute_range("sz000000") is None
    assert packed.minute_range("sz000000") is None


@requires_lib
def test_a_gap_note_appears_on_the_pack_when_the_window_is_not_covered(real, tmp_path,
                                                                      monkeypatch):
    """缺口提示的两个方向（判据仍是 provider 里那条 `_minute_coverage`，不新开一跳）。

    窗口取 1000 个交易日：缺口票的分钟只有 475 天（2000-01 ~ 2001-12），任何 1000 天的
    窗口都不可能被覆盖住 → 提示必须出现；完整票的分钟到最新交易日 → 提示必须不出现。
    """
    _lib, out = real                                   # noqa: RUF059 - 只要包
    ctx = _ctx(tmp_path, out, monkeypatch, name="gap-real")
    try:
        assert _start(ctx, "sh600000", span=1000)["chart"]["minute_note"] == \
            "该票分钟数据 2000-01-04 ~ 2001-12-31", "缺口票必须照实说"
        bridge.dispatch(ctx, "train.finish", {"choice": "abandon"})
        assert _start(ctx, "sh600004", span=1000)["chart"]["minute_note"] is None, \
            "覆盖得住就别乱说话"
    finally:
        ctx.state.reset()


def test_gap_note_stays_quiet_when_the_pack_covers_the_window(tmp_path, monkeypatch):
    """合成对照：分钟覆盖整段 → 不出现；只覆盖前 60 天 → 出现（判据与真库同一条）。"""
    complete = _build(_gap_lib(None), tmp_path / "cover.jjspack")
    assert _note(tmp_path, complete, "cover", monkeypatch) is None
    partial = _build(_gap_lib(60), tmp_path / "gap.jjspack")
    note = _note(tmp_path, partial, "gap", monkeypatch)
    assert note is not None and note.startswith("该票分钟数据 "), note


def _note(tmp_path: Path, pack: Path, name: str, monkeypatch) -> str | None:
    """在这个包上开一局（窗口 120 天），回 `chart.minute_note`。"""
    ctx = _ctx(tmp_path, pack, monkeypatch, name=name)
    try:
        return _start(ctx)["chart"]["minute_note"]
    finally:
        ctx.state.reset()


# ---------------------------------------------------------------- 3 训练池同口径

def test_a_pack_and_the_directory_build_the_same_pool(tmp_path):
    """合成对照：四类排除原因各一只票时，包与目录的 `pool.json` 载荷**整字典相等**。"""
    fake = _pool_lib()
    out = _build(fake, tmp_path / "pool.jjspack")
    catalog = filepack.FilePack(out).catalog
    assert pool.build_pool(catalog) == pool.build_pool(fake)
    got = pool.build_pool(catalog)
    assert [row["code"] for row in got["codes"]] == ["sh600000"]
    assert {row["code"]: row["reason"] for row in got["excluded"]} == {
        "sh600004": pool.REASON_TRUNCATED,
        "sz000002": pool.REASON_LEGACY,
        "sh510050": pool.REASON_MARKET,
        "sh600009": pool.REASON_MISSING,
    }
    assert pool.codes(catalog) == pool.codes(fake) == ["sh600000"]


@requires_lib
def test_the_pool_agrees_with_the_directory_on_every_packed_code(real):
    """真库：包对**它自己那几只票**的入池判断与目录逐条一致（名单 + `minute`/`daily` 跨度）。"""
    lib, out = real
    catalog = filepack.FilePack(out).catalog
    from_pack = pool.build_pool(catalog)
    from_dir = pool.build_pool(lib)
    assert from_pack["latest_trade_day"] == from_dir["latest_trade_day"]
    kept = {row["code"]: row for row in from_dir["codes"]}
    excluded = {row["code"]: row["reason"] for row in from_dir["excluded"]}
    assert sorted(row["code"] for row in from_pack["codes"]) == ["sh600004", "sh600025"]
    for row in from_pack["codes"]:
        assert row == kept[row["code"]], row["code"]
    assert from_pack["excluded"] == [{"code": "sh600000", "reason": pool.REASON_LEGACY}]
    assert excluded["sh600000"] == pool.REASON_LEGACY, "目录侧同口径（不是包自己编的）"
    assert len(pool.codes(lib)) > 1000, "真库的池子本来就很大（全量 2,632 只）"


# ---------------------------------------------------------------- 4 minute_pack

def test_pack_catalog_answers_the_two_raw_reads(tmp_path):
    """`PackCatalog.daily_bars` / `minute_bars`（`format.md` §6 的两个方法）与包自己一致。"""
    fake = _pool_lib()
    out = _build(fake, tmp_path / "catalog.jjspack")
    packed = filepack.FilePack(out)
    catalog = packed.catalog
    code = "sh600000"
    assert catalog.daily_bars(code) == packed.bars(code, "1d")
    assert catalog.minute_bars(code, day=20230103) == \
        packed.bars(code, "5m", "2023-01-03", "2023-01-03")
    assert catalog.summary()["symbols"] == len(fake.stocks())


def test_a_long_pack_reports_full_and_points_at_the_pack(tmp_path, monkeypatch):
    """长包（11 年）→ `full`，`path` 指向包；设置页那一行跟着变成「全量」。"""
    out = _build(_wide_lib(), tmp_path / "full.jjspack")
    snap = api.snapshot(_ctx(tmp_path, out, monkeypatch, name="full"))
    data = snap["data"]
    assert (data["source"], data["pack_path"]) == ("pack", str(out))
    pack = data["minute_pack"]
    assert pack["state"] == "full"
    assert pack["path"] == str(out), "报的必须是包自己那个文件"
    assert pack["years"] >= home.FULL_PACK_YEARS
    assert snap["settings"]["minute_pack"] == "全量"
    assert snap["settings"]["minute_pack_view"]["state"] == "full"


def test_a_since_shaped_pack_reports_near10y(tmp_path, monkeypatch):
    """短包（分钟只从 2022 年起，= `--since` 的产物）→ `near10y`（这一档字段的意义）。"""
    out = _build(_wide_lib(minute_from=2600), tmp_path / "since.jjspack")
    snap = api.snapshot(_ctx(tmp_path, out, monkeypatch, name="since"))
    pack = snap["data"]["minute_pack"]
    assert pack["state"] == "near10y"
    assert pack["path"] == str(out)
    assert snap["settings"]["minute_pack"] == "近 10 年"


def test_without_a_pack_the_state_is_still_none(tmp_path, monkeypatch):
    """没有包（也没有资源库）→ 仍是 `none` / `未导入`（旧行为一字不改）。"""
    monkeypatch.delenv("JJS_PACK", raising=False)
    monkeypatch.setattr(paths, "resource_lib_candidates", lambda: ())
    ctx = api.KernelContext(root=tmp_path / "none")
    snap = api.snapshot(ctx)
    assert snap["data"]["source"] == "none"
    assert snap["data"]["minute_pack"] == {"state": "none", "path": None,
                                           "years": home.FULL_PACK_YEARS}
    assert snap["settings"]["minute_pack"] == "未导入"


@requires_lib
def test_a_real_pack_reports_full_from_its_own_header(real, tmp_path, monkeypatch):
    """真库的包：`full` + 年份 = 包文件头那对分钟起止的年份差（不是文件名猜的）。"""
    _lib, out = real
    data = api.snapshot(_ctx(tmp_path, out, monkeypatch, name="real-full"))["data"]
    header = filepack.read_header(out)
    years = int(str(header.last_minute_date)[:4]) - int(str(header.first_minute_date)[:4])
    assert data["minute_pack"] == {"state": "full", "path": str(out),
                                   "years": max(1, years)}
    assert data["symbols"] == len(REAL_CODES)
