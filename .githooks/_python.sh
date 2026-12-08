#!/bin/sh
# 钩子解释器解析（票 02）：`$JJS_PYTHON` → 树内 `.venv` → **打印怎么装 + exit 2**。
#
# 为什么不要裸 `python`：本机 PATH 上是 3.14，仓库 pin 是 3.12（`.python-version`）。
# 用错版本的解释器跑门，症状是「红得莫名其妙 / 绿得莫名其妙」，而不是「找不到 python」——
# 2026-11-30 之前三条钩子都是裸 `python`，等于每次提交都在验另一个解释器。
#
# 为什么是「树内优先」、不去猜主 clone：一批票几棵树并行，每棵树都有自己的 `.venv`
# （指向共享环境的 junction），树内这一层就够；去猜主 clone 只会在别人的树上跑错东西。
#
# 用法（必须用 `.` 引入 —— 它设的是**调用者**的变量）：
#
#     . "$(dirname "$0")/_python.sh"
#     "$JJS_PY" analysis/gate.py --lane docs,fast
#
# 解析结果：
#     $JJS_PY       解释器（可能含空格，调用时请加引号）
#     $JJS_PY_FROM  它来自哪一跳，只用于打印
# 任何一跳都不通时：stderr 说清「怎么装」，退出码 **2** —— 绝不退回系统解释器。
#
# 只问「解析成哪个」时直接执行它（**不要** `.` 引入）：
#
#     sh .githooks/_python.sh --print        # 打印解释器的绝对路径，退出 0
#     JJS_PYTHON=/opt/py sh .githooks/_python.sh --print
#
# 这一档只打印、不 exec 任何门 —— 用例因此能真跑三种环境（`$JJS_PYTHON` / 树内 `.venv` /
# 都没有 → 退 2），而不是对着本文件的源码文本做 `text.index()` 顺序断言（评审 R1 §6：
# 源码文本不进红绿）。解析不到时同样退 2、同样在 stderr 说清怎么装。

# `--print` 只在**直接执行**时生效：`.` 引入时 `$0` 是调用它的钩子，那时 `$1` 是钩子的参数
# （`commit-msg` 的 `$1` 是提交信息文件），别把它当成我们的开关。
# 认「是不是自己」用后缀通配而不是等值比较：Windows 上传进来的路径是反斜杠，
# `${0##*/}` 剥不掉它（`sh <仓库>/.githooks/_python.sh` 时 `$0` 就是那一整串）。
case "${0##*/}" in
    *_python.sh)
        if [ "${1:-}" = "--print" ]; then
            _JJS_PRINT=1
            shift
        else
            _JJS_PRINT=0
        fi
        ;;
    *)
        _JJS_PRINT=0
        ;;
esac

_jjs_root=$(git rev-parse --show-toplevel 2>/dev/null || echo "")
if [ -z "$_jjs_root" ]; then
    _jjs_root=$(cd "$(dirname "$0")/.." 2>/dev/null && pwd)

# 门与它拉起的子进程一律 UTF-8（T1 的另一半）：`gate.py` 用 subprocess 抓子进程输出，
# Windows 上默认按 GBK 解码，而本仓库脚本按 T1 约定把 stdout 重配成 UTF-8 ——
# 一旦输出里有非 ASCII，gate 就抛 `UnicodeDecodeError: 'gbk' codec can't decode ...`，
# 症状是「docs 车道莫名红、退出码 1、栈里是 gbk」，而同样的命令手工跑（PYTHONIOENCODING=utf-8）是绿的。
# 2026-12-08 实测：README 加一段中文「最近更新」块后必现。
export PYTHONIOENCODING=utf-8
export PYTHONUTF8=1
fi

JJS_PY=""
JJS_PY_FROM=""

# 1 显式覆盖：CI / 临时环境用。指错了就当场说，别悄悄退到树内（那会让人以为生效了）。
if [ -n "${JJS_PYTHON:-}" ]; then
    if [ -x "$JJS_PYTHON" ] || command -v "$JJS_PYTHON" >/dev/null 2>&1; then
        JJS_PY="$JJS_PYTHON"
        JJS_PY_FROM='$JJS_PYTHON'
    else
        echo "[hooks] \$JJS_PYTHON=$JJS_PYTHON 既不是可执行文件，也不在 PATH 上。" >&2
        echo "        指对，或者 unset 掉让它走树内 .venv（.githooks/_python.sh）。" >&2
        exit 2
    fi
fi

# 2 树内（Windows 的 venv 布局）
if [ -z "$JJS_PY" ] && [ -x "$_jjs_root/.venv/Scripts/python.exe" ]; then
    JJS_PY="$_jjs_root/.venv/Scripts/python.exe"
    JJS_PY_FROM=".venv/Scripts/python.exe"
fi

# 3 树内（POSIX 的 venv 布局）
if [ -z "$JJS_PY" ] && [ -x "$_jjs_root/.venv/bin/python" ]; then
    JJS_PY="$_jjs_root/.venv/bin/python"
    JJS_PY_FROM=".venv/bin/python"
fi

# 4 都没有：说清怎么装，然后退出 2。**不要**在这之后写 `PY=python` 之类的兜底。
if [ -z "$JJS_PY" ]; then
    _jjs_pin=$(cat "$_jjs_root/.python-version" 2>/dev/null || echo "3.12")
    cat >&2 <<EOF
[hooks] 找不到仓库自己的解释器（要 Python $_jjs_pin，不会退回系统 python）。
        树内没有 .venv/Scripts/python.exe，也没有 .venv/bin/python。

        装法（在仓库根执行一次，之后每棵树各自 uv sync）：
            cd "$_jjs_root"
            uv sync

        装完先确认（应当打印 Python $_jjs_pin.x）：
            "$_jjs_root/.venv/Scripts/python.exe" -V

        解释器在别处时显式指定：
            JJS_PYTHON=/path/to/python git commit ...

        （分诊：python analysis/gate.py --lane doctor）
EOF
    exit 2
fi

# 5 `--print`：只回答「解析成哪个」，不 exec 门（用例与手工排查用）。
if [ "$_JJS_PRINT" = "1" ]; then
    echo "$JJS_PY"
    exit 0
fi
