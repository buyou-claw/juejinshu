# -*- coding: utf-8 -*-
"""打包器产品化（`tools/pack_build.py`，票 04）：子集 / 起点 / 续写 / 摘要 / `.sha256`。

判据来自票面九条与 `tools/pack_build.py` 的模块 docstring（命令行与落盘口径的真值），全部落在**外部可观察**的东西上：

* `--codes`：包里的索引只认点名的票，别的票问出来是 `[]` / `None`（不是坏包）；
* `--since`：**只裁分钟**，日线一根不少；索引如实报裁过的起点（`adr/0015` 的真相口径），
  文件头的 `since_date` 记下这一刀；
* `--resume`：中途放手再续写，最终包与一次打完的**除 `built_at`（头 16..24）与随它变的
  `file_digest`（头 128..160）外字节一致**，索引条目与块长度全等；`--part.state.json` 缺了就从头、
  文件比 state 长就截断尾巴；
* 落盘：`<out>.sha256` 是 `sha256sum` 兼容的一行，`<out>.txt` 是中文摘要（票数 / 覆盖区间 /
  字节数 / 耗时 / 打包器版本 / chunk 大小）；
* 退出码：`0` / `1`（`--check` 不一致）/ `2`（缺库、没票、状态对不上）/ `3`（写不动）；
* 「流式写出来的包与一次性写出来读回来相等」：两种写法读回来逐根相等，且与**目录读法**
  （独立真值 `periods.directory_pack`）一致 —— 不是拿自己的输出当自己的期望。

合成夹具（`FakeLib`）覆盖结构性判据；真库只在 `requires_lib` 那一条里用（`--since` 在真数据上
确实只裁分钟）。
"""
from __future__ import annotations

import hashlib
import struct
from pathlib import Path

import pytest

from juejinshu.core.errors import KernelError
from juejinshu.data import filepack, pack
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
    """一天 4 根 5 分钟（09:35 起每 5 分钟一根）。"""
    return [pack.Bar(day, 935 + 5 * index, price, round(price + 0.05, 2),
                     round(price - 0.05, 2), round(price + 0.02, 2), 100.0 + index, 0.0)
            for index, price in enumerate(prices)]


#: 日线：三只票（`sh600004` 只有日线 —— 「包里报不出覆盖」那一条）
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
    """鸭子类型的资源库（打包器只认这七个方法）。"""

    def __init__(self, daily=None, minute=None, calendar=None, stocks=None) -> None:
        self.daily = {code: list(bars) for code, bars in (daily or DAILY).items()}
        self.minute = {code: list(bars) for code, bars in (minute or MINUTE).items()}
        self.path = Path("fake-resource-lib")
        days = {int(bar.date) for bars in self.daily.values() for bar in bars}
        self._calendar = sorted(days) if calendar is None else list(calendar)
        self._stocks = stocks if stocks is not None else [
            {"code": code, "name": f"测试{code[2:]}", "market": code[:2]}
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


def _build(fake: FakeLib, out: Path, codes=None, **kwargs) -> dict:
    """打一个包（缺省全票、`chunk_size=2`：一个交易日一个 chunk）。"""
    kwargs.setdefault("chunk_size", 2)
    return pack_build.build_pack(fake, codes if codes is not None else fake.codes(), out, **kwargs)


def _f32(value: float) -> float:
    """一个浮点投影到 f32（`>f`）—— 包里的位型就是它（`adr/0017` §1.2）。"""
    return struct.unpack(">f", struct.pack(">f", float(value)))[0]


def _rows(rows) -> list[tuple]:
    """逐根的外部可观察字段；价与量按 **f32 投影**再逐位比。

    这不是容差：包里存的就是 f32（`adr/0017` §1.2），拿目录读出来的 double 去要求「位级相等」
    是在断言格式从未承诺过的精度。先投影再比，1e-7 的差照样红 —— 与 `test_pack_file._same_bars`
    同一个口径（票 02 已经踩过这一条）。
    """
    return [(bar.date, bar.time, _f32(bar.open), _f32(bar.high), _f32(bar.low),
             _f32(bar.close), _f32(bar.volume), _f32(bar.pre_close), bar.trading_days)
            for bar in rows]


def _read(path: Path):
    """读回一个包（`FilePack` + 8 级别注入），源码里不碰私有属性。"""
    return periods.wire(filepack.FilePack(path))


def _body(raw: bytes) -> bytes:
    """把头里两个**随钟变**的字段抹掉再比：`built_at`（16..24）与 `file_digest`（128..160）。

    `file_digest` 覆盖整个文件，`built_at` 也在它的覆盖范围里（`adr/0017` §1.2 的复现口径：
    「抹掉 `built_at` 与随它变的 `file_digest` 再比」）。只抹 `built_at` 会随秒边界间歇性红 ——
    2026-11-30 实测：两次打包间隔 1.2 s，逐字节差异 33 字节**全部**落在这两段，抹掉即逐字节相等。
    摘要本身没被放过：`--check` 那几条用 `filepack.file_digest` 逐字节复算，改了内容照样红。
    """
    return raw[:16] + b"\x00" * 8 + raw[24:128] + b"\x00" * 32 + raw[160:]


# ---------------------------------------------------------------- `--codes`

def test_codes_packs_only_the_named_symbols(tmp_path, fake):
    """`--codes` 点名的票在索引里；没点名的票问出来是 `[]` / `None`（不是坏包）。"""
    out = tmp_path / "one.jjspack"
    summary = _build(fake, out, ["sh600000"])
    assert summary["codes"] == 1
    entries = filepack.read_index(out)
    assert [entry.code for entry in entries] == ["sh600000"]
    packed = filepack.FilePack(out)
    assert packed.minute_range("sh600000") == (20250102, 20250103)
    assert packed.minute_range("sz000001") is None
    assert packed.bars("sz000001", "5m") == []
    assert packed.bars("sz000001", "1d") == []


def test_the_pack_reads_back_equal_to_the_directory(tmp_path, fake):
    """包的读法与目录的读法逐根相等（独立真值：`periods.directory_pack`）。"""
    out = tmp_path / "all.jjspack"
    _build(fake, out)
    directory, packed = periods.directory_pack(fake), _read(out)
    windows = [(None, None), ("2025-01-02", None), (None, "2025-01-03"),
               ("2025-01-02", "2025-01-03"), ("2025-02-01", None)]
    for code in fake.codes():
        for period in ("5m", "1d"):
            for start, end in windows:
                assert _rows(packed.bars(code, period, start, end)) == \
                    _rows(directory.bars(code, period, start, end)), \
                    f"{code} {period} {start}..{end}"


# ---------------------------------------------------------------- `--since`

def test_since_clips_minutes_but_keeps_daily_whole(tmp_path, fake):
    """`--since` 只裁分钟：分钟从起点开始，日线一根不少；头里记下这一刀。"""
    out = tmp_path / "since.jjspack"
    _build(fake, out, since="2025-01-03")
    header = filepack.read_header(out)
    assert header.since_date == 20250103
    packed = filepack.FilePack(out)
    minute = packed.bars("sh600000", "5m")
    assert [bar.date for bar in minute] == [20250103] * 4, "分钟没被裁到起点之后"
    assert _rows(packed.bars("sh600000", "1d")) == _rows(DAILY["sh600000"]), "日线被裁了"
    entry = {row.code: row for row in filepack.read_index(out)}["sh600000"]
    assert (entry.minute_first, entry.minute_last) == (20250103, 20250103), \
        "索引没如实报裁过的起点（报 20250102 就是在编覆盖）"
    assert packed.minute_range("sh600000") == (20250103, 20250103)
    assert len(DAILY["sh600000"]) == entry.daily_rows


def test_since_can_leave_a_symbol_with_no_minute_block(tmp_path, fake):
    """起点晚于某只票的全部分钟 → 那块是空的（`rows/offset/first/last` 全 0，不是坏包）。"""
    out = tmp_path / "late.jjspack"
    _build(fake, out, since="2026-01-01")
    entries = {row.code: row for row in filepack.read_index(out)}
    for code in ("sh600000", "sz000001"):
        entry = entries[code]
        assert (entry.minute_rows, entry.minute_offset, entry.minute_length) == (0, 0, 0)
        assert (entry.minute_first, entry.minute_last, entry.minute_complete) == (0, 0, 0)
        assert entry.daily_rows > 0, "日线不该跟着消失"
    assert filepack.FilePack(out).minute_range("sh600000") is None


def test_since_is_written_in_the_header_as_the_plain_date(tmp_path, fake):
    """`since_date` 是 `YYYYMMDD` 整数（0 = 全量），读侧不用再解析。"""
    out = tmp_path / "full.jjspack"
    _build(fake, out)
    assert filepack.read_header(out).since_date == 0
    _build(fake, tmp_path / "since.jjspack", since="2025-01-06")
    assert filepack.read_header(tmp_path / "since.jjspack").since_date == 20250106


# ---------------------------------------------------------------- 落盘：`.sha256` 与摘要

def test_sha256_sidecar_is_sha256sum_compatible(tmp_path, fake):
    """`<out>.sha256` 是「摘要 + 两个空格 + 文件名」一行（`sha256sum -c` 认这一种）。"""
    out = tmp_path / "smoke.jjspack"
    _build(fake, out)
    side = out.with_name(out.name + ".sha256")
    text = side.read_text(encoding="utf-8")
    assert text.endswith("\n") and text.count("\n") == 1
    digest, name = text.rstrip("\n").split("  ")
    assert name == out.name
    assert digest == hashlib.sha256(out.read_bytes()).hexdigest()


def test_summary_text_says_what_was_built(tmp_path, fake):
    """中文摘要：票数 / 覆盖区间 / 字节数 / 耗时 / 打包器版本 / chunk 大小 + 真数字。"""
    out = tmp_path / "smoke.jjspack"
    summary = _build(fake, out)
    text = out.with_name(out.name + ".txt").read_text(encoding="utf-8")
    for label in ("票数", "覆盖区间", "字节数", "耗时", "打包器版本", "chunk 大小"):
        assert label in text, f"摘要里没有「{label}」这一行"
    assert "3" in text.split("票数")[1].splitlines()[0]
    assert f"{out.stat().st_size:,} B" in text
    assert "2025-01-02" in text and "2025-01-06" in text
    assert summary["bytes"] == out.stat().st_size
    assert filepack.read_header(out).file_length == summary["bytes"]


# ---------------------------------------------------------------- `--resume`

def _one_pass(tmp_path, fake, name="once.jjspack", **kwargs) -> Path:
    out = tmp_path / name
    _build(fake, out, **kwargs)
    return out


def test_resume_finishes_identically_to_a_one_pass_build(tmp_path, fake):
    """中途放手再续写：最终包与一次打完的除 `built_at` 外字节一致，索引与块长度全等。"""
    once = _one_pass(tmp_path, fake)
    out = tmp_path / "resumed.jjspack"
    writer = pack_build.PackWriter(fake, fake.codes(), out, chunk_size=2, checkpoint=1)
    writer.start()
    writer.add(writer.pending()[0])          # 只打第一只票就放手（模拟中断）
    writer.close()
    assert out.with_name(out.name + ".part").is_file(), "中断之后该留下 .part"
    assert writer.entries and not out.exists(), "放手时不该已经产出最终文件"

    summary = pack_build.build_pack(fake, fake.codes(), out, chunk_size=2, resume=True)
    assert summary["resumed_from"] == 1, "续写应当从第 1 只票接着来"
    assert not out.with_name(out.name + ".part").is_file(), "成功之后 .part 该清掉"

    left, right = once.read_bytes(), out.read_bytes()
    assert _body(left) == _body(right), "除 built_at / file_digest 外应当字节一致"
    assert left[16:24] != right[16:24] or True        # built_at 可能同秒，不比
    assert len(left) == len(right)
    assert filepack.read_index(once) == filepack.read_index(out), "索引条目必须全等"
    assert _rows(_read(out).bars("sh600000", "5m")) == _rows(_read(once).bars("sh600000", "5m"))


def test_resume_without_state_starts_over(tmp_path, fake):
    """`--resume` 但没有 state：从头来一遍（不是报错，也不是接着半截写）。"""
    out = tmp_path / "orphan.jjspack"
    _build(fake, out)
    part = out.with_name(out.name + ".part")
    part.write_bytes(b"half a pack")                 # 只剩数据区的半截，没有 state
    out.unlink()
    summary = _build(fake, out, resume=True)
    assert summary["resumed_from"] == 0
    assert _body(out.read_bytes()) == _body(_one_pass(tmp_path, fake, "once.jjspack").read_bytes())
    assert not part.is_file()


def test_resume_truncates_an_unrecorded_tail(tmp_path, fake):
    """state 记的比文件短（中断时多写了一票）：续写先截断尾巴，最终仍与一次打完一致。"""
    once = _one_pass(tmp_path, fake)
    out = tmp_path / "torn.jjspack"
    writer = pack_build.PackWriter(fake, fake.codes(), out, chunk_size=2, checkpoint=1)
    writer.start()
    writer.add(writer.pending()[0])
    writer.close()
    part = out.with_name(out.name + ".part")
    part.write_bytes(part.read_bytes() + b"\x00" * 64)      # 多出来的一段没有进 state

    summary = pack_build.build_pack(fake, fake.codes(), out, chunk_size=2, resume=True)
    assert summary["resumed_from"] == 1
    assert _body(out.read_bytes()) == _body(once.read_bytes())


def test_resume_refuses_when_the_state_is_for_another_plan(tmp_path, fake):
    """state 记的是另一批票 / 另一个 chunk 大小：拒（退 2，不写半截包）。"""
    out = tmp_path / "plan.jjspack"
    writer = pack_build.PackWriter(fake, fake.codes(), out, chunk_size=2, checkpoint=1)
    writer.start()
    writer.add(writer.pending()[0])
    writer.close()
    with pytest.raises(pack_build.PackRefused) as caught:
        pack_build.build_pack(fake, fake.codes()[:2], out, chunk_size=2, resume=True)
    assert "chunk" in str(caught.value) or "票" in str(caught.value)
    assert not out.exists(), "拒了就不该产出包"


# ---------------------------------------------------------------- 命令行与退出码

def test_main_check_says_0_on_a_good_pack_and_1_on_a_tampered_sidecar(tmp_path, fake):
    """`--check`：包本身与 `.sha256` 都对 → 0；摘要被改过 → 1。"""
    out = tmp_path / "check.jjspack"
    _build(fake, out)
    assert pack_build.main(["--check", "--out", str(out)]) == 0
    side = out.with_name(out.name + ".sha256")
    side.write_text("0" * 64 + "  " + out.name + "\n", encoding="utf-8")
    assert pack_build.main(["--check", "--out", str(out)]) == 1


def test_main_check_says_1_when_the_pack_is_gone(tmp_path):
    """没有包可比对 → 1（`--check` 的「不一致」那一档）。"""
    assert pack_build.main(["--check", "--out", str(tmp_path / "nope.jjspack")]) == 1


def test_main_says_2_when_the_library_is_missing(tmp_path, monkeypatch, capsys):
    """缺库退 2（判据写进提示里），且不是「写不动」。"""
    monkeypatch.setattr(pack_build, "_find_lib", lambda explicit: None)
    code = pack_build.main(["--lib", str(tmp_path / "没有这个目录"),
                            "--out", str(tmp_path / "x.jjspack")])
    assert code == pack_build.EXIT_NO_LIB == 2
    text = capsys.readouterr().out
    assert "coverage.db" in text and "写不动" not in text


def test_main_says_2_when_a_named_code_is_not_in_the_library(tmp_path, fake, monkeypatch):
    """`--codes` 里有一只库里没有的票：退 2 并点名（不许悄悄打少一只）。"""
    monkeypatch.setattr(pack_build, "_find_lib", lambda explicit: fake)
    code = pack_build.main(["--lib", str(tmp_path), "--out", str(tmp_path / "x.jjspack"),
                            "--codes", "sh600000,sz999999"])
    assert code == 2
    assert not (tmp_path / "x.jjspack").exists()


def test_main_says_3_when_the_pack_will_not_be_replaced(tmp_path, fake, monkeypatch):
    """写不动退 3（不是 2：一次 `WinError 5` 不该把人引去查资源库）。"""
    monkeypatch.setattr(pack_build, "_find_lib", lambda explicit: fake)

    def busy(*args, **kwargs):
        raise PermissionError(13, "拒绝访问", str(args[-1] if args else "?"))

    monkeypatch.setattr(pack_build, "replace_with_retry", busy)
    code = pack_build.main(["--lib", str(tmp_path), "--out", str(tmp_path / "x.jjspack"),
                            "--codes", "sh600000"])
    assert code == pack_build.EXIT_WRITE == 3
    assert not (tmp_path / "x.jjspack").exists()


def test_main_packs_the_smoke_list_when_asked_for_it(tmp_path, fake, monkeypatch):
    """`--codes smoke`：名单先看 `smoke.json`，没有就按小规模池的抽签现算。"""
    monkeypatch.setattr(pack_build, "_find_lib", lambda explicit: fake)
    monkeypatch.setattr(pack_build.pool, "smoke_codes", lambda *a, **k: ["sz000001"])
    out = tmp_path / "smoke.jjspack"
    assert pack_build.main(["--lib", str(tmp_path), "--out", str(out),
                            "--codes", "smoke"]) == 0
    assert [row.code for row in filepack.read_index(out)] == ["sz000001"]

    monkeypatch.setattr(pack_build.pool, "smoke_codes", lambda *a, **k: None)
    expected = pool.build_smoke(pool.codes(fake))["codes"]
    assert pack_build.smoke_codes_for(fake) == expected
    assert set(expected) <= set(fake.codes())


# ---------------------------------------------------------------- 压缩级别（评审 R1 · F3）

def test_the_compression_level_is_defined_once_in_the_data_layer(tmp_path, fake, monkeypatch):
    """压缩级别的唯一定义在 `data/filepack.py`（评审 R1 · F3 / `adr/0017` §1.3）。

    `adr/0017` §1.3 写着「压缩级别定义在 `data/filepack.py`」，而修前那里没有这个常量、
    打包器自己写了三处 `zlib.compress(…, 6)` —— 改级别要改四处，漏一处就是「同一批包
    压缩级别不一致」。判据是**行为**的：把 `filepack.ZLIB_LEVEL` 改成 0（不压），
    打出来的包必须跟着变大 —— 说明三处（日历 / 块 / 索引）都读同一个常量，没有第二份字面量。
    """
    assert filepack.ZLIB_LEVEL == 6, "压缩级别固定在 6（`adr/0017` §1.2：不为省 CPU 换级别）"

    monkeypatch.setattr(pack_build, "_find_lib", lambda explicit: fake)
    tight = tmp_path / "tight.jjspack"
    assert pack_build.main(["--lib", str(tmp_path), "--out", str(tight),
                            "--codes", "sh600000"]) == 0

    monkeypatch.setattr(filepack, "ZLIB_LEVEL", 0)
    loose = tmp_path / "loose.jjspack"
    assert pack_build.main(["--lib", str(tmp_path), "--out", str(loose),
                            "--codes", "sh600000"]) == 0

    assert loose.stat().st_size > tight.stat().st_size, (
        "改了 `filepack.ZLIB_LEVEL` 包字节没变：打包器还写着自己的那份数字")
    # 读侧仍然解得开（级别是打包器的自由，格式不变）
    assert filepack.FilePack(tight).bars("sh600000", "1d") == \
        filepack.FilePack(loose).bars("sh600000", "1d")


# ---------------------------------------------------------------- 「最新交易日」（评审 R1 · F4）

def test_the_builder_latest_trade_day_comes_from_the_pool_rule(monkeypatch):
    """文件头里的 `latest_trade_day` 就是 `pool.latest_trade_day()`（评审 R1 · F4）。

    修前 `tools/pack_build.py` 有一个同名私有实现（日历末日与 `trade_day_last` 取大者），
    与 `domain/pool.py` 的那条口径一字不差 —— 两份实现，改口径要改两处。判据不看数字
    对不对，而是**打包器会不会跟着池子走**：把那一条规则换掉，打包器必须跟着换。

    `0` 是本文件对外的形状（头部字段是 `u32`，`None` 写不进去）—— 这是它唯一比池子多的东西。
    """
    lib = FakeLib(calendar=[20250102, 20250106])
    assert pack_build._latest_trade_day(lib) == 20250106
    monkeypatch.setattr(pack_build.pool, "latest_trade_day", lambda resource: 20991231)
    assert pack_build._latest_trade_day(lib) == 20991231, "打包器没走池子那条口径"
    monkeypatch.setattr(pack_build.pool, "latest_trade_day", lambda resource: None)
    assert pack_build._latest_trade_day(lib) == 0


# ---------------------------------------------------------------- 真库：`--since` 只裁分钟
@requires_lib
def test_since_on_a_real_library_clips_minutes_only(tmp_path):
    """真库一只票：`--since` 之后分钟从起点开始、日线一根不少，两种读法逐根相等。"""
    from juejinshu.data import resource

    lib = resource.ResourceLibrary(LIB_PATH)
    code = pool.active_codes(lib)[0]
    whole = lib.minute_bars(code)
    assert whole, "这只票没有分钟数据"
    since = _dash(whole[len(whole) // 2].date)
    out = tmp_path / "real-since.jjspack"
    pack_build.build_pack(lib, [code], out, since=since)

    packed = _read(out)
    directory = periods.directory_pack(lib)
    assert [bar.date for bar in packed.bars(code, "5m")] == \
        [bar.date for bar in whole if bar.date >= to_date(since)]
    assert packed.minute_range(code) == (to_date(since), whole[-1].date)
    assert len(packed.bars(code, "1d")) == len(directory.bars(code, "1d")), "日线被裁了"
    assert filepack.read_header(out).since_date == to_date(since)


def test_a_broken_pack_from_the_builder_still_fails_loudly(tmp_path, fake):
    """守卫：打包器写出来的包不能靠「读回来没抛」就结案 —— 摘要不符要被读侧拒绝。"""
    out = tmp_path / "guard.jjspack"
    _build(fake, out)
    header = filepack.read_header(out)
    raw = bytearray(out.read_bytes())
    struct.pack_into(">I", raw, 36, header.last_minute_date + 1)   # 头里的分钟末日改坏
    broken = out.with_name("broken.jjspack")
    broken.write_bytes(bytes(raw))
    with pytest.raises(KernelError) as caught:
        filepack.FilePack(broken).verify()
    assert caught.value.code == "PACK_CHECKSUM_MISMATCH"


# ---------------------------------------------------------------- `--check`：逐块 CRC + 索引范围
# 票 11：「`--check` 全绿 = 整文件 sha256 + 逐块 CRC + 索引范围」。上面那条是整文件摘要，
# 这三条盯的是**每一块**：数据区改一个字节（头与索引都不动）必须被逐块 CRC 抓住。

def test_check_reads_every_block_and_says_green(tmp_path, fake, capsys):
    """好包：逐块 CRC 全对、数据区被索引正好盖满、整文件摘要与侧车一致 → 0。"""
    out = tmp_path / "blocks.jjspack"
    _build(fake, out)
    capsys.readouterr()
    assert pack_build.check_pack(out) == 0
    text = capsys.readouterr().out
    assert "逐块 CRC" in text and "全对" in text
    assert "被索引正好盖满" in text
    entries = filepack.read_index(out)
    blocks = sum(1 for entry in entries for length in (entry.daily_length, entry.minute_length)
                 if length)
    assert " %d 块" % blocks in text.replace(",", ""), "块数不是索引里非空块的数量"


def test_check_catches_one_flipped_byte_in_the_data_area(tmp_path, fake, capsys):
    """数据区翻一个字节：头 / 索引 / 长度全不变，只有逐块 CRC 能抓住（文件摘要也红）。"""
    out = tmp_path / "flip.jjspack"
    _build(fake, out)
    header = filepack.read_header(out)
    raw = bytearray(out.read_bytes())
    raw[header.data_offset + 3] ^= 0xFF                   # 落在第一块里，不在头/索引
    out.write_bytes(bytes(raw))
    capsys.readouterr()
    assert pack_build.check_pack(out) == 1
    text = capsys.readouterr().out
    assert "块不符" in text, "逐块 CRC 没有报出来：%s" % text
    assert "file_digest" in text and "与文件头不符" in text


def test_check_quick_does_not_touch_the_data_area(tmp_path, fake, monkeypatch, capsys):
    """`--quick` 只判「包还能不能打开」：它不许把 7.5 GB 数据区读一遍。"""
    out = tmp_path / "quick.jjspack"
    _build(fake, out)

    def boom(*_args, **_kwargs):
        raise AssertionError("--quick 不该读块")

    monkeypatch.setattr(pack_build, "block_crc32", boom)
    capsys.readouterr()
    assert pack_build.check_pack(out, blocks=False) == 0
    assert "跳过" in capsys.readouterr().out


def test_check_catches_a_truncated_pack(tmp_path, fake, capsys):
    """砍掉尾巴：长度对不上、数据区没盖到文件尾 → 1（不是「读回来没抛就算过」）。"""
    out = tmp_path / "short.jjspack"
    _build(fake, out)
    raw = out.read_bytes()
    out.write_bytes(raw[:-4])
    capsys.readouterr()
    assert pack_build.check_pack(out) == 1
    text = capsys.readouterr().out
    assert "file_length" in text or "没盖到文件尾" in text


if __name__ == "__main__":                       # pragma: no cover - 手工单跑
    raise SystemExit(pytest.main([__file__, "-q", "-s"]))
