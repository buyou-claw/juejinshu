"""pytest 包装：UTF-8 stdio（AGENTS T1）+ 卡死兜底 + 退出码透传。

```bash
python analysis\\run_tests.py                 # 全量（约 5–7 分钟）
python analysis\\run_tests.py --timeout 300   # 超过 5 分钟就打全线程栈（默认 600）
python analysis\\run_tests.py -k cdp -v       # 其余参数原样透传给 pytest
```

**选车道不在这里。** `--fast` 2026-11-22 已删除：marker 化之后它和 `-m "not ui and not slow"`
是同一件事的两套写法，留着就是两份真值（`docs/05` §2 只有 `gate.py` 一个入口）。分层选择
一律走 `python analysis\\gate.py --lane <车道>`；要全量就用本文件，不带开关。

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

#: `--fast` 删掉之后，老肌肉记忆撞上来时给一句人话，而不是让 pytest 报 unrecognized arguments
RETIRED = {
    "--fast": "python analysis\\gate.py --lane fast      # 迭代门（920 条）\n"
              "  python analysis\\gate.py --lane fast --timeout 600",
}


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
    for retired, pointer in RETIRED.items():
        if retired in args:
            print("%s 已删除（选车道只有 gate.py 一份真值，docs/05 §2）。改跑：\n  %s"
                  % (retired, pointer), file=sys.stderr)
            return 2

    # --timeout N 是本包装自己的开关，剩下的原样交给 pytest
    timeout = 600
    passthrough: list[str] = []
    index = 0
    while index < len(args):
        item = args[index]
        if item == "--timeout":
            index += 1
            timeout = int(args[index]) if index < len(args) else timeout
        elif item.startswith("--timeout="):
            timeout = int(item.split("=", 1)[1])
        else:
            passthrough.append(item)
        index += 1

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
