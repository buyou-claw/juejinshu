# -*- coding: utf-8 -*-
"""池子数只有一个真值：入库的生成物 `analysis/pool-counts.json`（票 02）。

现场：第 12 条以前「读不到 `cache/pool.json` 就现算活库」。1.0.0 回填期池子从 2,632 涨到
3,546，于是这条判据对**每一棵树**都红，全队的提交被它堵住，只能靠「只在这一条上
`--no-verify`」的临时授权过去 —— 门变成了环境（`retro-2026-12-05` spec 第 2 条）。

新口径（三句话）：

1. `tools/pool_build.py` 是唯一真源：它算池子、写运行期 `pool.json`（产品用），**并**写一份
   `analysis/pool-counts.json` 进仓库（随代码提交）—— 后者记着「这份数是在哪一版库上算的」；
2. `check_docs` 第 12 条**只跟这份生成物比**，不读活库、也不读 `cache/` —— 资源库怎么变都不
   影响门；要更新数字就重跑生成器、把生成物一起提交；
3. 生成物不在 / 坏了 → **红并指路**（先跑生成器再提交），不降级成「跳过」。

判据口径与 `analysis/check_docs.py` 第 12 条的注释同一份。
"""
from __future__ import annotations

import hashlib
import importlib.util
import json
import re
import sys
from pathlib import Path

import pytest

from analysis import check_docs

pytestmark = pytest.mark.gate

ROOT = Path(__file__).resolve().parents[2]
ARTIFACT = "analysis/pool-counts.json"
sys.stdout.reconfigure(encoding="utf-8")


# ---------------------------------------------------------------- 夹具


def _load_tool():
    """`tools/` 不是包：按文件路径装进来（与 `test_gen_tools_write.py` 同一套）。"""
    path = ROOT / "tools" / "pool_build.py"
    spec = importlib.util.spec_from_file_location("jjs_tools_pool_build_counts", path)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


@pytest.fixture()
def fresh_counts(monkeypatch):
    """把模块级的 `problems` / `checked` 换成本用例私有的，跑完自动换回去。"""
    monkeypatch.setattr(check_docs, "problems", [])
    monkeypatch.setattr(check_docs, "checked", 0)


class _FakeLib:
    """duck-typed 资源库：只给 `pool.build_pool()` 与生成物指纹要用的那几个面。

    入参表见 `juejinshu/domain/pool.py` 顶部（`stocks` / `minute_ranges` / `calendar_values` /
    `trade_day_last` / `meta` 都缺席即降级），文件面照 `ResourceLibrary` 的属性名给。
    """

    def __init__(self, root: Path, complete: list[str], truncated: list[str],
                 latest: int = 20260227, built_at: str = "2026-12-05T09:00:00"):
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)
        self.path = self.root
        self.latest = int(latest)
        self.built_at = built_at
        self.complete = list(complete)
        self.truncated = list(truncated)
        rows = [{"code": code, "name": code, "market": "sh" if code.startswith("sh") else "sz"}
                for code in self.complete + self.truncated]
        self.stocks_json = self.root / "stocks.json"
        self.stocks_json.write_text(json.dumps(rows, ensure_ascii=False), encoding="utf-8")
        self.meta_json = self.root / "meta.json"
        self.meta_json.write_text(json.dumps({"built_at": built_at}, ensure_ascii=False),
                                  encoding="utf-8")
        self.coverage_db = self.root / "coverage.db"
        self.coverage_db.write_bytes(b"fake-coverage-" + str(len(rows)).encode())
        self.progress_jsonl = self.root / "progress.jsonl"
        self.progress_jsonl.write_text('{"step": 1}\n{"step": 2}\n', encoding="utf-8")

    # -- `pool.build_pool()` 的入参面 --
    def stocks(self):
        return json.loads(self.stocks_json.read_text(encoding="utf-8"))

    def minute_ranges(self):
        table = {code: (19991230, self.latest) for code in self.complete}
        table.update({code: (19991230, 20250131) for code in self.truncated})
        return table

    def calendar_values(self):
        return [19991230, self.latest]

    def trade_day_last(self):
        return self.latest

    def meta(self):
        return {"built_at": self.built_at}


def _codes(prefix: str, count: int) -> list[str]:
    return ["%s%06d" % (prefix, 4 + i) for i in range(count)]


def _tree(tmp_path: Path) -> Path:
    """一棵只有 `docs/` 的树（生成物、运行期副本都由用例自己造）。"""
    (tmp_path / "docs").mkdir(parents=True, exist_ok=True)
    return tmp_path


def _doc(tree: Path, name: str, text: str) -> None:
    (tree / "docs" / name).write_text(text + "\n", encoding="utf-8")


def _build(tree: Path, lib: _FakeLib, tool=None) -> int:
    """在隔离目录里跑一次生成器：`--artifact` / `--out` 都指进 tmp，不碰仓库里那份。"""
    tool = tool or _load_tool()
    tool._find_lib = lambda explicit: lib                       # 不碰真库的四跳探测
    return tool.main(["--lib", str(lib.root),
                      "--out", str(tree / "cache" / "pool.json"),
                      "--artifact", str(tree / ARTIFACT)])


def _artifact(tree: Path) -> dict:
    return json.loads((tree / ARTIFACT).read_text(encoding="utf-8"))


# ---------------------------------------------------------------- 生成物本身


def test_the_artifact_records_the_count_the_excluded_list_and_the_library_state(tmp_path):
    """生成物要说清三件事：池子多大、排除了谁、这份数算在哪一版库上。"""
    tree = _tree(tmp_path)
    lib = _FakeLib(tmp_path / "lib", complete=_codes("sh", 120), truncated=_codes("sz", 20))

    assert _build(tree, lib) == 0
    payload = _artifact(tree)

    assert payload["pool"]["count"] == 120
    assert payload["pool"]["codes_sha256"]                       # 身份：哪 120 只
    assert payload["excluded"]["count"] == 20
    assert set(payload["excluded"]["items"]) == set(lib.truncated)
    assert payload["excluded"]["by_reason"] == {"minute_truncated": 20}
    assert payload["latest_trade_day"] == 20260227
    assert payload["generated_at"], "生成时间要落下来（缺了就只能靠人记）"

    state = payload["library"]
    # 评审 R1 的 S1：只留**目录名**，不留绝对路径 —— 这份文件进仓库，绝对路径就是把建池
    # 那台机器的私人目录提交上去（原来靠 `tools_scan_public.py` 的一条豁免兜着，等于防线空转）。
    assert state["dir"] == lib.root.name
    assert "path" not in state, "`library.path` 已改成 `library.dir`（schema 2）：绝对路径不许进生成物"
    assert state["meta_built_at"] == "2026-12-05T09:00:00"
    assert state["coverage_db_bytes"] == lib.coverage_db.stat().st_size
    assert state["coverage_db_sha256"] == hashlib.sha256(
        lib.coverage_db.read_bytes()).hexdigest(), "库换了版本要看得出来"
    assert state["stocks_json_sha256"] == hashlib.sha256(
        lib.stocks_json.read_bytes()).hexdigest()
    assert state["meta_json_sha256"] == hashlib.sha256(
        lib.meta_json.read_bytes()).hexdigest()
    assert state["progress_jsonl_lines"] == 2


def test_the_runtime_pool_json_is_still_written_for_the_product(tmp_path):
    """产品还要用运行期那份：生成器不能只写仓库里这份。"""
    tree = _tree(tmp_path)
    lib = _FakeLib(tmp_path / "lib", complete=_codes("sh", 120), truncated=_codes("sz", 20))

    assert _build(tree, lib) == 0
    runtime = json.loads((tree / "cache" / "pool.json").read_text(encoding="utf-8"))
    assert len(runtime["codes"]) == 120
    assert len(runtime["excluded"]) == 20


def test_a_second_run_keeps_the_bytes_identical(tmp_path):
    """同一版库连跑两次字节一致：`generated_at` 沿用旧戳，不跟着每次重写。"""
    tree = _tree(tmp_path)
    lib = _FakeLib(tmp_path / "lib", complete=_codes("sh", 120), truncated=_codes("sz", 20))

    assert _build(tree, lib) == 0
    stamped = _artifact(tree)
    stamped["generated_at"] = "2020-01-01T00:00:00+08:00"        # 一个显眼的旧戳
    (tree / ARTIFACT).write_text(json.dumps(stamped, ensure_ascii=False, indent=1) + "\n",
                                 encoding="utf-8")
    before = (tree / ARTIFACT).read_bytes()

    assert _build(tree, lib) == 0
    assert (tree / ARTIFACT).read_bytes() == before, "内容没变就不该重新盖戳"
    assert _artifact(tree)["generated_at"] == "2020-01-01T00:00:00+08:00"


def test_a_moved_library_makes_a_new_stamp_and_new_numbers(tmp_path):
    """库换了版本：数字跟着变，旧戳**不许**冒充新数。"""
    tree = _tree(tmp_path)
    older = _FakeLib(tmp_path / "older", complete=_codes("sh", 120),
                     truncated=_codes("sz", 20), built_at="2026-11-25T10:00:00")
    assert _build(tree, older) == 0
    before = _artifact(tree)
    before["generated_at"] = "2020-01-01T00:00:00+08:00"
    (tree / ARTIFACT).write_text(json.dumps(before, ensure_ascii=False, indent=1) + "\n",
                                 encoding="utf-8")

    newer = _FakeLib(tmp_path / "newer", complete=_codes("sh", 121),
                     truncated=_codes("sz", 19), built_at="2026-12-05T09:00:00")
    assert _build(tree, newer) == 0
    after = _artifact(tree)

    assert after["pool"]["count"] == 121 and after["excluded"]["count"] == 19
    assert after["library"]["dir"] == newer.root.name
    assert after["library"]["meta_built_at"] == "2026-12-05T09:00:00"
    assert after["generated_at"] != "2020-01-01T00:00:00+08:00", "换了库要重新盖戳"


def test_the_artifact_carries_only_a_portable_library_identity(tmp_path):
    """生成物里一个绝对路径都不许有（评审 R1 的 S1）。

    它入库，「私人绝对路径不许混进会进仓库的文件」这条防线对它**从第一天就该成立** ——
    修之前它靠 `analysis/tools_scan_public.py` 的 `POLICY` 里那条专门为它加的豁免过关，
    等于这道防线对自己的新生成物空转。定位够用：目录名 + 三个文件的 sha256 / 规模。
    """
    tree = _tree(tmp_path)
    lib = _FakeLib(tmp_path / "elsewhere" / "resource_lib",
                   complete=_codes("sh", 120), truncated=_codes("sz", 20))

    assert _build(tree, lib) == 0
    text = (tree / ARTIFACT).read_text(encoding="utf-8")

    assert lib.root.name == "resource_lib" and '"dir": "resource_lib"' in text
    assert str(lib.root) not in text, "生成物里混进了建池那台机器的绝对路径"
    assert str(tmp_path) not in text
    assert not re.search(r"[A-Za-z]:[\\/]", text), "生成物里出现了盘符路径"


def test_the_checked_in_artifact_is_portable_too():
    """真仓库里那份也一样：没有盘符路径、只有目录名与指纹（S1 的落地判据）。"""
    text = (ROOT / ARTIFACT).read_text(encoding="utf-8")
    payload = json.loads(text)
    assert not re.search(r"[A-Za-z]:[\\/]", text), "入库生成物里出现了盘符路径"
    assert payload["library"]["dir"] and "\\" not in payload["library"]["dir"]
    assert "path" not in payload["library"]


# ---------------------------------------------------------------- 门只认生成物


def test_the_docs_gate_reads_the_count_from_the_artifact_not_the_runtime_copy(tmp_path, fresh_counts):
    """`cache/pool.json` 是运行期副本：门不读它（库怎么变都不该影响门）。

    文档里两半说法都写上（池子数 + 排除数）：第 12 条的两半各自要求「至少扫到一处」，
    只写一半会让另一半按空转判红（评审 R1 的 S2）。
    """
    tree = _tree(tmp_path)
    # 排除数取三位数：`POOL_EXCLUDED` 只认 `[0-9][0-9,]{2,5}`（池子/排除都是几百只量级），
    # 两位数的夹具造不出能被扫到的说法。
    lib = _FakeLib(tmp_path / "lib", complete=_codes("sh", 120), truncated=_codes("sz", 120))
    assert _build(tree, lib) == 0
    _doc(tree, "01-功能对照表.md", "训练池 **120 只**，排除 120 只")
    (tree / "cache" / "pool.json").write_text(
        json.dumps({"codes": [{"code": "sh600004"}, {"code": "sz000002"}]}), encoding="utf-8")

    assert check_docs.pool_size(tree) == 120
    check_docs.check_pool_counts(tree)
    assert check_docs.problems == []


def test_a_missing_artifact_is_red_and_points_at_the_generator(tmp_path, fresh_counts):
    """没有生成物 → 红并指路（「先跑生成器再提交」），不降级成「跳过」。"""
    tree = _tree(tmp_path)
    _doc(tree, "01-功能对照表.md", "训练池 **120 只**")

    check_docs.check_pool_counts(tree)

    assert len(check_docs.problems) == 1, "一处缺陷一条红"
    item = check_docs.problems[0]
    assert ARTIFACT in item
    assert "python tools\\pool_build.py" in item, "要写清先跑哪条命令"
    assert "git add" in item or "提交" in item, "还要说清那份要提交"


def test_a_corrupt_artifact_is_red_and_not_silently_skipped(tmp_path, fresh_counts):
    """生成物坏了（被手改掉一个键）也是红 —— 静默跳过等于没有这道防线。"""
    tree = _tree(tmp_path)
    (tree / "analysis").mkdir(parents=True, exist_ok=True)
    (tree / ARTIFACT).write_text(json.dumps({"pool": {}, "excluded": {"count": 0}}),
                                 encoding="utf-8")
    _doc(tree, "01-功能对照表.md", "训练池 **120 只**")

    check_docs.check_pool_counts(tree)

    assert len(check_docs.problems) == 1
    assert "修法" in check_docs.problems[0]


def test_a_wrong_pool_claim_names_the_file_the_line_and_the_number_to_use(tmp_path, fresh_counts):
    """错一位就红：点名文件 + 行号 + 「改成几」。

    排除数那半也写对（100 只），这棵树就只该有一条红 —— 别让「另一半空转」混进这条判据。
    """
    tree = _tree(tmp_path)
    lib = _FakeLib(tmp_path / "lib", complete=_codes("sh", 120), truncated=_codes("sz", 100))
    assert _build(tree, lib) == 0
    _doc(tree, "01-功能对照表.md", "# 表\n\n训练池 **121 只**，排除 100 只")

    check_docs.check_pool_counts(tree)

    named = [item for item in check_docs.problems if "docs/01-功能对照表.md:3" in item]
    assert len(named) == 1, "要点名文件与行：%s" % check_docs.problems
    assert "改成 120" in named[0], "失败文案仍要给出「改成几」"


def test_a_wrong_excluded_claim_names_the_file_and_the_number_to_use(tmp_path, fresh_counts):
    """「排除 N 只」同口径：对着生成物的 `excluded.count` 判。"""
    tree = _tree(tmp_path)
    lib = _FakeLib(tmp_path / "lib", complete=_codes("sh", 120), truncated=_codes("sz", 120))
    assert _build(tree, lib) == 0
    _doc(tree, "04-v1口径速查.md", "训练池 **120 只**，排除 121 只")

    check_docs.check_pool_counts(tree)

    named = [item for item in check_docs.problems if "docs/04-v1口径速查.md:1" in item]
    assert len(named) == 1, "要点名文件与行：%s" % check_docs.problems
    assert "改成 120" in named[0]


def test_the_library_moving_on_does_not_move_the_gate_until_the_artifact_is_rebuilt(tmp_path, fresh_counts):
    """票面的第三条判据：旧生成物 + 变了的库 → 门仍按生成物判；重跑生成物 → 门跟着新数。

    两只假库的**排除数相同**（100），只有池子数从 120 变 119 —— 这条用例问的是「门跟生成物
    还是跟活库」，别让排除数也一起变，那会把两个判据混在一条红里。
    """
    tree = _tree(tmp_path)
    older = _FakeLib(tmp_path / "older", complete=_codes("sh", 120), truncated=_codes("sz", 100))
    assert _build(tree, older) == 0
    _doc(tree, "01-功能对照表.md", "训练池 **120 只**，排除 100 只")
    check_docs.check_pool_counts(tree)
    assert check_docs.problems == [], "库变了但生成物没变 —— 门不许自己变红"

    newer = _FakeLib(tmp_path / "newer", complete=_codes("sh", 119), truncated=_codes("sz", 100))
    assert _build(tree, newer) == 0            # 重跑生成物 = 换真值
    check_docs.problems.clear()                # 重来一次判决
    check_docs.check_pool_counts(tree)
    named = [item for item in check_docs.problems if "docs/01-功能对照表.md:1" in item]
    assert len(named) == 1, check_docs.problems
    assert "改成 119" in named[0]


# ---------------------------------------------------------------- 真仓库那一份


def test_the_three_doc_places_are_on_the_scan_surface_and_agree_with_the_artifact():
    """三处池子说法（功能对照表 / 口径速查 / 术语表）都在扫描面上，且等于生成物的数。

    这条盯的是「扫不到就等于没有」：`docs/01` 曾经写成 `stocks.json 3,789 只 → 训练池 …`，
    那个 `→` 是 `POOL_SKIP` 的历史标记，整行会被跳过 —— 数写错了也不会红。
    """
    payload, problem = check_docs.pool_counts_artifact(check_docs.ROOT)
    assert payload is not None, "仓库里必须有一份生成物（%s）" % problem
    expected = payload["pool"]["count"]
    claims = check_docs.pool_claims(check_docs.ROOT)
    places = {"docs/01-功能对照表.md", "docs/04-v1口径速查.md", "GLOSSARY.md"}
    seen = {rel for rel, _line, _value in claims if rel in places}
    assert seen == places, "这三处都要扫得到（实际 %s）" % sorted(seen)
    assert [item for item in claims if item[0] in places and item[2] != expected] == []
