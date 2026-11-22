# -*- coding: utf-8 -*-
"""票 04 · 复盘批注写回（理由与标注落到**同一条**存档，失败不改档）。

判据（`.scratch/v0.1/issues/04-review-persist.md` 的 9 条 + `docs/02` §7.5「能改什么」那张表、
`docs/03` §9/§9.1、`adr/0011`、`adr/0005`）：

* 复盘里补写的理由写回**这一条存档**的 `trades[].reason`：交易记录、CSV 的「交易理由」、
  图上气泡读到的都是同一处（不许第二份）；明细里带 `journal` 时同一次写盘一起更新；
* 复盘里加 / 改 / 删标注写回明细顶层的 `annotations`（下标口径 = `chart.annotations[].index`），
  退出重进还在原来那根；
* 写盘失败 → `ARCHIVE_FAILED` +「这次改动没存上：…」，盘上原档一个字节不变、内存不回退；
* 老档（没有 `annotations`）打开不报错；第一次写只增这个键，原有键逐个相等；
* 尺子不落盘；改写前后 14 项统计逐值相等；导出 → 导入另一个目录，理由与标注都在；
* 每次改动只写回这一条：其它档的 sha256 / mtime 不变，`history.ini` 一个字节不动。

真值来源：盘上的 `jyRec<n>.json`（原始字典）与 `history.ini`，不从实现反推。
判据「重进还在」一律真的走一遍「`review.exit` → 内核重开 → `review.open`」。
"""
from __future__ import annotations

import csv
import hashlib
import io
import json
import sys
import zipfile
from pathlib import Path
from typing import Any

import pytest

from juejinshu.core.errors import KernelError
from juejinshu.domain import archive
from juejinshu.kernel import bridge

import archive_lab as lab

REASON_NEW = "复盘补一句：缩量回踩"
ANNOT_TEXT = "这里放量"
STEP_TEXT = "改过的字"
#: 写盘失败时那句中文（`docs/02` §7.5 逐字；判据按它断言）
FAIL_PREFIX = "这次改动没存上"


# ---------------------------------------------------------------- 夹具与小工具

def records_of(tmp_path: Path) -> Path:
    return Path(tmp_path) / "records"


def files_of(directory: Path) -> dict[str, tuple[str, int]]:
    """目录里每个文件的 `(sha256, mtime_ns)`（判据「原档一个字节不变」「只动这一条」）。"""
    out: dict[str, tuple[str, int]] = {}
    for entry in sorted(Path(directory).iterdir()):
        if entry.is_file():
            out[entry.name] = (hashlib.sha256(entry.read_bytes()).hexdigest(),
                               entry.stat().st_mtime_ns)
    return out


def detail_of(tmp_path: Path, number: int = 1) -> dict[str, Any]:
    path = records_of(tmp_path) / f"jyRec{number}.json"
    return json.loads(path.read_text("utf-8"))


def on_disk_annotations(tmp_path: Path, number: int = 1) -> list[tuple[int, str]]:
    """盘上那一档的标注 → `[(index, text)]`。

    `date` 是**只增**的可选字段（写标注时记下那一根的真日期，读侧按它跨周期映射），
    所以这里只比下标与文字；`date` 本身由跨周期那条用例单独钉住。
    """
    rows = detail_of(tmp_path, number).get("annotations") or []
    return [(int(row["index"]), str(row["text"])) for row in rows]


def trade(ctx: Any, side: str, qty: int, reason: str = "") -> dict[str, Any]:
    return lab.session_of(ctx).submit_order(side, qty, None, reason=reason)


def build_archive(tmp_path: Path, *, steps: int = 12, span: int = 313) -> None:
    """训练中存一档（两笔带理由、一笔没理由），然后回 idle。"""
    ctx = lab.make_ctx(tmp_path)
    lab.start_session(ctx, span_days=span, hide_date=True, hide_name=True)
    lab.advance(ctx, steps)
    trade(ctx, "buy", 100, "第一笔：突破")
    lab.advance(ctx, 2)
    trade(ctx, "sell", 100, "第二笔：走弱")
    lab.advance(ctx, 1)
    trade(ctx, "buy", 200)                       # 没写理由的那一笔：复盘里补写它
    bridge.dispatch(ctx, "archive.save", {})
    bridge.dispatch(ctx, "train.finish", {"choice": "abandon"})


def open_review(tmp_path: Path, ident: str = "B1") -> Any:
    """内核重开（内存全丢）→ 从首页读档进复盘。"""
    ctx = lab.make_ctx(tmp_path)
    bridge.dispatch(ctx, "review.open", {"id": ident})
    return ctx


def build_settled(tmp_path: Path, *, steps: int = 4) -> Any:
    """开一局 → 结算（结算里自动存成 B1）→ 停在**结算屏**：`reviewing` 但没有 `review` 分区。"""
    ctx = lab.make_ctx(tmp_path)
    lab.start_session(ctx, span_days=20, hide_date=True, hide_name=True)
    lab.advance(ctx, steps)
    trade(ctx, "buy", 500, "开一笔")
    lab.advance(ctx, 1)
    trade(ctx, "sell", 500, "平一笔")
    bridge.dispatch(ctx, "train.finish", {"choice": "settle"})
    return ctx


def reopen(tmp_path: Path, ident: str = "B1") -> tuple[Any, dict[str, Any]]:
    """退出复盘 → 内核重开 → 再进（判据「重进还在」必须真的走这条路）。"""
    bridge.dispatch(lab.make_ctx(tmp_path), "review.exit", {})
    ctx = open_review(tmp_path, ident)
    return ctx, lab.snapshot(ctx)


def reasons(snapshot: dict[str, Any]) -> list[str]:
    return [str(row.get("reason") or "") for row in snapshot["trades"]]


# ---------------------------------------------------------------- 1 理由写回

def test_reason_saved_in_review_is_the_same_one_everywhere(tmp_path):
    """判据 1：补写理由 → 退出 → 重进，理由还在，且与交易记录 / CSV 逐字相等。"""
    build_archive(tmp_path)
    assert [row["reason"] for row in detail_of(tmp_path)["trades"]][2] == ""

    ctx = open_review(tmp_path)
    bridge.dispatch(ctx, "note.save", {"seq": 3, "text": REASON_NEW})

    saved = detail_of(tmp_path)
    assert saved["trades"][2]["reason"] == REASON_NEW, "理由要写回这一条存档的 trades[].reason"
    assert [row["reason"] for row in saved["trades"]][:2] == ["第一笔：突破", "第二笔：走弱"], \
        "同一份里别的理由一个字都不许动"
    # 明细里带着 journal（有理由的成交副本）：不许留过期的第二份
    assert saved.get("journal"), "这一档存的时候就带着 journal（判据要有意义）"
    assert 3 in [int(row["seq"]) for row in saved["journal"]], "新写的理由要进副本"
    for row in saved.get("journal") or []:
        mate = [t for t in saved["trades"] if int(t["seq"]) == int(row["seq"])][0]
        assert row["reason"] == mate["reason"], f"journal 里 seq={row['seq']} 是过期副本"

    reviewed, snap = reopen(tmp_path)
    assert reasons(snap)[2] == REASON_NEW, "退出重进之后理由要还在"
    assert snap["chart"]["markers"][2]["reason"] == REASON_NEW, "图上气泡读同一处"
    assert snap["settlement"]["markers"][2]["reason"] == REASON_NEW, "看统计的右卡同一处"

    target = tmp_path / "trades.csv"
    bridge.dispatch(reviewed, "csv.export", {"path": str(target)})
    rows = list(csv.DictReader(io.StringIO(target.read_text("utf-8-sig"))))
    assert rows[2]["交易理由"] == REASON_NEW, "CSV 的「交易理由」同源"


# ---------------------------------------------------------------- 2 标注写回

def test_annotations_can_be_added_edited_and_removed_and_all_land(tmp_path):
    """判据 2/3：加 / 改文本 / 删，三种都立刻写回这一条存档；重进还在原来那根。"""
    build_archive(tmp_path)
    assert "annotations" not in detail_of(tmp_path), "训练中存的档不该凭空多出标注键"
    ctx = open_review(tmp_path)

    bridge.dispatch(ctx, "mark.annotation", {"index": 3, "text": ANNOT_TEXT})
    assert on_disk_annotations(tmp_path) == [(3, ANNOT_TEXT)]
    assert lab.snapshot(ctx)["chart"]["annotations"] == [{"index": 3, "text": ANNOT_TEXT}]

    bridge.dispatch(ctx, "mark.annotation", {"index": 3, "text": STEP_TEXT})   # 改文本
    assert on_disk_annotations(tmp_path) == [(3, STEP_TEXT)]
    bridge.dispatch(ctx, "mark.annotation", {"index": 7, "text": "第二根"})     # 另一根
    bridge.dispatch(ctx, "mark.annotation", {"index": 3, "text": ""})          # 删掉第一根
    assert on_disk_annotations(tmp_path) == [(7, "第二根")], "删掉之后盘上只剩另一根"

    _ctx, snap = reopen(tmp_path)
    assert snap["chart"]["annotations"] == [{"index": 7, "text": "第二根"}], \
        "退出重进：标注还在原来那根（index 与文本都相等）"


def test_an_annotation_stays_on_its_own_trading_day_across_periods(tmp_path):
    """判据 2 的跨周期一半：1d 上标的那根，切到 5m 落在**该交易日最后一根**，切回还在原处。

    评审实测的缺陷：`mark.annotation` 把**当前周期**的下标直接写进存档的
    `annotations[].index`，换周期再读就落到别的根上（超出根数还会被静默滤掉）。
    修法（只增不改）：写的时候记下这一根的真日期 `date`，读的时候按「当前周期里同一
    交易日的那一根（取该周期最后一根）」重算下标；`chart.annotations` 的形状不变。
    """
    build_archive(tmp_path)
    ctx = open_review(tmp_path)
    chart = lab.snapshot(ctx)["chart"]
    assert chart["period"] == "1d"
    bars = chart["bars"]
    # 挑**已揭示段末尾**那一根：5m 窗口只有最近约 10 个交易日（`MINUTE_CONTEXT_BARS`），
    # 标在左侧 warmup 上的那根按口径就该「图上不摆」（那天不在窗口里）。
    index = len(bars) - 2
    day = str(bars[index]["t"])                      # 复盘态解除双盲：`t` 是真日期
    assert day.count("-") == 2, "1d 的 `t` 要是真日期，实际 %r" % day

    bridge.dispatch(ctx, "mark.annotation", {"index": index, "text": ANNOT_TEXT})
    saved = detail_of(tmp_path)["annotations"]
    assert [(row["index"], row["text"]) for row in saved] == [(index, ANNOT_TEXT)]
    assert str(saved[0].get("date") or "") == day.replace("-", ""), \
        "写标注时要把这一根的真日期一起落盘，实际 %r" % (saved,)

    # 切 5m：标注出现在该交易日的最后一根上
    bridge.dispatch(ctx, "chart.period", {"period": "5m"})
    five = lab.snapshot(ctx)["chart"]
    assert five["period"] == "5m" and five["bars"], "5m 没取到 K 线"
    same_day = [pos for pos, bar in enumerate(five["bars"])
                if str(bar["t"]).startswith(day)]
    assert same_day, "5m 窗口里没有 %s（%d 根）" % (day, len(five["bars"]))
    assert str(five["bars"][same_day[-1]]["t"]).endswith(" 15:00"), \
        "「该交易日最后一根」= 15:00 那根，实际 %r" % five["bars"][same_day[-1]]["t"]
    assert five["annotations"] == [{"index": same_day[-1], "text": ANNOT_TEXT}], \
        "5m 上的标注要落在该交易日最后一根（%d），实际 %r" % (
            same_day[-1], five["annotations"])

    # 切回 1d：回到原来那根
    bridge.dispatch(ctx, "chart.period", {"period": "1d"})
    back = lab.snapshot(ctx)["chart"]
    assert back["period"] == "1d"
    assert back["annotations"] == [{"index": index, "text": ANNOT_TEXT}], \
        "切回 1d 要回到原来那根，实际 %r" % (back["annotations"],)

    # 老档（只有 index、没有 date）：读出来不报错，按 index 原样用
    path = records_of(tmp_path) / "jyRec1.json"
    raw = json.loads(path.read_text("utf-8"))
    for row in raw["annotations"]:
        row.pop("date", None)
    path.write_text(json.dumps(raw, ensure_ascii=False, indent=1), "utf-8")
    legacy = lab.snapshot(open_review(tmp_path))["chart"]
    assert legacy["period"] == "1d"
    assert legacy["annotations"] == [{"index": index, "text": ANNOT_TEXT}], \
        "没有 date 的老数据按 index 原样用，实际 %r" % (legacy["annotations"],)


def test_an_archive_without_annotations_opens_and_only_gains_that_one_key(tmp_path):
    """判据 4：老档没有 `annotations` 也能打开；第一次写只增这个键，原有键逐个相等。"""
    build_archive(tmp_path)
    path = records_of(tmp_path) / "jyRec1.json"
    raw = json.loads(path.read_text("utf-8"))
    raw.pop("annotations", None)
    path.write_text(json.dumps(raw, ensure_ascii=False, indent=1), "utf-8")
    before = json.loads(path.read_text("utf-8"))

    ctx = open_review(tmp_path)
    assert lab.snapshot(ctx)["phase"] == "reviewing", "老档打开不该报错"
    assert lab.snapshot(ctx)["chart"]["annotations"] == [], "按「没有标注」处理"

    bridge.dispatch(ctx, "mark.annotation", {"index": 5, "text": "老档新标"})
    after = json.loads(path.read_text("utf-8"))
    assert on_disk_annotations(tmp_path) == [(5, "老档新标")]
    after.pop("annotations")
    assert after == before, "第一次写标注只增这一个键，原有键一个不动"


# ---------------------------------------------------------------- 3 写盘失败

def _block_write(tmp_path: Path) -> Path:
    """真把写盘路径占住：`jyRec1.json.tmp` 是一个**同名目录**（Windows 上写它必失败）。

    比 `chmod` 可靠（`test_archive_unwritable.py` 的理由：只读目录对属主不生效，
    那样测出来的绿是假的）；而且原档仍是可读文件 —— 读得到、写不进去，正是「文件被占」。
    """
    blocker = records_of(tmp_path) / "jyRec1.json.tmp"
    blocker.mkdir()
    return blocker


def test_a_failed_reason_write_keeps_the_archive_and_the_typed_text(tmp_path):
    """判据 5：中文提示含「这次改动没存上」，盘上原档一个字节不变，界面不清空。"""
    build_archive(tmp_path)
    ctx = open_review(tmp_path)
    bridge.dispatch(ctx, "note.open", {"seq": 3, "editing": True})
    before = files_of(records_of(tmp_path))

    blocker = _block_write(tmp_path)
    with pytest.raises(KernelError) as exc:
        bridge.dispatch(ctx, "note.save", {"seq": 3, "text": REASON_NEW})

    assert exc.value.code == "ARCHIVE_FAILED"
    assert FAIL_PREFIX in exc.value.text, exc.value.text
    assert files_of(records_of(tmp_path)) == before, "写失败之后盘上原档一个字节不变"
    snap = lab.snapshot(ctx)
    assert reasons(snap)[2] == "", "内存里的理由不许改成没存上的那句"
    assert (snap["dialogs"]["note"] or {}) == {"seq": 3, "text": "", "editing": True}, \
        "界面要留着那个气泡（用户刚敲的字不清空）"

    blocker.rmdir()                                   # 占位一撤，同一次保存就成功
    bridge.dispatch(ctx, "note.save", {"seq": 3, "text": REASON_NEW})
    assert detail_of(tmp_path)["trades"][2]["reason"] == REASON_NEW
    assert reasons(lab.snapshot(ctx))[2] == REASON_NEW


def test_a_failed_annotation_write_rolls_back_the_chart_and_keeps_the_archive(tmp_path):
    """判据 5（标注那一半）：失败时图上回滚到写盘前的样子，盘上原档不变。"""
    build_archive(tmp_path)
    ctx = open_review(tmp_path)
    bridge.dispatch(ctx, "mark.annotation", {"index": 3, "text": ANNOT_TEXT})
    before_rows = lab.snapshot(ctx)["chart"]["annotations"]
    assert before_rows == [{"index": 3, "text": ANNOT_TEXT}]
    before = files_of(records_of(tmp_path))

    blocker = _block_write(tmp_path)
    with pytest.raises(KernelError) as exc:
        bridge.dispatch(ctx, "mark.annotation", {"index": 3, "text": STEP_TEXT})
    assert exc.value.code == "ARCHIVE_FAILED"
    assert FAIL_PREFIX in exc.value.text, exc.value.text
    assert files_of(records_of(tmp_path)) == before
    assert lab.snapshot(ctx)["chart"]["annotations"] == before_rows, \
        "图上不留没存上的字（回滚到写盘前）"

    blocker.rmdir()
    bridge.dispatch(ctx, "mark.annotation", {"index": 3, "text": STEP_TEXT})
    assert on_disk_annotations(tmp_path) == [(3, STEP_TEXT)]


def test_a_detail_turned_into_a_directory_is_a_chinese_failure(tmp_path):
    """判据 5 的另一种真造法：`jyRec1.json` 被顶成**同名目录**（读不出来 = 存不上）。"""
    build_archive(tmp_path)
    ctx = open_review(tmp_path)
    assert lab.snapshot(ctx)["chart"]["annotations"] == []      # 先把内存副本读出来
    path = records_of(tmp_path) / "jyRec1.json"
    path.unlink()
    path.mkdir()

    for cmd, args in (("mark.annotation", {"index": 3, "text": ANNOT_TEXT}),
                      ("note.save", {"seq": 3, "text": REASON_NEW})):
        with pytest.raises(KernelError) as exc:
            bridge.dispatch(ctx, cmd, dict(args))
        assert exc.value.code == "ARCHIVE_FAILED", cmd
        assert FAIL_PREFIX in exc.value.text, (cmd, exc.value.text)

    assert path.is_dir(), "被顶成目录的那一格不许被改回文件"
    snap = lab.snapshot(ctx)
    assert reasons(snap)[2] == "" and snap["chart"]["annotations"] == [], \
        "两次都没存上：内存与图上一个字都不许变"


# ---------------------------------------------------------------- 4 尺子 / 统计

def test_the_ruler_is_one_off_and_the_fourteen_stats_do_not_move(tmp_path):
    """判据 6/7：尺子退出重进就没了；改写理由与标注前后 14 项逐值相等。"""
    build_archive(tmp_path)
    ctx = open_review(tmp_path)
    before = dict(lab.snapshot(ctx)["settlement"]["full"])
    assert len(before) == 14, "判据说的「14 项」就是 settlement.full 这 14 个键"

    bars = lab.snapshot(ctx)["chart"]["bars"]
    bridge.dispatch(ctx, "mark.ruler", {"index1": 2, "price1": bars[2]["c"],
                                        "index2": 6, "price2": bars[6]["c"],
                                        "metric": "wave"})
    assert lab.snapshot(ctx)["chart"]["ruler"] is not None, "量完图上要有尺子"
    bridge.dispatch(ctx, "note.save", {"seq": 3, "text": REASON_NEW})
    bridge.dispatch(ctx, "mark.annotation", {"index": 3, "text": ANNOT_TEXT})

    after = lab.snapshot(ctx)["settlement"]["full"]
    assert set(after) == set(before), "14 项的键要一模一样"
    for key, value in before.items():
        assert after[key] == pytest.approx(value, abs=1e-9), key

    _ctx, snap = reopen(tmp_path)
    assert snap["chart"]["ruler"] is None, "尺子是一次性测量，不落盘"
    assert snap["chart"]["annotations"], "标注落盘了，重进还在"
    for key, value in before.items():
        assert snap["settlement"]["full"][key] == pytest.approx(value, abs=1e-9), key


# ---------------------------------------------------------------- 5 存档包

def test_the_pack_carries_reasons_and_annotations_to_another_directory(tmp_path):
    """判据 8：导出 → 导入到另一个目录，理由与标注都还在（跨设备不丢）。"""
    build_archive(tmp_path)
    ctx = open_review(tmp_path)
    bridge.dispatch(ctx, "note.save", {"seq": 3, "text": REASON_NEW})
    bridge.dispatch(ctx, "mark.annotation", {"index": 3, "text": ANNOT_TEXT})
    pack = tmp_path / "B1.zip"
    bridge.dispatch(ctx, "archive.export", {"id": "B1", "path": str(pack)})
    assert pack.is_file()

    with zipfile.ZipFile(pack) as bundle:
        names = set(bundle.namelist())
        assert {"manifest.json", "detail.json", "reasons.json"} <= names, names
        packed = json.loads(bundle.read("detail.json").decode("utf-8"))
        packed_reasons = json.loads(bundle.read("reasons.json").decode("utf-8"))
    assert [(row["index"], row["text"]) for row in packed.get("annotations") or ()] == \
        [(3, ANNOT_TEXT)], "包里要带标注"
    assert [row["reason"] for row in packed["trades"]][2] == REASON_NEW, "包里要带理由"
    assert any(row["reason"] == REASON_NEW for row in packed_reasons)

    other = tmp_path / "another-device"
    other.mkdir()
    ctx2 = lab.make_ctx(other)
    bridge.dispatch(ctx2, "archive.import", {"path": str(pack)})
    assert [row["id"] for row in lab.snapshot(ctx2)["home"]["archives"]] == ["B1"]
    bridge.dispatch(ctx2, "review.open", {"id": "B1"})
    snap = lab.snapshot(ctx2)
    assert reasons(snap)[2] == REASON_NEW, "导入之后理由还在"
    assert snap["chart"]["annotations"] == [{"index": 3, "text": ANNOT_TEXT}], "标注也还在"


# ---------------------------------------------------------------- 6 只写这一条

def test_each_edit_touches_only_this_record(tmp_path):
    """判据 9：不新增记录、不改编号、不动其它档的文件与 mtime、`history.ini` 一字不动。"""
    build_archive(tmp_path)                              # B1
    ctx = lab.make_ctx(tmp_path)
    lab.start_session(ctx, span_days=200, hide_date=True, hide_name=True)
    lab.advance(ctx, 3)
    bridge.dispatch(ctx, "archive.save", {})             # B2（跨度不同 → 新编号）
    bridge.dispatch(ctx, "train.finish", {"choice": "abandon"})
    records, record_num = archive.load_index(records_of(tmp_path))
    assert [row.number for row in records] == [2, 1] and record_num == 2

    others = {name: info for name, info in files_of(records_of(tmp_path)).items()
              if name != "jyRec1.json"}
    ini_before = (records_of(tmp_path) / "history.ini").read_bytes()

    reviewed = open_review(tmp_path, "B1")
    bridge.dispatch(reviewed, "note.save", {"seq": 3, "text": REASON_NEW})
    bridge.dispatch(reviewed, "mark.annotation", {"index": 3, "text": ANNOT_TEXT})

    after = files_of(records_of(tmp_path))
    assert {name: info for name, info in after.items() if name != "jyRec1.json"} == others, \
        "除了被改的这条明细，别的文件的 sha256 与 mtime 一个都不许变"
    assert (records_of(tmp_path) / "history.ini").read_bytes() == ini_before, \
        "history.ini 一个字节都不许动（不改编号、不新增记录）"
    records, record_num = archive.load_index(records_of(tmp_path))
    assert [row.number for row in records] == [2, 1] and record_num == 2
    assert detail_of(tmp_path, 2) == json.loads(
        (records_of(tmp_path) / "jyRec2.json").read_text("utf-8")), "B2 还在"


# ---------------------------------------------------------------- 7 结算屏「回看 K 线」

def test_the_settle_screen_review_also_writes_back_to_the_archive(tmp_path):
    """判据 1/2 的另一条入口：结算屏改理由/标注也要落回**刚存的那条档**（不许静默丢）。

    结算屏是 `reviewing` 但 `review.active=false`（没有 `review` 分区）：它靠结算里那次
    `archive.save` 绑在 `ctx` 上的档号认档（`bound_archive`）。14 项照旧不许变。
    """
    ctx = build_settled(tmp_path)
    snap = lab.snapshot(ctx)
    assert snap["phase"] == "reviewing"
    assert snap["review"]["active"] is False, "结算屏不是「从存档进的复盘」（判据要有意义）"
    assert [row["id"] for row in snap["home"]["archives"]] == ["B1"], "结算已经存了一条档"
    before = dict(snap["settlement"]["full"])
    assert len(before) == 14

    bridge.dispatch(ctx, "settle.jump", {})          # 「回看 K 线」按下的那一下
    bridge.dispatch(ctx, "note.save", {"seq": 2, "text": REASON_NEW})
    bridge.dispatch(ctx, "mark.annotation", {"index": 2, "text": ANNOT_TEXT})

    saved = detail_of(tmp_path)
    assert saved["trades"][1]["reason"] == REASON_NEW, \
        "结算屏改的理由只落在内存里（用户会以为存上了）"
    assert on_disk_annotations(tmp_path) == [(2, ANNOT_TEXT)], \
        "结算屏加的标注没写回存档"
    assert lab.snapshot(ctx)["review"]["active"] is False, "写回不改变「这是结算屏」这件事"

    after = lab.snapshot(ctx)["settlement"]["full"]
    for key, value in before.items():
        assert after[key] == pytest.approx(value, abs=1e-9), key

    bridge.dispatch(ctx, "review.exit", {})
    got = lab.snapshot(open_review(tmp_path))
    assert reasons(got)[1] == REASON_NEW, "退出再从存档进来，理由是新值"
    assert got["chart"]["annotations"] == [{"index": 2, "text": ANNOT_TEXT}]


def test_a_failed_write_on_the_settle_screen_rolls_back_too(tmp_path):
    """同一套 `_write_failed`：结算屏写失败也是中文提示 + 原档不变 + 内存不回退。"""
    ctx = build_settled(tmp_path)
    before = files_of(records_of(tmp_path))
    blocked = _block_write(tmp_path)
    with pytest.raises(KernelError) as exc:
        bridge.dispatch(ctx, "note.save", {"seq": 2, "text": REASON_NEW})
    assert exc.value.code == "ARCHIVE_FAILED"
    assert FAIL_PREFIX in exc.value.text, exc.value.text
    assert files_of(records_of(tmp_path)) == before
    assert reasons(lab.snapshot(ctx))[1] == "平一笔", "内存里那条理由不许改成没存上的那句"

    blocked.rmdir()
    bridge.dispatch(ctx, "note.save", {"seq": 2, "text": REASON_NEW})
    assert detail_of(tmp_path)["trades"][1]["reason"] == REASON_NEW


if __name__ == "__main__":  # pragma: no cover
    sys.stdout.reconfigure(encoding="utf-8")
    raise SystemExit(pytest.main([__file__, "-q", "-s"]))
