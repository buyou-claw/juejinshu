# -*- coding: utf-8 -*-
"""小规模池 10 只（票 05；`docs/08` §3、`docs/04` §1.1）。

契约（独立于实现，来自 `docs/08` §3）：

```
smoke.json   {"seed": 42, "codes": ["...", ...]}      # 10 只，全部来自 pool.json
```

票面三条 checkbox：

1. 连续开 20 局，票都在 `smoke.json` 的 10 只里；
2. 换 seed 重新生成后名单跟着变，且同样可复现（同一 seed 两次生成字节一致）；
3. 10 只全部来自 `pool.json`，不与 `excluded` 交集。

抽票开关是环境变量 `JJS_POOL`（`full` 默认 / `smoke`），**不改界面、不进 settings**
（`docs/04` §1.1）：未设或 `full` 时抽票行为与加开关之前一字不差。

本文件先用假资源库钉形状与开关，再拿真资源库跑 20 局开局、跑一次真生成器。
"""
from __future__ import annotations

import hashlib
import json
import random
import subprocess
import sys
from pathlib import Path

import pytest

from juejinshu.core import paths
from juejinshu.data.pack import Bar
from juejinshu.domain import blind, pool

from v1_golden import LIB_PATH, requires_lib

pytestmark = pytest.mark.domain

ROOT = Path(__file__).resolve().parents[2]
TOOL = ROOT / "tools" / "smoke_build.py"
SPAN = 313                 # docs/04 §1：默认跨度（交易日）
SEED = 42                  # docs/08 §3：固定 seed
COUNT = 10                 # docs/08 §3：10 只
LATEST = 20260227          # 资源库 calendar / coverage 的末日


# ---------------------------------------------------------------- 假资源库

def bars_of(n: int, start_date: int = 20000104) -> list[Bar]:
    """造 n 根连续日线（选段只用长度与 `trading_days`，日期只要升序）。"""
    import datetime

    out: list[Bar] = []
    day = datetime.date(start_date // 10000, (start_date // 100) % 100, start_date % 100)
    for i in range(n):
        price = 10.0 + i * 0.01
        date = day.year * 10000 + day.month * 100 + day.day
        out.append(Bar(date, 0, price, price + 0.1, price - 0.1, price, 1000.0,
                       9.99 + i * 0.01, 1))
        day += datetime.timedelta(days=1)
    return out


class SmokeLib:
    """抽票入参面：`stocks()` / `minute_ranges()` / `calendar_values()` / `daily_bars()`。"""

    def __init__(self, codes, minute=None, bars=None):
        self._codes = list(codes)
        self._minute = dict(minute or {})
        self._bars = dict(bars or {})

    def stocks(self):
        return [{"code": code, "name": code, "market": code[:2]} for code in self._codes]

    def minute_ranges(self):
        return dict(self._minute)

    def calendar_values(self):
        return [20000104, LATEST]

    def daily_bars(self, code):
        return list(self._bars.get(code, []))


def full_lib(*codes: str, bars: int = 1200) -> SmokeLib:
    """全部分钟完整的一批票（每只都够装下 313 个交易日的日线）。"""
    return SmokeLib(codes,
                    minute={code: (20030428, LATEST) for code in codes},
                    bars={code: bars_of(bars) for code in codes})


def ten_codes(start: int = 600000, n: int = 30) -> list[str]:
    return ["sh%06d" % (start + i) for i in range(n)][:n]


# ---------------------------------------------------------------- 1 载荷与可复现

def test_smoke_payload_is_seed_then_codes_with_exactly_ten():
    """`docs/08` §3 的字段名逐字照抄：两个键、seed 在前、codes 正好 10 只。"""
    payload = pool.build_smoke(ten_codes(), seed=SEED, count=COUNT)
    assert list(payload) == ["seed", "codes"]
    assert payload["seed"] == SEED
    assert len(payload["codes"]) == COUNT
    assert len(set(payload["codes"])) == COUNT
    assert set(payload["codes"]) <= set(ten_codes())


def test_same_seed_produces_the_same_bytes():
    """同一 seed 两次生成字节一致（票面判据「同样可复现」）。"""
    first = pool.smoke_text(pool.build_smoke(ten_codes(), seed=SEED, count=COUNT))
    second = pool.smoke_text(pool.build_smoke(ten_codes(), seed=SEED, count=COUNT))
    assert first == second
    assert hashlib.sha256(first.encode("utf-8")).hexdigest() == \
        hashlib.sha256(second.encode("utf-8")).hexdigest()


def test_another_seed_changes_the_ten():
    """换 seed 名单跟着变（票面判据「换 seed 后名单跟着变」），且仍是池子里的 10 只。"""
    pool_codes = ten_codes()
    base = pool.build_smoke(pool_codes, seed=SEED, count=COUNT)
    other = pool.build_smoke(pool_codes, seed=7, count=COUNT)
    assert other["seed"] == 7
    assert other["codes"] != base["codes"]
    assert len(other["codes"]) == COUNT and len(set(other["codes"])) == COUNT
    assert set(other["codes"]) <= set(pool_codes)


def test_a_pool_smaller_than_the_quota_yields_the_whole_pool():
    """池子不足 10 只时给池子里全部（不补、不编）；重复代码只算一次。"""
    payload = pool.build_smoke(["sh600000", "sh600004", "sh600000"], seed=SEED, count=COUNT)
    assert payload["codes"] == ["sh600000", "sh600004"]


# ---------------------------------------------------------------- 2 抽票开关

@pytest.fixture
def data_root(tmp_path, monkeypatch):
    """把运行期数据根指到临时目录（`smoke.json` 落在这里，不碰仓库 `cache\\`）。"""
    monkeypatch.setenv("JJS_ROOT", str(tmp_path))
    monkeypatch.delenv("JJS_DATA_ROOT", raising=False)
    monkeypatch.delenv(pool.SOURCE_ENV, raising=False)
    return tmp_path


def write_smoke(root: Path, codes, seed: int = SEED) -> Path:
    path = root / "smoke.json"
    path.write_text(pool.smoke_text(pool.build_smoke(codes, seed=seed, count=len(codes))),
                    encoding="utf-8")
    return path


def test_default_source_is_the_full_pool(data_root):
    """`JJS_POOL` 未设 → 池子就是全量池（与加开关之前一字不差）。"""
    lib = full_lib(*ten_codes(n=30))
    assert pool.active_codes(lib) == pool.codes(lib) == ten_codes(n=30)


def test_explicit_full_source_matches_pool_codes(data_root, monkeypatch):
    """`JJS_POOL=full` 与未设完全等价（显式写 full 是允许的）。"""
    monkeypatch.setenv(pool.SOURCE_ENV, "full")
    lib = full_lib(*ten_codes(n=30))
    assert pool.active_codes(lib) == pool.codes(lib)


def test_unknown_source_value_falls_back_to_full(data_root, monkeypatch):
    """写错的值（大小写/拼错/空）一律当 `full`：开关不许把抽票弄坏。"""
    lib = full_lib(*ten_codes(n=30))
    for value in ("Smoke", "smoke2", "", "  "):
        monkeypatch.setenv(pool.SOURCE_ENV, value)
        assert pool.active_codes(lib) == pool.codes(lib), f"JJS_POOL={value!r}"
    monkeypatch.setenv(pool.SOURCE_ENV, " SMOKE ")
    assert pool.source() == "smoke", "大小写与空白不影响识别"


def test_smoke_switch_narrows_the_picks_to_the_file(data_root, monkeypatch):
    """`JJS_POOL=smoke` → 抽票只在 `smoke.json` 那 10 只里（票面判据：连开 20 局都在里面）。"""
    lib = full_lib(*ten_codes(n=40))                 # 全量池 40 只
    chosen = pool.build_smoke(pool.codes(lib), seed=SEED, count=COUNT)["codes"]
    ten = write_smoke(data_root, chosen)
    allowed = set(json.loads(ten.read_text(encoding="utf-8"))["codes"])
    assert allowed == set(chosen)
    monkeypatch.setenv(pool.SOURCE_ENV, "smoke")
    assert set(pool.active_codes(lib)) == allowed
    seen = {blind.pick(lib, SPAN, random.Random(seed)).symbol for seed in range(20)}
    assert seen <= allowed, f"抽到了名单外的票：{sorted(seen - allowed)}"


def test_smoke_entries_that_left_the_pool_are_ignored(data_root, monkeypatch):
    """`smoke.json` 陈旧（里面有一只已经不在池子）→ 只认还在池子里的，抽不到那只。"""
    lib = full_lib(*ten_codes(n=20))
    stale = pool.codes(lib)[:3] + ["sh999999"]       # 最后一只不在池子里
    write_smoke(data_root, stale)
    monkeypatch.setenv(pool.SOURCE_ENV, "smoke")
    assert set(pool.active_codes(lib)) == set(pool.codes(lib)[:3])
    seen = {blind.pick(lib, SPAN, random.Random(seed)).symbol for seed in range(20)}
    assert "sh999999" not in seen


def test_missing_smoke_json_falls_back_to_the_full_pool(data_root, monkeypatch):
    """`JJS_POOL=smoke` 但文件还没生成 → 退回全量池，不抛（开关不该让产品开不了局）。"""
    monkeypatch.setenv(pool.SOURCE_ENV, "smoke")
    lib = full_lib(*ten_codes(n=20))
    assert not (data_root / "smoke.json").exists()
    assert pool.active_codes(lib) == pool.codes(lib)
    assert blind.pick(lib, SPAN, random.Random(1)).symbol in set(pool.codes(lib))


def test_broken_smoke_json_falls_back_to_the_full_pool(data_root, monkeypatch):
    """坏文件（半截 JSON / codes 不是列表）同样退回全量池。"""
    monkeypatch.setenv(pool.SOURCE_ENV, "smoke")
    lib = full_lib(*ten_codes(n=20))
    path = data_root / "smoke.json"
    for bad in ("{not json", '{"seed": 42, "codes": "sh600000"}', '{"codes": [1, null]}'):
        path.write_text(bad, encoding="utf-8")
        assert pool.active_codes(lib) == pool.codes(lib), bad


# ---------------------------------------------------------------- 3 生成器

def run_tool(*args: str) -> subprocess.CompletedProcess:
    """跑一次 `tools\\smoke_build.py`（CLI 是对外契约，按外部进程验）。"""
    return subprocess.run([sys.executable, str(TOOL), *args], cwd=str(ROOT),
                          capture_output=True, text=True, encoding="utf-8", timeout=120)


def sha256_of(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def write_pool_json(lib, path: Path) -> dict:
    """按 `docs/08` §3 的四个键写一份 `pool.json`（生成器的唯一输入）。"""
    payload = pool.build_pool(lib)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    return payload


def pool_with_excluded():
    """40 只完整票 + 2 只分钟止于 2001（必须出现在 `excluded` 里）。"""
    complete = ten_codes(n=40)
    legacy = ["sh600900", "sh600901"]
    minute = {code: (20030428, LATEST) for code in complete}
    minute.update({code: (20000104, 20011231) for code in legacy})
    return SmokeLib(complete + legacy, minute=minute)


def test_generator_writes_the_contracted_file_inside_the_pool(tmp_path):
    """生成器的输出照 `docs/08` §3：`{"seed": 42, "codes": [...10 只...]}`，全在池子里。

    票面判据第 3 条：10 只全部来自 `pool.json`，与被排除的票**无交集**。
    """
    lib = pool_with_excluded()
    write_pool_json(lib, tmp_path / "pool.json")
    pool_json = tmp_path / "pool.json"
    out = tmp_path / "smoke.json"
    done = run_tool("--pool", str(pool_json), "--out", str(out))
    assert done.returncode == 0, done.stdout + done.stderr

    payload = json.loads(out.read_text(encoding="utf-8"))
    assert list(payload) == ["seed", "codes"]
    assert payload["seed"] == SEED
    assert len(payload["codes"]) == COUNT
    stored = pool_json_payload(pool_json)
    pool_set = {row["code"] for row in stored["codes"]}
    excluded = {row["code"] for row in stored["excluded"]}
    assert set(payload["codes"]) <= pool_set
    assert set(payload["codes"]) & excluded == set(), "被排除的票混进了小规模池"


def pool_json_payload(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def test_generator_is_idempotent_and_check_detects_drift(tmp_path):
    """同一 seed 两次生成字节一致（两个 SHA256 相同）；`--check` 判漂移，退出码照抄 0/1。"""
    lib = pool_with_excluded()
    write_pool_json(lib, tmp_path / "pool.json")
    pool_json = tmp_path / "pool.json"
    out = tmp_path / "smoke.json"

    first = run_tool("--pool", str(pool_json), "--out", str(out))
    assert first.returncode == 0, first.stdout + first.stderr
    hash_one = sha256_of(out)
    second = run_tool("--pool", str(pool_json), "--out", str(out))
    assert second.returncode == 0, second.stdout + second.stderr
    assert sha256_of(out) == hash_one, "同一 seed 两次生成必须字节一致"
    assert run_tool("--pool", str(pool_json), "--out", str(out), "--check").returncode == 0


def test_generator_seed_flag_moves_the_ten_and_check_notices(tmp_path):
    """换 seed → 名单变；`--check` 用新 seed 一致、用老 seed 报不一致（票面判据第 2 条）。"""
    lib = pool_with_excluded()
    write_pool_json(lib, tmp_path / "pool.json")
    pool_json = tmp_path / "pool.json"
    out = tmp_path / "smoke.json"
    assert run_tool("--pool", str(pool_json), "--out", str(out)).returncode == 0
    before = json.loads(out.read_text(encoding="utf-8"))["codes"]

    done = run_tool("--pool", str(pool_json), "--out", str(out), "--seed", "7")
    assert done.returncode == 0, done.stdout + done.stderr
    after = json.loads(out.read_text(encoding="utf-8"))
    assert after["seed"] == 7
    assert set(after["codes"]) != set(before), "换了 seed 名单必须跟着变"
    assert run_tool("--pool", str(pool_json), "--out", str(out),
                    "--seed", "7", "--check").returncode == 0
    assert run_tool("--pool", str(pool_json), "--out", str(out),
                    "--seed", str(SEED), "--check").returncode == 1


def test_generator_refuses_a_missing_pool_json(tmp_path):
    """没有 `pool.json` 时说清先跑 pool_build，退出码 2（与 pool_build 同一套约定）。"""
    done = run_tool("--pool", str(tmp_path / "nope.json"), "--out", str(tmp_path / "smoke.json"))
    assert done.returncode == 2
    assert "pool_build" in (done.stdout + done.stderr)


# ---------------------------------------------------------------- 4 真库

@requires_lib
def test_twenty_random_opens_stay_inside_the_smoke_ten(data_root, monkeypatch):
    """票面判据第 1 条：真库连开 20 局，票都在 `smoke.json` 的 10 只里。

    名单由真池子现算（与 `pool.json` 同一口径），落进临时数据根 —— 不写仓库 `cache\\`。
    """
    from juejinshu.data.resource import ResourceLibrary

    lib = ResourceLibrary(LIB_PATH)
    payload = pool.build_pool(lib)
    pool_set = [row["code"] for row in payload["codes"]]
    excluded = {row["code"] for row in payload["excluded"]}
    ten = pool.build_smoke(pool_set, seed=SEED, count=COUNT)
    write_smoke(data_root, ten["codes"])
    monkeypatch.setenv(pool.SOURCE_ENV, "smoke")

    assert len(ten["codes"]) == COUNT
    assert set(ten["codes"]) <= set(pool_set), "10 只必须全部来自 pool.json"
    assert set(ten["codes"]) & excluded == set(), "10 只不许与被排除的票交集"

    seen = set()
    for seed in range(20):
        got = blind.pick(lib, SPAN, random.Random(seed))
        assert got.symbol in set(ten["codes"]), \
            f"seed={seed} 抽到 {got.symbol}，不在小规模池的 10 只里"
        seen.add(got.symbol)
    assert seen <= set(pool_set)


