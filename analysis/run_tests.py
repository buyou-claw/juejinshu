"""pytest 包装：UTF-8 stdio（AGENTS T1）+ 退出码透传。

```bash
python analysis\\run_tests.py            # 跑 analysis/tests
python analysis\\run_tests.py -k cdp -v  # 透传参数
```
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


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
    if not args:
        args = ["analysis/tests", "-q"]
    os.chdir(ROOT)
    return int(pytest.main(args))


if __name__ == "__main__":
    raise SystemExit(main())
