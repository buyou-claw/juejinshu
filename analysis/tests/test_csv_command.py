# -*- coding: utf-8 -*-
"""票 10 · `csv.export` 命令（内核侧）：落盘位置、双盲打码、结算前后、两条路一致。

判据（票面 4/5）：
* 不传 `path` → `<JJS_ROOT>\\exports\\交易记录-<时间戳>.csv`，落盘路径进
  `settlement.csv_path`（票 13 的 `menu.csv` 读它）；
* 训练中（双盲）三列打码，**结算后写真实值**；
* 结算页的 `settle.csv` 与右键的 `menu.csv` 发的是**同一条命令**，所以同一局导两次
  内容逐字节相同（文件名的时间戳可以不同）；
* 0 笔成交导出的文件只有表头；没开局时是 `BAD_PHASE`（不是写一个空文件）。

资源库用假数据（价格可控），断言的是「CSV 里写了什么」，不是真实行情。
"""
from __future__ import annotations

import csv
import datetime
import io
import sys
import time

import pytest

from juejinshu.core import config
from juejinshu.core.errors import KernelError
from juejinshu.data.pack import Bar
from juejinshu.kernel import api, bridge

pytestmark = pytest.mark.kernel

CODE = "sh600000"
NAME = "浦发银行"
PRICE = 10.0


def _dates(n: int, first: int = 20240102) -> list[int]:
    day = datetime.date(first // 10000, (first // 100) % 100, first % 100)
    out = []
    for _ in range(n):
        out.append(day.year * 10000 + day.month * 100 + day.day)
        day += datetime.timedelta(days=1)
    return out


def flat_bars(n: int = 900, price: float = PRICE) -> list[Bar]:
    return [Bar(date, 0, price, price, price, price, 1000.0, price, 1)
            for date in _dates(n)]


class FakeLib:
    def __init__(self, bars: list[Bar], code: str = CODE, name: str = NAME) -> None:
        from pathlib import Path

        self._bars, self._code, self._name = list(bars), code, name
        self.path = Path("C:/fake/resource_lib")

    @property
    def ready(self) -> bool:
        return True

    def stocks(self) -> list[dict[str, str]]:
        return [{"code": self._code, "name": self._name, "market": "sh"}]

    def daily_bars(self, code: str) -> list[Bar]:
        return list(self._bars) if code == self._code else []


def make_ctx(tmp_path) -> api.KernelContext:
    ctx = api.KernelContext(root=tmp_path / "run", resource_lib=FakeLib(flat_bars()),
                            seed=11)
    ctx.settings = config.Settings(initial_cash=100000.0, span_days=313,
                                   hide_date=True, hide_name=True)
    return ctx


def start(ctx: api.KernelContext, *, hide_date: bool = True,
          hide_name: bool = True) -> dict:
    bridge.dispatch(ctx, "train.start", {
        "cash": 100000.0, "span_days": 40, "allow_short": True,
        "hide_date": hide_date, "hide_name": hide_name, "symbol": CODE})
    return api.snapshot(ctx)


def buy(ctx: api.KernelContext, reason: str = "") -> None:
    bridge.dispatch(ctx, "replay.next", {})
    bridge.dispatch(ctx, "order.submit", {"side": "buy", "qty": 1000, "price": PRICE})
    if reason:
        bridge.dispatch(ctx, "note.save", {"seq": 1, "text": reason})


def read_rows(path) -> list[list[str]]:
    text = path.read_text(encoding="utf-8-sig")
    return list(csv.reader(io.StringIO(text, newline="")))


def exported(ctx: api.KernelContext, **args) -> tuple[dict, str]:
    """发一条 `csv.export`，返回（快照, 落盘路径 —— 从提示条里读回来）。"""
    bridge.dispatch(ctx, "csv.export", args)
    snap = api.snapshot(ctx)
    toast = (snap.get("ui") or {}).get("toast") or {}
    text = str(toast.get("text") or "")
    assert text.startswith("已导出："), f"导出后提示条要报路径，实际是 {text!r}"
    return snap, text[len("已导出："):]


# ---------------------------------------------------------------- 落盘位置

def test_export_defaults_to_the_exports_dir_with_a_timestamp(tmp_path):
    ctx = make_ctx(tmp_path)
    start(ctx)
    buy(ctx, reason="放量突破")
    _snap, path = exported(ctx)
    from pathlib import Path

    assert Path(path).parent == tmp_path / "run" / "exports"
    assert Path(path).name.startswith("交易记录-") and Path(path).suffix == ".csv"
    assert Path(path).is_file()
    rows = read_rows(Path(path))
    assert len(rows) == 2 and len(rows[0]) == 15
    assert rows[1][-1] == "放量突破"


def test_export_with_an_explicit_path_writes_there(tmp_path):
    ctx = make_ctx(tmp_path)
    start(ctx)
    buy(ctx)
    target = tmp_path / "out" / "我的成交.csv"
    _snap, path = exported(ctx, path=str(target))
    assert path == str(target) and target.is_file()


def test_export_before_the_first_game_is_a_phase_error(tmp_path):
    ctx = make_ctx(tmp_path)
    with pytest.raises(KernelError) as exc:
        bridge.dispatch(ctx, "csv.export", {})
    assert exc.value.code == "BAD_PHASE"


def test_export_without_trades_writes_header_only(tmp_path):
    ctx = make_ctx(tmp_path)
    start(ctx)
    _snap, path = exported(ctx)
    from pathlib import Path

    rows = read_rows(Path(path))
    assert len(rows) == 1, "0 笔成交：只有表头"


# ---------------------------------------------------------------- 双盲 / 解禁

def test_training_export_masks_code_name_and_date(tmp_path):
    ctx = make_ctx(tmp_path)
    start(ctx, hide_date=True, hide_name=True)
    buy(ctx, reason="缩量回踩")
    snap, path = exported(ctx)
    from pathlib import Path

    assert snap["settlement"] is None, "训练中还没有结算分区"
    row = read_rows(Path(path))[1]
    assert row[1] == "日期已隐藏"
    assert row[3] == "隐藏"
    assert row[4].startswith("GP") and len(row[4]) == 10, row[4]
    assert row[2] == "买开仓" and row[-1] == "缩量回踩", "打码只碰那三列"


def test_export_after_settlement_writes_real_values(tmp_path):
    ctx = make_ctx(tmp_path)
    start(ctx, hide_date=True, hide_name=True)
    buy(ctx, reason="缩量回踩")
    bridge.dispatch(ctx, "train.finish", {"choice": "settle"})
    snap, path = exported(ctx)
    from pathlib import Path

    assert snap["settlement"]["csv_path"] == path, "落盘路径进 settlement.csv_path"
    row = read_rows(Path(path))[1]
    assert row[1] == snap["trades"][0]["time"].replace("-", ""), "结算后写真实日期 YYYYMMDD"
    assert row[3] == CODE and row[4] == NAME


def test_export_keeps_real_values_when_blind_is_off(tmp_path):
    ctx = make_ctx(tmp_path)
    start(ctx, hide_date=False, hide_name=False)
    buy(ctx)
    _snap, path = exported(ctx)
    from pathlib import Path

    row = read_rows(Path(path))[1]
    assert row[1].isdigit() and row[3] == CODE and row[4] == NAME


# ---------------------------------------------------------------- 两条路一致

def test_two_exports_of_the_same_game_are_byte_identical(tmp_path):
    """结算页的 `settle.csv` 与右键的 `menu.csv` 发的是同一条命令 → 内容逐字节相同。"""
    ctx = make_ctx(tmp_path)
    start(ctx)
    buy(ctx, reason="一条理由")
    bridge.dispatch(ctx, "replay.next", {})
    bridge.dispatch(ctx, "order.submit", {"side": "sell", "qty": 1000, "price": PRICE})
    bridge.dispatch(ctx, "train.finish", {"choice": "settle"})

    _snap, first = exported(ctx)
    time.sleep(1.05)                      # 时间戳精确到秒：隔一秒才是两个不同的文件
    _snap, second = exported(ctx)
    from pathlib import Path

    assert first != second, "两次导出的文件名应当不同（否则等于比同一份文件）"
    assert Path(first).read_bytes() == Path(second).read_bytes()


def test_settlement_csv_path_follows_the_latest_export(tmp_path):
    ctx = make_ctx(tmp_path)
    start(ctx)
    buy(ctx)
    bridge.dispatch(ctx, "train.finish", {"choice": "settle"})
    _snap, first = exported(ctx)
    time.sleep(1.05)
    snap, second = exported(ctx)
    assert first != second
    assert snap["settlement"]["csv_path"] == second


if __name__ == "__main__":  # pragma: no cover
    sys.stdout.reconfigure(encoding="utf-8")
    raise SystemExit(pytest.main([__file__, "-q", "-s"]))
