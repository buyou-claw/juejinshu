# -*- coding: utf-8 -*-
r"""断点续跑幂等的一次真实验证：**真启动进程 → 真杀掉 → 真续跑**，与一次跑完的包逐字节比。

为什么单独一个脚本
------------------
`adr/0022`「后果」第三条把「打包器必须支持断点续跑且幂等」写成发版代价，而这次缺陷的根因
正是「续跑时把票剔掉」——所以续跑不能只靠一条假库单测：要拿**真库、真进程、真杀**跑一遍。
票 11 的口径：`--codes` 限 20 只票、`--checkpoint` 调小到几票，在临时目录里跑三步：

1. **A**：一次跑完（`--codes 20`）；
2. **B**：同样参数跑到第 K 票时 `TerminateProcess`（不落 state 的尾巴会被截掉），
   再往 `.part` 末尾**故意塞一段垃圾**（模拟被强杀时多写出的字节），然后 `--resume` 跑完；
3. 比 A 与 B：抹掉文件头的 `built_at`（16..24）与随它变的 `file_digest`（128..160）后**逐字节相等**
   （`adr/0017` §1.2 的复现口径），再逐根比所有票的日线与 5 分钟。

用法
----
```
python tools\pack_resume_check.py                       # 20 只票，默认种子
python tools\pack_resume_check.py --codes 30 --seed 7
python tools\pack_resume_check.py --keep                # 留着两个包与中断现场（现场默认删）
```

退出码：`0` 一致 / `1` 不一致（摘要不同、根数不同、或续跑没接上进度）/ `2` 用法或环境。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import random
import shutil
import struct
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Sequence

_HERE = os.path.dirname(os.path.abspath(__file__))
_REPO = os.path.dirname(_HERE)
if _REPO not in sys.path:
    sys.path.insert(0, _REPO)

sys.stdout.reconfigure(encoding="utf-8")            # T1：控制台是 GBK

from juejinshu.core import paths                      # noqa: E402
from juejinshu.data import filepack                   # noqa: E402
from juejinshu.data import resource as resource_mod    # noqa: E402

EXIT_OK = 0
EXIT_MISMATCH = 1
EXIT_USAGE = 2

#: 打断点之前要等多久（秒）：20 只票一次跑完约 40 s，等到第 K 票即可
WAIT_S = 180.0
#: 往 `.part` 尾巴里塞的垃圾字节数（模拟被强杀时多写出的半票）
JUNK = 4096


def _find_lib(explicit: str | None) -> str | None:
    from tools import pack_build as pb
    candidates: list[Path] = []
    if explicit:
        candidates.append(Path(explicit).expanduser())
    candidates.extend(paths.resource_lib_candidates())
    candidates.append(Path(os.environ.get(pb.V1_ROOT_ENV, "").strip()
                           or pb.DEFAULT_V1_ROOT) / "resource_lib")
    for candidate in candidates:
        try:
            if (candidate / "coverage.db").is_file():
                return str(candidate)
        except OSError:
            continue
    return None


def _masked(path: Path) -> bytes:
    """读包并把两个随钟变的字段抹掉：`built_at`（16..24）与 `file_digest`（128..160）。"""
    raw = path.read_bytes()
    return raw[:16] + b"\x00" * 8 + raw[24:128] + b"\x00" * 32 + raw[160:]


def _state_entries(path: Path) -> int:
    """读 `<out>.part.state.json` 里的 `done`（读不到就当 0）。"""
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return 0
    return int(payload.get("done") or 0)


def _run_cli(python: str, tool: Path, args: list[str], log: Path) -> subprocess.Popen:
    handle = open(log, "wb")
    return subprocess.Popen([python, str(tool), *args], stdout=handle,
                            stderr=subprocess.STDOUT, cwd=str(_REPO))


def _kill_after_state(proc: subprocess.Popen, state: Path, target: int,
                      timeout: float = WAIT_S) -> int:
    """轮询 state，等到 `done >= target` 就强杀；返回杀之前看到的 done。"""
    deadline = time.time() + timeout
    seen = 0
    while time.time() < deadline:
        if proc.poll() is not None:
            return _state_entries(state)
        seen = _state_entries(state)
        if seen >= target:
            proc.kill()
            proc.wait(timeout=30)
            return seen
        time.sleep(0.2)
    proc.kill()
    proc.wait(timeout=30)
    return seen


def run(python: str, lib: str, codes: Sequence[str], work: Path, checkpoint: int,
        interrupt_after: int, keep: bool) -> dict[str, Any]:
    tool = Path(_HERE) / "pack_build.py"
    work.mkdir(parents=True, exist_ok=True)
    one = work / "one-pass.jjspack"
    two = work / "resume.jjspack"
    for stale in (one, two):
        for suffix in ("", ".part", ".part.state.json", ".sha256", ".txt"):
            try:
                Path(str(stale) + suffix).unlink()
            except FileNotFoundError:
                pass
    list_arg = ",".join(codes)
    started = time.perf_counter()

    # 1) 一次跑完
    _wait(_run_cli(python, tool, ["--lib", lib, "--codes", list_arg, "--checkpoint",
                                  str(checkpoint), "--out", str(one)], work / "one.log"))
    # 2) 跑到第 K 票强杀，再塞垃圾尾巴
    state = Path(str(two) + ".part.state.json")
    proc = _run_cli(python, tool, ["--lib", lib, "--codes", list_arg, "--checkpoint",
                                   str(checkpoint), "--out", str(two)], work / "interrupted.log")
    killed_at = _kill_after_state(proc, state, interrupt_after)
    part = Path(str(two) + ".part")
    if not part.is_file():
        raise RuntimeError("中断之后没有 .part：这次没跑到写盘（killed_at=%d）" % killed_at)
    with open(part, "ab") as handle:
        handle.write(os.urandom(JUNK))
        handle.flush()
        os.fsync(handle.fileno())
    killed_bytes = part.stat().st_size
    # 3) 续跑
    resumed = _run_cli(python, tool, ["--lib", lib, "--codes", list_arg, "--resume",
                                      "--checkpoint", str(checkpoint), "--out", str(two)],
                       work / "resumed.log")
    _wait(resumed)

    a, b = _masked(one), _masked(two)
    same_bytes = a == b
    report: dict[str, Any] = {
        "codes": len(codes), "checkpoint": checkpoint,
        "interrupted_after_state": killed_at, "killed_part_bytes": killed_bytes,
        "junk_bytes": JUNK,
        "one_pass_bytes": one.stat().st_size, "resumed_bytes": two.stat().st_size,
        "one_pass_sha256": hashlib.sha256(one.read_bytes()).hexdigest(),
        "resumed_sha256": hashlib.sha256(two.read_bytes()).hexdigest(),
        "masked_equal": same_bytes, "elapsed_s": round(time.perf_counter() - started, 1),
    }
    if not same_bytes:
        diff = [index for index, (x, y) in enumerate(zip(a, b)) if x != y][:10]
        report["first_diff_offsets"] = diff
        report["bad"] = ["抹掉 built_at/file_digest 后仍有 %d 字节不同（前几处：%s）"
                         % (sum(1 for x, y in zip(a, b) if x != y), diff)]
        return report

    # 4) 逐根比所有票（日线 + 5 分钟）
    pack_a, pack_b = filepack.FilePack(one), filepack.FilePack(two)
    mismatched: list[str] = []
    rows = 0
    for code in codes:
        for period in ("1d", "5m"):
            mine = pack_b.bars(code, period)
            want = pack_a.bars(code, period)
            rows += len(want)
            if len(mine) != len(want) or any(x != y for x, y in zip(mine, want)):
                mismatched.append("%s %s" % (code, period))
    report["rows_compared"] = rows
    report["bar_mismatch"] = mismatched
    report["green"] = not mismatched
    if mismatched:
        report["bad"] = ["逐根不等：%s" % " / ".join(mismatched[:10])]
    return report


def _wait(proc: subprocess.Popen) -> None:
    code = proc.wait()
    if code != 0:
        raise RuntimeError("子进程退出码 %d（看 .log 里的最后几行）" % code)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="pack_resume_check.py",
        description="断点续跑幂等：真进程、真杀、真续跑，与一次跑完的包逐字节比",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="退出码：0 一致 / 1 不一致 / 2 用法或环境")
    parser.add_argument("--lib", metavar="DIR", help="资源库目录（缺省走四跳探测 + v1 仓库）")
    parser.add_argument("--codes", type=int, default=20, metavar="N", help="只打这么多票（缺省 20）")
    parser.add_argument("--seed", type=int, default=2026, metavar="N", help="抽样种子")
    parser.add_argument("--checkpoint", type=int, default=2, metavar="K",
                        help="每 K 票落一次 state（缺省 2：20 只票里能落 10 次）")
    parser.add_argument("--interrupt-after", type=int, default=6, metavar="N",
                        help="第 N 票之后强杀（缺省 6；必须 > 0 且 < --codes）")
    parser.add_argument("--dir", metavar="DIR", default=".tmp_pack/resume-check",
                        help="临时目录（缺省 .tmp_pack/resume-check）")
    parser.add_argument("--keep", action="store_true", help="保留产物（默认跑完删掉）")
    args = parser.parse_args(list(argv) if argv is not None else None)

    lib = _find_lib(args.lib)
    if lib is None:
        print("找不到资源库（判据：目录里有 coverage.db）")
        return EXIT_USAGE
    codes_all = sorted({str(row["code"]) for row in resource_mod.ResourceLibrary(lib).stocks()
                        if isinstance(row, dict) and row.get("code")})
    if not codes_all:
        print("资源库的 stocks.json 里一只票都没有")
        return EXIT_USAGE
    count = max(2, min(int(args.codes), len(codes_all)))
    codes = sorted(random.Random(int(args.seed)).sample(codes_all, count))
    if not (0 < int(args.interrupt_after) < len(codes)):
        print("--interrupt-after 要在 1..%d 之间" % (len(codes) - 1))
        return EXIT_USAGE
    work = (Path(args.dir) if Path(args.dir).is_absolute()
            else Path(_REPO) / args.dir).expanduser()
    print("资源库 %s" % lib)
    print("票     %d 只（种子 %d）  落 %s" % (len(codes), args.seed, work))
    try:
        report = run(sys.executable, lib, codes, work, int(args.checkpoint),
                     int(args.interrupt_after), bool(args.keep))
    except (RuntimeError, OSError, ValueError) as exc:
        print("没验成：%s" % exc)
        return EXIT_MISMATCH

    print("- 断点续跑幂等 ------------------------------------------")
    print("一次跑完     %s B  sha256 %s" % (f"{report['one_pass_bytes']:,}",
                                          report["one_pass_sha256"][:16]))
    print("中断          state 说已写 %d 票，`.part` %s B（多塞了 %d B 垃圾）"
          % (report["interrupted_after_state"], f"{report['killed_part_bytes']:,}",
             report["junk_bytes"]))
    print("续跑完       %s B  sha256 %s" % (f"{report['resumed_bytes']:,}",
                                          report["resumed_sha256"][:16]))
    print("抹掉钟变字段 逐字节%s" % ("相等" if report["masked_equal"] else "不等"))
    if report.get("rows_compared"):
        print("逐根比       %s 根：%s" % (f"{report['rows_compared']:,}",
                                        "全等" if report["green"] else "有不等"))
    for line in report.get("bad") or []:
        print("  %s" % line)
    print("耗时         %.1f s" % report["elapsed_s"])
    if not report.get("green"):
        print("结论         不一致")
        return EXIT_MISMATCH
    print("结论         一致（中断 + 垃圾尾巴 + --resume 与一次跑完的包同字节）")
    if not args.keep:
        shutil.rmtree(work, ignore_errors=True)
        print("（产物已删；要留着看加 --keep）")
    return EXIT_OK


if __name__ == "__main__":
    raise SystemExit(main())
