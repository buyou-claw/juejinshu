# -*- coding: utf-8 -*-
"""`check_docs` 第 14 条的牙齿：读数表里点名的报告必须在，不在就指名那一行。

为什么单独一个文件：`test_check_docs.py` 整模块声明 `domain` 层（纯口径），第 14 条判的却是
**门的文档侧判据**，按 `docs/05` §4「层由行为定」属于 `gate` 层（`teeth` 车道跑
`-m "gate and not slow"`）。这里全是不起内核、不碰浏览器的纯逻辑，在 `tmp_path` 里造表。

判据口径（与 `check_docs` 第 14 条的注释同一份）：
1. 只看**表头含「读数」或「证据」**的 markdown 表 —— 正文里的路径、表头别的表都不算；
2. 只认 `analysis/reports/<名字>.json` 这种具体文件名 —— 目录 / 通配 / `<journey>` 占位 /
   `.png` 截图都不算；
3. 只查路径，不查内容。
"""
from __future__ import annotations

import sys

import pytest

from analysis import check_docs

pytestmark = pytest.mark.gate

sys.stdout.reconfigure(encoding="utf-8")


@pytest.fixture()
def fresh_counts(monkeypatch):
    """把模块级的 `problems` / `checked` 换成本用例私有的，跑完自动换回去。"""
    monkeypatch.setattr(check_docs, "problems", [])
    monkeypatch.setattr(check_docs, "checked", 0)


def _row(*cells: str) -> str:
    return "| " + " | ".join(cells) + " |"


# ---- 纯函数：哪一行算「点名的报告」----------------------------------------


def test_a_readings_table_names_its_reports():
    """最正的那张表：读数列里的具体 `.json` 被逐条点名，行号是文件里的真行号。"""
    text = "\n".join([
        "# 标题",
        "",
        _row("要回答的问题", "命令", "读数"),
        _row("---", "---", "---"),
        _row("冷启动", "`python analysis\\tablet_lab.py --timing`",
             "`analysis/reports/embedded-timing.json`"),
        _row("反证", "`python analysis\\embedded_evidence.py`",
             "`analysis/reports/embedded-counter-proof.json`"),
    ])
    claims, rows = check_docs.scan_report_claims(text)
    assert claims == [(5, "analysis/reports/embedded-timing.json"),
                      (6, "analysis/reports/embedded-counter-proof.json")]
    assert rows == 4, "表头 + 分隔行 + 两行数据"


def test_an_evidence_column_also_makes_it_a_readings_table():
    """「真机读数」那张表的表头是 `| 项 | 读数 | 证据 |`：证据列同样要点名。"""
    text = "\n".join([
        _row("项", "读数", "证据"),
        _row("---", "---", "---"),
        _row("几何环", "14.5 s 绿", "`analysis/reports/tablet-device-embedded.json`"),
    ])
    claims, _rows = check_docs.scan_report_claims(text)
    assert claims == [(3, "analysis/reports/tablet-device-embedded.json")]


def test_directories_wildcards_placeholders_and_png_are_not_claims():
    """目录 / 通配 / `<journey>` 占位 / 截图都不是「点名的一份证据」，一个都不许判红。"""
    text = "\n".join([
        _row("项", "读数", "证据"),
        _row("---", "---", "---"),
        _row("现场", "见 `analysis/reports/fail/`", "`analysis/reports/journey/`"),
        _row("汇总", "`analysis/reports/*.json`",
             "`analysis/reports/tablet-journey-embedded-<journey>.json`"),
        _row("截图", "`analysis/reports/embedded-timing.png`", "`analysis/reports/gate.json`"),
    ])
    claims, _rows = check_docs.scan_report_claims(text)
    assert [path for _line, path in claims] == ["analysis/reports/gate.json"], \
        "只留那个真的具体文件名"


def test_prose_and_tables_without_a_readings_head_are_not_scanned():
    """正文里的路径（「读数落 …」）与表头不含读数/证据的表不查 —— 否则通配和目录全判红。"""
    text = "\n".join([
        "读数落 `analysis/reports/not-a-table.json`（这是一句叙述，不是读数行）。",
        "",
        _row("车道", "干什么", "预算"),
        _row("---", "---", "---"),
        _row("docs", "文档", "1.4 s（现场 `analysis/reports/ghost.json`）"),
    ])
    assert check_docs.scan_report_claims(text) == ([], 0)


def test_missing_reports_uses_the_injected_exists():
    """存在性判断是注入的：同一个 claims，换一个 `exists` 就换一个结论。"""
    claims = [(3, "analysis/reports/a.json"), (4, "analysis/reports/b.json")]
    assert check_docs.missing_reports(claims, lambda path: path.endswith("a.json")) == [
        (4, "analysis/reports/b.json")]


# ---- 判据接线：不在要红、指名行号与路径；空转要留下话 ----------------------


def _docs_with(text: str, root):
    (root / "docs").mkdir(parents=True, exist_ok=True)
    (root / "docs" / "05-测试框架.md").write_text(text + "\n", encoding="utf-8")
    return root / "analysis" / "reports"


def test_a_missing_report_is_red_naming_the_line_and_path(tmp_path, fresh_counts):
    """表里点了一个不存在的报告 → 一条红，行号、路径、原文、修法四样都在。"""
    text = "\n".join([
        _row("要回答的问题", "命令", "读数"),
        _row("---", "---", "---"),
        _row("冷启动", "`tablet_lab --timing`", "`analysis/reports/embedded-timing.json`"),
        _row("断网", "`embedded_evidence --airplane`", "`analysis/reports/ghost-report.json`"),
    ])
    reports = _docs_with(text, tmp_path)
    reports.mkdir(parents=True)
    (reports / "embedded-timing.json").write_text("{}\n", encoding="utf-8")

    check_docs.check_reports(tmp_path)

    assert len(check_docs.problems) == 1, "一处缺陷一条红，不叠汇总"
    item = check_docs.problems[0]
    assert "docs/05-测试框架.md:4" in item, "必须指名是哪一行"
    assert "analysis/reports/ghost-report.json" in item, "必须指名是哪个路径"
    assert "embedded_evidence --airplane" in item, "把那一行原文抄进证据"
    assert "修法" in item
    assert check_docs.checked == 1


def test_two_missing_reports_are_both_named(tmp_path, fresh_counts):
    """两处都缺 → 两条红，各点各的行（别只报第一条就收工）。"""
    text = "\n".join([
        _row("项", "读数", "证据"),
        _row("---", "---", "---"),
        _row("甲", "1", "`analysis/reports/a.json`"),
        _row("乙", "2", "`analysis/reports/b.json`"),
    ])
    _docs_with(text, tmp_path).mkdir(parents=True)

    check_docs.check_reports(tmp_path)

    assert len(check_docs.problems) == 2
    assert ":3" in check_docs.problems[0] and "a.json" in check_docs.problems[0]
    assert ":4" in check_docs.problems[1] and "b.json" in check_docs.problems[1]


def test_every_named_report_present_is_one_green_check(tmp_path, fresh_counts):
    """都在且都入库 → 零 problems，结算成一条通过（条数要数得到它）。"""
    text = "\n".join([
        _row("项", "读数", "证据"),
        _row("---", "---", "---"),
        _row("甲", "1", "`analysis/reports/a.json`"),
    ])
    reports = _docs_with(text, tmp_path)
    reports.mkdir(parents=True)
    (reports / "a.json").write_text("{}\n", encoding="utf-8")

    check_docs.check_reports(tmp_path, tracked={"analysis/reports/a.json"})

    assert check_docs.problems == []
    assert check_docs.checked == 1


def test_a_report_on_disk_but_not_in_git_is_red(tmp_path, fresh_counts):
    """盘上有、`git ls-files` 里没有 → 红（评审 R1 §11）：未入库的报告不是证据。

    判据以前是 `is_file()`：本地跑出来一份、忘了 `git add`，这条照样绿 —— 而那份报告
    换个 clone 就不在了。「入库了没有」与第 10 条同一个来源。
    """
    text = "\n".join([
        _row("项", "读数", "证据"),
        _row("---", "---", "---"),
        _row("甲", "1", "`analysis/reports/a.json`"),
    ])
    reports = _docs_with(text, tmp_path)
    reports.mkdir(parents=True)
    (reports / "a.json").write_text("{}\n", encoding="utf-8")     # 盘上有

    check_docs.check_reports(tmp_path, tracked=set())              # 但没入库

    assert len(check_docs.problems) == 1, "一处缺陷一条红"
    item = check_docs.problems[0]
    assert "analysis/reports/a.json" in item and "没入库" in item
    assert "git add" in item, "修法要能照着做"
    assert check_docs.checked == 1


def test_missing_and_untracked_are_reported_as_two_different_things(tmp_path, fresh_counts):
    """「不在盘上」与「在盘上没入库」是两种缺陷，各报各的（修法不一样）。"""
    text = "\n".join([
        _row("项", "读数", "证据"),
        _row("---", "---", "---"),
        _row("甲", "1", "`analysis/reports/ghost.json`"),
        _row("乙", "2", "`analysis/reports/on-disk.json`"),
    ])
    reports = _docs_with(text, tmp_path)
    reports.mkdir(parents=True)
    (reports / "on-disk.json").write_text("{}\n", encoding="utf-8")

    check_docs.check_reports(tmp_path, tracked=set())

    assert len(check_docs.problems) == 2, check_docs.problems
    assert "不存在" in check_docs.problems[0] and "ghost.json" in check_docs.problems[0]
    assert "没入库" in check_docs.problems[1] and "on-disk.json" in check_docs.problems[1]


def test_no_claims_is_green_and_says_it_skipped(tmp_path, fresh_counts, capsys):
    """空转不许静默：没有读数表也要能读到「没扫到读数表路径，第14条跳过」。"""
    _docs_with("# 这一节没有表\n", tmp_path)

    check_docs.check_reports(tmp_path)

    assert check_docs.problems == []
    assert check_docs.checked == 1
    out = capsys.readouterr().out
    assert "没扫到读数表路径" in out
    assert "第14条跳过" in out


def test_missing_docs05_is_not_a_red(tmp_path, fresh_counts, capsys):
    """文档被改名/删了不是这条判据的事（别的检查管它），这里只跳过。"""
    check_docs.check_reports(tmp_path)
    assert check_docs.problems == []
    assert check_docs.checked == 1
    assert "第14条跳过" in capsys.readouterr().out


# ---- 真实仓库：§12.8 与「真机读数」两张表今天全绿 --------------------------


def test_the_shipped_readings_tables_are_all_green():
    """真 `docs/05`：两张读数表一共 13 处具体路径，都在仓库里**且已入库**。"""
    text = (check_docs.ROOT / "docs" / "05-测试框架.md").read_text(encoding="utf-8")
    claims, rows = check_docs.scan_report_claims(text)
    assert rows >= 20, "§12.8 的读数表 + 真机读数表，行数不该这么少（表头写法变了？）"
    assert len(claims) >= 13, "读数表里的具体路径少于 13 处（被改写成通配了？）"
    missing = check_docs.missing_reports(
        claims, lambda path: (check_docs.ROOT / path).is_file())
    assert missing == [], "读数表点名了不存在的报告：%r" % (missing,)
    tracked = check_docs.tracked_files(check_docs.ROOT)
    assert tracked is not None, "这不是 git 仓库？第 14 条要靠 `git ls-files`"
    assert check_docs.untracked_reports(claims, tracked) == [], (
        "读数表点名了没入库的报告：%r" % (check_docs.untracked_reports(claims, tracked),))
