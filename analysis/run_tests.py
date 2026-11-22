"""pytest 包装：UTF-8 stdio（AGENTS T1）+ 卡死兜底 + 退出码透传。

```bash
python analysis\\run_tests.py                 # 全量（约 5–7 分钟）
python analysis\\run_tests.py --fast           # 跳过慢层（门与 selfcheck），几十秒
python analysis\\run_tests.py --timeout 300   # 超过 5 分钟就打全线程栈（默认 600）
python analysis\\run_tests.py -k cdp -v       # 其余参数原样透传给 pytest
```

为什么要 `--timeout`：本仓库踩过一次「`bridge` 的锁不可重入 → 命令里发命令自锁」，
整套测试挂了 **30 分钟**才被人看见（那次 `Ctrl+C` 也没用，因为卡在 C 层）。
`faulthandler.dump_traceback_later` 不需要第三方依赖，到点把**每个线程的栈**打到 stderr，
一眼能看出卡在哪一行；配合 `--timeout 0` 可以关掉。
"""
from __future__ import annotations

import faulthandler
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

#: `--fast` 跳过的用例：真起 headless Edge 的那两层（门本体与全部 `*_ui.py`；个数不写在这里，
#: 以 `analysis/tests/test_*_ui.py` 实测为准 —— 写死一个数就会在加用例那天变成假的）。
#: 目的只有一个 —— 提交钩子里跑得完（几十秒）；界面那一层交给收工前的全量与门。
FAST_SKIP_GLOBS = (
    "analysis/tests/test_accept_run.py",
    "analysis/tests/test_accept_v0.py",
    "analysis/tests/test_*_ui.py",
)


def main(argv: list[str] | None = None) -> int:
    # 本机 stdio 默认 cp936，打印中文/✓ 会崩在打印阶段，看起来像业务失败
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")
        except Exception:
            pass
    try:
        import pytest
    except ImportError:  # pragma: no cover
        print("缺 pytest：pip install pytest", file=sys.stderr)
        return 2

    args = list(sys.argv[1:] if argv is None else argv)

    # --timeout N / --fast 是本包装自己的开关，剩下的原样交给 pytest
    timeout = 600
    fast = False
    passthrough: list[str] = []
    index = 0
    while index < len(args):
        item = args[index]
        if item == "--fast":
            fast = True
        elif item == "--timeout":
            index += 1
            timeout = int(args[index]) if index < len(args) else timeout
        elif item.startswith("--timeout="):
            timeout = int(item.split("=", 1)[1])
        else:
            passthrough.append(item)
        index += 1

    if fast:
        import glob

        for pattern in FAST_SKIP_GLOBS:
            for path in sorted(glob.glob(str(ROOT / pattern))):
                passthrough += ["--ignore", str(Path(path).relative_to(ROOT)).replace("\\", "/")]
        if not any(part.startswith("analysis/tests") for part in passthrough):
            passthrough = ["analysis/tests", "-q"] + passthrough
    if not passthrough:
        passthrough = ["analysis/tests", "-q"]

    if timeout > 0:
        faulthandler.dump_traceback_later(timeout, repeat=False, exit=False)
    try:
        os.chdir(ROOT)
        return int(pytest.main(passthrough))
    finally:
        if timeout > 0:
            faulthandler.cancel_dump_traceback_later()


if __name__ == "__main__":
    raise SystemExit(main())
