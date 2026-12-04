"""单文件数据包（`data/filepack.py`）+ 取数口唯一那条缝（`periods.pack_source/open_pack`）。

判据来自 `docs/adr/0017-数据包格式与自足APK口径.md`（格式真值）与票 02 的七条验收项：

* **同一份资源，两种读法逐根相等**：`DirectoryPack` 与 `FilePack` 的 `bars()` 在 `5m`/`1d`
  与四个边界区间（只给起点 / 只给终点 / 都不给 / 越界）上相等（日期 / 时间 / 四价 / 量 /
  昨收 / 交易日）；价格按 **f32** 精度比（记录是 `>f`，`adr/0017` §1.2），缩放过的票才走
  容差那条路；
* `minute_range()` 两种实现同值；**包里没有这只票 → `None`**（不编区间，`adr/0015`）；
* 坏包四类 + 校验和各一条：报明确错误码，**不返回半截数据**；
* 文件头 / 索引：`file_digest` 自校验、`code_count` 与索引条数一致；
* 缝只有一条：`JJS_PACK` 有值就读包（坏包 / 路径不在 → **抛**，不静默回落目录），
  两者都给以包为准；内核侧 `ctx.pack` / `ctx.pack_source` / `ctx.pack_path` 与快照
  `data.source` / `data.pack_path`。

合成夹具（`FakeLib`）覆盖结构性判据，不碰 7 GB 真库；真库只在 `requires_lib` 的等价性
用例里用（照 `analysis/tests/conftest.py` 与既有 `requires_lib` 用法）。
"""
from __future__ import annotations

import struct
from pathlib import Path

import pytest

from juejinshu.core import paths
from juejinshu.core.errors import KernelError
from juejinshu.data import filepack, pack, resource
from juejinshu.data.calendar import to_date
from juejinshu.domain import periods, pool
from tools import pack_build

from v1_golden import LIB_PATH, requires_lib

pytestmark = pytest.mark.domain


# ---------------------------------------------------------------- 合成资源库（不碰真库）

def _dash(date: int) -> str:
    """`20250102` → `"2025-01-02"`（`bars()` 的区间口径）。"""
    text = str(int(date))
    return f"{text[:4]}-{text[4:6]}-{text[6:]}"


def _minutes(day: int, prices) -> list[pack.Bar]:
    """一天 4 根 5 分钟（09:35 起每 5 分钟一根）；`pre_close` 分钟恒 0（`adr/0017` §1.2）。"""
    return [pack.Bar(day, 935 + 5 * index, price, round(price + 0.05, 2),
                     round(price - 0.05, 2), round(price + 0.02, 2), 100.0 + index, 0.0)
            for index, price in enumerate(prices)]


#: 日线：三只票（`sh600004` 只有日线、没有分钟 —— 「包里报不出覆盖」那一条）
DAILY = {
    "sh600000": [pack.Bar(20250102, 0, 10.0, 10.2, 9.9, 10.1, 1000.0, 9.8),
                 pack.Bar(20250103, 0, 10.1, 10.3, 10.0, 10.25, 1200.0, 10.1),
                 pack.Bar(20250106, 0, 10.25, 10.6, 10.2, 10.5, 900.0, 10.25)],
    "sh600004": [pack.Bar(20250102, 0, 5.0, 5.2, 4.9, 5.1, 300.0, 4.95),
                 pack.Bar(20250103, 0, 5.1, 5.3, 5.0, 5.2, 350.0, 5.1)],
    "sz000001": [pack.Bar(20250102, 0, 20.0, 20.4, 19.8, 20.2, 5000.0, 19.9),
                 pack.Bar(20250103, 0, 20.2, 20.5, 20.0, 20.3, 5100.0, 20.2)],
}

#: 5 分钟：两只票、各两天（每天 4 根 —— 配 `chunk_size=2` 就是一个交易日一个 chunk）
MINUTE = {
    "sh600000": (_minutes(20250102, (10.0, 10.05, 10.1, 10.15))
                 + _minutes(20250103, (10.2, 10.25, 10.3, 10.35))),
    "sz000001": _minutes(20250102, (20.0, 20.1, 20.2, 20.3)),
}


class FakeLib:
    """鸭子类型的资源库（`DirectoryPack` 与打包器都只认这几个方法）。"""

    def __init__(self, daily=None, minute=None, calendar=None) -> None:
        self.daily = {code: list(bars) for code, bars in (daily or DAILY).items()}
        self.minute = {code: list(bars) for code, bars in (minute or MINUTE).items()}
        self.path = Path("fake-resource-lib")
        days = {int(bar.date) for bars in self.daily.values() for bar in bars}
        self._calendar = sorted(days) if calendar is None else list(calendar)
        self._stocks = [{"code": code, "name": f"测试{code[2:]}", "market": code[:2]}
                        for code in self.codes()]

    def codes(self) -> list[str]:
        return sorted(set(self.daily) | set(self.minute))

    def stocks(self) -> list[dict[str, str]]:
        return [dict(row) for row in self._stocks]

    def calendar_values(self) -> list[int]:
        return list(self._calendar)

    def daily_bars(self, code: str):
        return list(self.daily.get(code, ()))

    def minute_bars(self, code: str, day=None, start=None, end=None):
        if day is not None:
            lo = hi = to_date(day)
        else:
            lo, hi = to_date(start), to_date(end)
        return [bar for bar in self.minute.get(code, ())
                if (lo is None or bar.date >= lo) and (hi is None or bar.date <= hi)]

    def minute_ranges(self) -> dict[str, tuple[int, int]]:
        return {code: (bars[0].date, bars[-1].date)
                for code, bars in self.minute.items() if bars}

    def daily_ranges(self) -> dict[str, tuple[int, int]]:
        return {code: (bars[0].date, bars[-1].date)
                for code, bars in self.daily.items() if bars}

    def trade_day_last(self):
        return self._calendar[-1] if self._calendar else None

    def meta(self) -> dict[str, str]:
        return {"built_at": "2026-01-01T00:00:00"}


@pytest.fixture()
def fake() -> FakeLib:
    return FakeLib()


@pytest.fixture()
def built(tmp_path: Path, fake: FakeLib) -> Path:
    """按 `chunk_size=2` 打一个包：每只票的每块都是「一个交易日一个 chunk」。"""
    out = tmp_path / "smoke.jjspack"
    pack_build.build_pack(fake, fake.codes(), out, chunk_size=2)
    return out


def _bars(rows) -> list[tuple]:
    """`Bar` → 好打印的元组（失败信息里看得见是哪一根）。"""
    return [(bar.date, bar.time, bar.open, bar.high, bar.low, bar.close,
             bar.volume, bar.pre_close, bar.trading_days) for bar in rows]


def _f32(value: float) -> float:
    """一个浮点投影到 f32（`>f`）—— **包里的位型就是它**（`adr/0017` §1.2）。"""
    return struct.unpack(">f", struct.pack(">f", float(value)))[0]


def _f32_bar(bar) -> pack.Bar:
    """同一根 K 线、**价位**落到 f32（体积原样）：等价性的**精确**对照物（不是容差）。

    票 05 起价位全是复权价（float64 乘积），包只能存 f32，所以要投影；
    但 `volume` **不能**一起投影 —— 聚合根的成交量是若干根的和，和值可能超过 f32 的
    整数表示上限（2^24），投影一次就掉 1（`249 万` 那种周量实测：24877249 → 24877248），
    而两边求和用的都是同几个 f32 值、和本身逐位相同。判据只对价位说「f32 等价」。
    """
    return pack.Bar(bar.date, bar.time,
                    _f32(bar.open), _f32(bar.high), _f32(bar.low), _f32(bar.close),
                    bar.volume, _f32(bar.pre_close), bar.trading_days)


def _same_bars(got, want, where: str = "") -> None:
    """逐根**精确**相等（`adr/0017` §1.2：`同一位型 → 数值逐位相同`，不比容差）。

    先整表比（C 层一次比完；资源库没被折算过的票就走这条，位级相同）；不等时逐根比
    「理想值投影到 f32」—— 仍然只有相等/不相等两种结果，1e-7 的差也判红。
    走到这一步的只有少数被 `_scale_minutes` 折算过的票（目录那侧是双精度乘积，
    包只能存 f32）；真错（错位、漏一截、昨收丢了、多解一个 chunk）在这一步一样红。
    """
    assert len(got) == len(want), f"{where}: 根数 {len(got)} != {len(want)}"
    if list(got) == list(want):
        return
    for mine, theirs in zip(got, want):
        assert mine == theirs or mine == _f32_bar(theirs), \
            f"{where}: 第 {mine.date}/{mine.time} 根不等：包 {tuple(mine)} != 目录 {tuple(theirs)}"


def _corrupt(source: Path, target: Path, mutate) -> Path:
    """把 `source` 的字节改一处写进 `target`（坏包夹具都这么做）。"""
    raw = bytearray(source.read_bytes())
    mutate(raw)
    target.write_bytes(bytes(raw))
    return target


# ---------------------------------------------------------------- 文件头与索引

def test_read_header_reports_what_the_packer_wrote(built: Path):
    """文件头是格式自述：魔数 / 版本 / 票数 / 覆盖区间 / 三段的偏移与长度。"""
    header = filepack.read_header(built)
    assert header.magic == filepack.MAGIC
    assert header.format_version == filepack.FORMAT_VERSION
    assert header.packer_version == filepack.PACKER_VERSION
    assert header.code_count == 3
    assert header.latest_trade_day == 20250106
    assert (header.first_minute_date, header.last_minute_date) == (20250102, 20250103)
    assert (header.first_daily_date, header.last_daily_date) == (20250102, 20250106)
    assert header.calendar_offset == filepack.HEADER_LEN
    assert header.data_offset == header.index_offset + header.index_length
    assert header.file_length == built.stat().st_size
    assert (header.reserved0, header.reserved1, header.reserved2) == (0, 0, 0)


def test_code_count_matches_the_index_records(built: Path):
    """`code_count` 与索引条数一致；记录按代码升序，`minute_complete` 是算好的结果。"""
    header = filepack.read_header(built)
    entries = filepack.read_index(built)
    assert len(entries) == header.code_count == 3
    assert [entry.code for entry in entries] == ["sh600000", "sh600004", "sz000001"]
    assert entries[0].market == "sh" and entries[0].name == "测试600000"
    for entry in entries:
        assert entry.minute_complete == int(entry.minute_last >= header.latest_trade_day)
        assert entry.daily_rows == (3 if entry.code == "sh600000" else 2)
        assert entry.minute_rows == len(MINUTE.get(entry.code, ()))
        assert entry.daily_offset > 0 and entry.daily_length > 0


def test_file_digest_covers_the_whole_file(built: Path):
    """`file_digest` = sha256(整个文件，本字段按 32 个 0x00 参与)；改一个字节就不符。"""
    header = filepack.read_header(built)
    assert header.file_digest == filepack.file_digest(built)
    filepack.FilePack(built).verify()                    # 不抛 = 自校验通过
    broken = _corrupt(built, built.with_name("digest.jjspack"),
                      lambda raw: raw.__setitem__(104, raw[104] ^ 0x01))   # reserved0
    assert filepack.file_digest(broken) != header.file_digest
    with pytest.raises(KernelError) as caught:
        filepack.FilePack(broken).verify()
    assert caught.value.code == "PACK_CHECKSUM_MISMATCH"


# ---------------------------------------------------------------- 读侧等价（合成夹具）

@pytest.mark.parametrize("period", ["5m", "1d"])
@pytest.mark.parametrize("window", [
    (None, None),                                   # 都不给
    ("2025-01-02", None),                           # 只给起点
    (None, "2025-01-02"),                           # 只给终点
    ("2025-01-02", "2025-01-03"),                   # 中间一段（跨两个 chunk）
    ("2025-02-01", None),                           # 越界：起点在数据之后
    (None, "2024-12-31"),                           # 越界：终点在数据之前
])
def test_file_pack_bars_match_the_directory_pack(built, fake, period, window):
    """同一份资源：包的读法与目录的读法逐根相等（`docs/04` §10 的口径一条不少）。"""
    directory = periods.directory_pack(fake)
    packed = periods.wire(filepack.FilePack(built))
    start, end = window
    for code in ("sh600000", "sz000001"):
        _same_bars(packed.bars(code, period, start, end),
                   directory.bars(code, period, start, end),
                   where=f"{code} {period} {window}")


def test_file_pack_only_reads_the_two_raw_periods(built: Path):
    """包只认 `5m` / `1d`；8 级别聚合仍由 `periods.wire()` 注入（包不复制聚合）。"""
    raw = filepack.FilePack(built)
    with pytest.raises(KernelError) as caught:
        raw.bars("sh600000", "15m")
    assert caught.value.code == "BAD_REQUEST"
    wired = periods.wire(filepack.FilePack(built))
    one_day = "2025-01-02"
    assert len(wired.bars("sh600000", "15m", one_day, one_day)) == 2
    # 09:35/09:40/09:45 一个桶，09:50 下一个；两天的桶数各算各的（不跨日）


def test_a_symbol_outside_the_pack_is_empty_and_has_no_coverage(built: Path):
    """不在包里不是坏包：`bars()` 给 `[]`、`minute_range()` 给 `None`（不编区间）。"""
    packed = filepack.FilePack(built)
    assert packed.bars("sh688888", "5m") == []
    assert packed.bars("sh688888", "1d") == []
    assert packed.minute_range("sh688888") is None


def test_minute_range_is_reported_from_the_index(built: Path, fake: FakeLib):
    """`minute_range()` 照索引如实报；只有日线的票报 `None`（`adr/0015`）。"""
    packed = filepack.FilePack(built)
    directory = periods.directory_pack(fake)
    for code in ("sh600000", "sz000001"):
        assert packed.minute_range(code) == directory.minute_range(code) == \
            fake.minute_ranges()[code]
    assert packed.minute_range("sh600004") is None


# ---------------------------------------------------------------- 坏包（五个错误码）

def test_pack_rejects_a_wrong_magic(built: Path):
    """魔数不对：`PACK_BAD_MAGIC`，一个字节都不返回。"""
    bad = _corrupt(built, built.with_name("magic.jjspack"),
                   lambda raw: raw.__setitem__(slice(0, 8), b"BADMAGIC"))
    with pytest.raises(KernelError) as caught:
        filepack.FilePack(bad)
    assert caught.value.code == "PACK_BAD_MAGIC"
    assert "BADMAGIC" in caught.value.text and "JJSPACK1" in caught.value.text


def test_pack_rejects_a_newer_format_version(built: Path):
    """版本只认 `<= FORMAT_VERSION`：高一位就是 `PACK_BAD_VERSION`。"""
    bad = _corrupt(built, built.with_name("version.jjspack"),
                   lambda raw: struct.pack_into(">I", raw, 8,
                                                filepack.FORMAT_VERSION + 1))
    with pytest.raises(KernelError) as caught:
        filepack.FilePack(bad)
    assert caught.value.code == "PACK_BAD_VERSION"
    assert str(filepack.FORMAT_VERSION + 1) in caught.value.text


def test_pack_rejects_a_truncated_file(built: Path):
    """文件比文件头声明的短：`PACK_BLOCK_TRUNCATED`（读第一块之前就报）。"""
    short = built.with_name("short.jjspack")
    short.write_bytes(built.read_bytes()[:-32])
    with pytest.raises(KernelError) as caught:
        filepack.FilePack(short)
    assert caught.value.code == "PACK_BLOCK_TRUNCATED"
    assert "file_length" in caught.value.text or "短" in caught.value.text


def test_pack_rejects_an_out_of_range_index(built: Path):
    """索引越界（`offset + length > file_length`）：`PACK_INDEX_OUT_OF_RANGE`。"""
    header = filepack.read_header(built)

    def mutate(raw: bytearray) -> None:
        struct.pack_into(">Q", raw, 80, len(raw))                        # index_length
        struct.pack_into(">Q", raw, 88, header.index_offset + len(raw))  # data_offset 跟着走

    bad = _corrupt(built, built.with_name("index.jjspack"), mutate)
    with pytest.raises(KernelError) as caught:
        filepack.FilePack(bad)
    assert caught.value.code == "PACK_INDEX_OUT_OF_RANGE"
    assert "证券索引" in caught.value.text                 # 说清是哪一段
    assert str(header.index_offset) in caught.value.text    # 与它的偏移


def test_pack_rejects_a_corrupt_block_checksum(built: Path):
    """块 CRC32 不符：读那一块就 `PACK_CHECKSUM_MISMATCH`，不返回半截数据。"""
    header = filepack.read_header(built)
    entry = {row.code: row for row in filepack.read_index(built)}["sh600000"]
    bad = _corrupt(
        built, built.with_name("crc.jjspack"),
        lambda raw: raw.__setitem__(entry.minute_offset + entry.minute_length - 1,
                                    raw[entry.minute_offset + entry.minute_length - 1] ^ 0xFF))
    packed = filepack.FilePack(bad)
    assert len(packed.bars("sh600000", "1d")) == 3      # 另一块没被动：照旧读得出来
    with pytest.raises(KernelError) as caught:
        packed.bars("sh600000", "5m")                  # 整块先验 CRC：一根都不给
    assert caught.value.code == "PACK_CHECKSUM_MISMATCH"
    assert entry.code in caught.value.text and str(entry.minute_offset) in caught.value.text
    assert filepack.FilePack(bad).header.file_length == header.file_length


# ---------------------------------------------------------------- 取数口：唯一那条缝

def test_pack_source_reads_jjs_pack_first(tmp_path: Path):
    """`JJS_PACK` 有值 → `("pack", 那个路径)`（空白也算没给）。"""
    assert periods.pack_source(env={"JJS_PACK": " D:/tmp/a.jjspack "}) == \
        ("pack", "D:/tmp/a.jjspack")
    assert periods.pack_source(env={"JJS_PACK": "   "})[0] != "pack"


def test_pack_source_falls_back_to_the_directory(tmp_path: Path, monkeypatch):
    """没给 `JJS_PACK` → 走资源库目录（现状不变），返回它的路径。"""
    lib_dir = tmp_path / "lib"
    lib_dir.mkdir()
    (lib_dir / "coverage.db").write_bytes(b"")
    monkeypatch.setenv("YF_RESOURCE_LIB", str(lib_dir))
    monkeypatch.delenv("JJS_PACK", raising=False)
    source, path = periods.pack_source()
    assert source == "directory"
    assert Path(path) == lib_dir


def test_pack_source_without_anything_is_none(monkeypatch):
    """两者都没有 → `("none", None)`（不是抛，界面据此说「还没有行情数据」）。"""
    monkeypatch.setattr(paths, "resource_lib_candidates", lambda: ())
    assert periods.pack_source(env={}) == ("none", None)


def test_open_pack_reads_the_pack_and_wins_over_the_directory(built: Path, tmp_path):
    """两者都给 → 以包为准（`adr/0017` §6 第 3 条）；资源库清单也来自包。"""
    lib_dir = tmp_path / "lib"
    lib_dir.mkdir()
    (lib_dir / "coverage.db").write_bytes(b"")
    packed = periods.open_pack(env={"JJS_PACK": str(built)})
    assert isinstance(packed, pack.DataPack)
    assert Path(packed.lib.path) == built
    assert packed.bars("sh600000", "1d")[0].close == pytest.approx(10.1)
    both = periods.open_pack(env={"JJS_PACK": str(built)},
                             resource=resource.ResourceLibrary(lib_dir))
    assert Path(both.lib.path) == built                # 目录也在，但包优先


def test_open_pack_raises_when_the_pack_is_missing(tmp_path: Path):
    """路径不存在 → **抛**，不静默回落到目录；message 说清给了什么、缺什么。"""
    missing = tmp_path / "nope.jjspack"
    with pytest.raises(KernelError) as caught:
        periods.open_pack(env={"JJS_PACK": str(missing)})
    assert caught.value.code == "RESOURCE_MISSING"
    assert str(missing) in caught.value.text


def test_open_pack_without_any_source_is_none(monkeypatch):
    """两者都没有 → `None`（内核照旧报「找不到行情资源库」）。"""
    monkeypatch.setattr(paths, "resource_lib_candidates", lambda: ())
    assert periods.open_pack(env={}) is None


class DuckLib:
    """`DirectoryPack` 只认这三样（哑管道：聚合由 `periods.wire()` 注入）。"""

    def __init__(self, tag: str) -> None:
        self.tag = tag
        self.path = Path("fake://" + tag)
        self.ready = True

    def stocks(self) -> list[dict[str, str]]:
        return []

    def daily_bars(self, code: str) -> list[pack.Bar]:
        return []

    def minute_bars(self, code: str, day=None, start=None, end=None) -> list[pack.Bar]:
        return []


def test_live_pack_builds_the_directory_pack_through_open_pack(tmp_path, monkeypatch):
    """目录模式的取数口也走 `periods.open_pack`（评审 R1 · F5 / `docs/03` §2「唯一取数入口」）。

    修前 `live._pack()` 走的是 `periods.directory_pack(lib)`：`open_pack` 的目录分支只有测试
    会踩，产品里是死代码 —— 「唯一取数入口」只在包模式下成立。判据是**调用计数**：
    `periods.open_pack` 被叫到、参数是 `ctx.resource`、同一个库只叫一次（缓存语义不许丢）。

    换库那一段是评审 N7 的回归：`_pack` 重建时必须把 `CHART_CACHE_ATTR` 一起扔掉。
    """
    from juejinshu.kernel import api
    from juejinshu.kernel.providers import live

    monkeypatch.delenv("JJS_PACK", raising=False)
    lib = DuckLib("a")
    ctx = api.KernelContext(root=tmp_path / "root", resource_lib=lib)

    seen: list[object] = []
    real = periods.open_pack

    def spy(*args, **kwargs):
        seen.append(kwargs.get("resource"))
        return real(*args, **kwargs)

    monkeypatch.setattr(periods, "open_pack", spy)

    first = live._pack(ctx)
    assert seen == [lib], "目录模式的包不是 `open_pack` 造的（它那条分支还是死代码）"
    assert first is not None and first.lib is lib
    assert live._pack(ctx) is first                     # 同一个库不重建
    assert seen == [lib]

    setattr(ctx, live.CHART_CACHE_ATTR, {"stale": 1})   # 假装上一张图还挂在缓存里
    ctx.resource = DuckLib("b")
    second = live._pack(ctx)
    assert second is not first
    assert seen == [lib, ctx.resource]
    assert getattr(ctx, live.CHART_CACHE_ATTR) == {}, "换库没扔掉图表缓存（评审 N7）"


# ---------------------------------------------------------------- 内核接线

def test_kernel_context_in_pack_mode_speaks_pack(built: Path, tmp_path: Path, monkeypatch):
    """包模式：`ctx.pack` / `pack_source` / `pack_path` 就位，`resource` 就是包目录。"""
    from juejinshu.kernel import api
    from juejinshu.kernel.providers import live

    monkeypatch.setenv("JJS_PACK", str(built))
    ctx = api.KernelContext(root=tmp_path / "root")
    assert ctx.pack_source == "pack"
    assert Path(ctx.pack_path) == built
    assert ctx.pack is not None and ctx.resource is ctx.pack.lib
    assert live._pack(ctx) is ctx.pack                    # 取数口：有包就用包
    data = api.snapshot(ctx)["data"]
    assert (data["source"], data["pack_path"]) == ("pack", str(built))
    assert data["resource_path"] == str(built)            # 摘要读的是包自己说的话
    assert data["ready"] is True


def test_kernel_context_in_default_mode_reports_the_directory(tmp_path: Path, monkeypatch):
    """默认路径（无 `JJS_PACK`）行为不变：`pack` 为 `None`，快照说 `directory` + `pack_path=null`。"""
    from juejinshu.kernel import api

    lib_dir = tmp_path / "lib"
    lib_dir.mkdir()
    (lib_dir / "coverage.db").write_bytes(b"")
    monkeypatch.delenv("JJS_PACK", raising=False)
    monkeypatch.setenv("YF_RESOURCE_LIB", str(lib_dir))
    ctx = api.KernelContext(root=tmp_path / "root")
    assert ctx.pack is None
    # 目录模式**没有包** → `pack_path` 是 `None`（`adr/0017` §6 第 3 条；评审 R1 · F1）
    assert ctx.pack_path is None
    assert ctx.resource is not None
    data = api.snapshot(ctx)["data"]
    assert (data["source"], data["pack_path"]) == ("directory", None)
    assert data["ready"] is True


def test_kernel_context_without_any_data_says_none(tmp_path: Path, monkeypatch):
    """什么都没有：`pack` / `resource` / `pack_path` 全 `None`，快照 `source="none"`。"""
    from juejinshu.kernel import api

    monkeypatch.delenv("JJS_PACK", raising=False)
    monkeypatch.setattr(paths, "resource_lib_candidates", lambda: ())
    ctx = api.KernelContext(root=tmp_path / "root")
    assert (ctx.pack, ctx.resource, ctx.pack_path) == (None, None, None)
    data = api.snapshot(ctx)["data"]
    assert (data["source"], data["pack_path"]) == ("none", None)
    assert data["ready"] is False


# ---------------------------------------------------------------- 资源库目录（鸭子类型）

def test_the_pack_catalog_answers_like_the_resource_library(built: Path, fake: FakeLib):
    """包目录的入参面：`stocks` / `calendar_values` / `daily_bars`（`blind.pick` 要它）。

    `daily_bars()` 是 `adr/0017` §7 的 `DataPack` 契约里没写、但 `blind.pick` 与
    `session._symbol_meta()` 都会问的那一个 —— 少了它开局就 `AttributeError`。
    """
    packed = filepack.FilePack(built)
    catalog = packed.catalog
    assert catalog is packed.lib and catalog.ready is True
    assert Path(catalog.path) == built
    assert sorted(row["code"] for row in catalog.stocks()) == fake.codes()
    assert catalog.calendar_values() == fake.calendar_values()
    assert catalog.calendar is not None and catalog.calendar.last == 20250106
    assert catalog.daily_bars("sh600000") == packed.bars("sh600000", "1d")
    assert catalog.minute_bars("sh600000", day=20250103) == \
        packed.bars("sh600000", "5m", "2025-01-03", "2025-01-03")
    assert catalog.daily_ranges()["sh600000"] == tuple(fake.daily_ranges()["sh600000"])
    assert catalog.trade_day_last() == 20250106
    summary = catalog.summary()
    assert summary["symbols"] == 3 and summary["resource_path"] == str(built)
    assert summary["daily_start"] == "2025-01-02" and summary["daily_end"] == "2025-01-06"
    assert summary["bytes"] == built.stat().st_size
    _assert_keys = {"symbols", "daily_start", "daily_end", "minute_start", "minute_end",
                    "resource_path", "bytes"}
    assert set(summary) == _assert_keys          # 与 ResourceLibrary.summary() 同形的 7 键


# ---------------------------------------------------------------- 真库等价（requires_lib）

@pytest.fixture(scope="module")
def real_pack(tmp_path_factory):
    """真库的一小份包（**模块级**：装一次给三条实测共用，省掉三遍重装）。

    **一只票**够用：等价性测的是「同一只票两种读法逐根相等」，多打一只只是更慢。
    """
    if LIB_PATH is None:                                  # pragma: no cover - 无库的机器
        pytest.skip("本机没有行情资源库（跳过实测）")
    lib = resource.ResourceLibrary(LIB_PATH)
    codes = _real_codes(lib, 2)
    out = tmp_path_factory.mktemp("real-pack") / "real.jjspack"
    pack_build.build_pack(lib, codes[:1], out)
    return lib, codes, out


def _real_codes(lib, count: int) -> list[str]:
    """池内的几只票（`adr/0013` 的分钟完整性过滤之后，两条数据都有）。"""
    codes = pool.active_codes(lib)
    assert codes, "训练池是空的：资源库不完整"
    return codes[:count]


@requires_lib
def test_file_pack_equals_the_directory_pack_on_a_real_library(real_pack):
    """真库：同一只票的 `5m` / `1d` 在两种读法下逐根相等（含边界区间与越界）。"""
    lib, codes, out = real_pack
    code = codes[0]
    directory = periods.directory_pack(lib)
    packed = periods.wire(filepack.FilePack(out))
    for period in ("5m", "1d"):
        whole = directory.bars(code, period)
        assert whole, (code, period)
        middle = _dash(whole[len(whole) // 2].date)
        windows = [(None, None),
                   (_dash(whole[0].date), None),
                   (None, _dash(whole[-1].date)),
                   (middle, _dash(whole[-1].date)),
                   ("1990-01-01", "1990-12-31")]
        for start, end in windows:
            _same_bars(packed.bars(code, period, start, end),
                       directory.bars(code, period, start, end),
                       where=f"{code} {period} {start}..{end}")


@requires_lib
def test_file_pack_minute_range_equals_the_directory_on_real_codes(real_pack):
    """真库：`minute_range()` 两种实现同值；**包里没有的票 → `None`**（目录那侧照样报）。"""
    lib, codes, out = real_pack
    packed_code, absent_code = codes[0], codes[1]        # 第二只没打进包
    directory = periods.directory_pack(lib)
    packed = filepack.FilePack(out)
    assert packed.minute_range(packed_code) == directory.minute_range(packed_code)
    assert directory.minute_range(absent_code) is not None       # 目录说得出覆盖
    assert packed.minute_range(absent_code) is None              # 包里没有 → 不编区间
    assert directory.minute_range("sz000000") is None
    assert packed.minute_range("sz000000") is None


@requires_lib
def test_a_session_opens_on_the_smoke_pack(real_pack, tmp_path: Path, monkeypatch):
    """票面主判据：**包里读出来的那几只票能开出一局**（选票走包目录、K 线来自包）。"""
    lib, codes, out = real_pack
    from juejinshu.kernel import api, bridge

    monkeypatch.setenv("JJS_PACK", str(out))
    ctx = api.KernelContext(root=tmp_path / "root")
    # `hide_date=False`：双盲开着时 `chart.bars[].t` 是空串（`docs/03` §10），
    # 这里要看的是「时间戳来自包里的那根」，不是遮罩。
    bridge.dispatch(ctx, "train.start",
                    {"symbol": codes[0], "span_days": 200, "hide_date": False})
    snap = api.snapshot(ctx)
    assert snap["data"]["source"] == "pack"
    assert snap["session"]["total"] > 1
    assert snap["chart"]["bars"], "开局后一根 K 线都没有"
    assert "-" in snap["chart"]["bars"][-1]["t"]          # 日线时间戳
    bridge.dispatch(ctx, "chart.period", {"period": "5m"})
    snap = api.snapshot(ctx)
    minute = snap["chart"]["bars"]
    assert minute, "切到 5 分钟一根都没有（包里的分钟块没读出来）"
    assert ":" in minute[-1]["t"]                         # 分钟时间戳
    assert ctx.pack.minute_range(codes[0]) is not None    # 覆盖由索引如实报
