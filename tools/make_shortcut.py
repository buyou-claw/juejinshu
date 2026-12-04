# -*- coding: utf-8 -*-
"""Windows 快捷方式：把「掘金鼠」钉到桌面，图标就是那只金色鼠（票 15、`docs/02` §2.2）。

**为什么是「一条命令生成」而不是「首次运行自动生成」**：双击 `start.cmd` 只是看一局训练，
不该顺手改用户的桌面；门与用例每次都起内核，自动生成会让桌面在无人值守时多出一堆链接。
所以这里给一条可复跑的命令，做法写在 `docs/02` §2.2：

```
python tools\\make_shortcut.py             # 在桌面建 / 更新「掘金鼠双盲测试.lnk」
python tools\\make_shortcut.py --check     # 只读：在不在、指向对不对、图标对不对（不进桌面）
python tools\\make_shortcut.py --remove    # 删掉（只删这个链接）
python tools\\make_shortcut.py --desktop <目录>   # 建到别处（测试/绿色包用）
```

**不留绝对路径**：目标、工作目录、图标三处都在运行时由本文件位置 + 系统的桌面位置算出来
（`SHGetKnownFolderPath(FOLDERID_Desktop)`，跟随 OneDrive 重定向）。仓库里只出现相对路径。

退出码：`0` 建成 / 检查一致 / 删掉；`1` 检查不一致（指向、工作目录或图标不对）；`2` 用法或环境
（不是 Windows、本机没有 `powershell.exe`、写不动）。
"""
from __future__ import annotations

import argparse
import ctypes
import json
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

#: 图标：与界面同一套（`tools/brand_icons.py` 生成，16/32/48/256 四档）。
ICO_PATH = ROOT / "juejinshu" / "ui" / "assets" / "brand" / "juejinshu.ico"

#: 目标：仓库根下的体验启动器（双击 → 场景菜单 → 开 Edge 应用窗，`docs/06`）。
TARGET_PATH = ROOT / "start.cmd"

#: 链接名（桌面 / 开始菜单上看到的那个名字）。
LINK_NAME = "掘金鼠双盲测试.lnk"

#: 鼠标悬停时的那行说明。
DESCRIPTION = "掘金鼠双盲测试 · 离线双盲 K 线训练器（不联网、无账号）"

#: `FOLDERID_Desktop`：桌面的真实位置（可能是 OneDrive 重定向，别拼 `%USERPROFILE%\\Desktop`）。
FOLDERID_DESKTOP = "{B4BFCC3A-DB2C-424C-B029-7FE99A87C641}"

#: PowerShell 的调用方式（-Command 走参数，不落脚本文件）。
PS_ARGS = ("-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-Command")


# ---------------------------------------------------------------- 位置


def desktop_dir() -> Path:
    """桌面的真实目录：先问 Windows（跟随重定向），问不到再按用户目录兜底。"""
    try:
        from ctypes import wintypes

        class _GUID(ctypes.Structure):
            _fields_ = [("Data1", wintypes.DWORD), ("Data2", wintypes.WORD),
                        ("Data3", wintypes.WORD), ("Data4", ctypes.c_ubyte * 8)]

        guid = _GUID()
        ole32 = ctypes.windll.ole32
        shell32 = ctypes.windll.shell32
        ole32.CLSIDFromString(ctypes.c_wchar_p(FOLDERID_DESKTOP), ctypes.byref(guid))
        out = ctypes.c_wchar_p()
        if shell32.SHGetKnownFolderPath(ctypes.byref(guid), 0, None, ctypes.byref(out)) == 0:
            try:
                return Path(out.value)
            finally:
                ole32.CoTaskMemFree(out)
    except (AttributeError, OSError):
        pass
    return Path(os.environ.get("USERPROFILE", str(Path.home()))) / "Desktop"


def link_path(desktop: Path | None = None) -> Path:
    return (desktop or desktop_dir()) / LINK_NAME


# ---------------------------------------------------------------- PowerShell


def ps_quote(value: str) -> str:
    """PowerShell 单引号字符串：内层单引号写成两个。"""
    return "'" + str(value).replace("'", "''") + "'"


def create_script(link: Path, target: Path = TARGET_PATH, icon: Path = ICO_PATH,
                  description: str = DESCRIPTION) -> str:
    """生成/更新链接的那段 PowerShell（纯函数：用例只看它拼出来的字）。"""
    return "\n".join([
        "$ErrorActionPreference = 'Stop'",
        "$sh = New-Object -ComObject WScript.Shell",
        "$lnk = $sh.CreateShortcut(%s)" % ps_quote(str(link)),
        "$lnk.TargetPath = %s" % ps_quote(str(target)),
        "$lnk.Arguments = ''",
        "$lnk.WorkingDirectory = %s" % ps_quote(str(target.parent)),
        "$lnk.IconLocation = %s" % ps_quote(str(icon) + ",0"),
        "$lnk.Description = %s" % ps_quote(description),
        "$lnk.WindowStyle = 1",
        "$lnk.Save()",
        "Write-Output 'ok'",
    ])


def check_script(link: Path) -> str:
    """读回链接三件事（目标 / 工作目录 / 图标），压成一行 JSON。"""
    return "\n".join([
        "$ErrorActionPreference = 'Stop'",
        "$sh = New-Object -ComObject WScript.Shell",
        "$lnk = $sh.CreateShortcut(%s)" % ps_quote(str(link)),
        "$o = [pscustomobject]@{ TargetPath = $lnk.TargetPath;"
        " WorkingDirectory = $lnk.WorkingDirectory; IconLocation = $lnk.IconLocation }",
        "$o | ConvertTo-Json -Compress",
    ])


def remove_script(link: Path) -> str:
    return "$ErrorActionPreference = 'Stop'\nRemove-Item -LiteralPath %s -Force\n" % ps_quote(str(link))


def run_ps(script: str) -> tuple[int, str]:
    """跑一段 PowerShell，返回 `(退出码, stdout+stderr)`。"""
    try:
        proc = subprocess.run(
            ["powershell.exe", *PS_ARGS, script],
            capture_output=True, text=True, encoding="utf-8", errors="replace", check=False,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except OSError as exc:
        return 2, "powershell.exe 起不来：%s" % exc
    return proc.returncode, ((proc.stdout or "") + (proc.stderr or "")).strip()


# ---------------------------------------------------------------- 动作


def create(link: Path, target: Path = TARGET_PATH, icon: Path = ICO_PATH) -> int:
    if os.name != "nt":
        print("[shortcut] 只有 Windows 有 .lnk：这台机器不是", file=sys.stderr)
        return 2
    if not target.is_file():
        print("[shortcut] 目标不在：%s" % target, file=sys.stderr)
        return 2
    if not icon.is_file():
        print("[shortcut] 图标不在：%s（先跑 tools\\brand_icons.py）" % icon, file=sys.stderr)
        return 2
    link.parent.mkdir(parents=True, exist_ok=True)
    code, out = run_ps(create_script(link, target, icon))
    if code != 0 or "ok" not in out.split():
        print("[shortcut] 写不了：%s" % out, file=sys.stderr)
        return 2
    print("[shortcut] 已建：%s → %s（图标 %s）" % (link.name, target.name, icon.name))
    return check(link, target, icon, quiet=True)


def check(link: Path, target: Path = TARGET_PATH, icon: Path = ICO_PATH, quiet: bool = False) -> int:
    if not link.is_file():
        print("[shortcut] 还没有这个链接：%s（跑一次不带参数的 make_shortcut.py）" % link)
        return 1
    code, out = run_ps(check_script(link))
    if code != 0:
        print("[shortcut] 读不了链接：%s" % out, file=sys.stderr)
        return 2
    try:
        data = json.loads(out.splitlines()[-1])
    except (ValueError, IndexError):
        print("[shortcut] 读回来的不是 JSON：%r" % out, file=sys.stderr)
        return 2
    want_target = str(target)
    want_dir = str(target.parent)
    want_icon = str(icon) + ",0"
    problems = []
    if os.path.normcase(data.get("TargetPath") or "") != os.path.normcase(want_target):
        problems.append("目标：%r ≠ %r" % (data.get("TargetPath"), want_target))
    if os.path.normcase(data.get("WorkingDirectory") or "") != os.path.normcase(want_dir):
        problems.append("工作目录：%r ≠ %r" % (data.get("WorkingDirectory"), want_dir))
    if os.path.normcase(data.get("IconLocation") or "") != os.path.normcase(want_icon):
        problems.append("图标：%r ≠ %r" % (data.get("IconLocation"), want_icon))
    if problems:
        for line in problems:
            print("[shortcut] " + line)
        print("[shortcut] 不一致 %d 处（退出 1）：重跑一次不带参数的 make_shortcut.py 就修好" % len(problems))
        return 1
    if not quiet:
        print("[shortcut] 一致：%s → %s（图标 %s）" % (link.name, target.name, icon.name))
    return 0


def remove(link: Path) -> int:
    if not link.is_file():
        print("[shortcut] 本来就没有：%s" % link)
        return 0
    code, out = run_ps(remove_script(link))
    if code != 0:
        print("[shortcut] 删不掉：%s" % out, file=sys.stderr)
        return 2
    print("[shortcut] 已删：%s" % link.name)
    return 0


# ---------------------------------------------------------------- CLI


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="make_shortcut",
        description="在桌面建「掘金鼠双盲测试」快捷方式（目标 start.cmd、图标 juejinshu.ico）。"
                    "退出码 0=建成/一致/已删、1=检查不一致、2=用法或环境。",
    )
    parser.add_argument("--desktop", help="建到哪个目录（默认系统的桌面，跟随 OneDrive 重定向）")
    parser.add_argument("--check", action="store_true", help="只读：不建、只核对现有的链接")
    parser.add_argument("--remove", action="store_true", help="删掉这个链接（别的文件不碰）")
    args = parser.parse_args(argv)

    desktop = Path(args.desktop) if args.desktop else desktop_dir()
    link = desktop / LINK_NAME
    if args.remove:
        return remove(link)
    if args.check:
        return check(link)
    return create(link)


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")  # T1：控制台是 GBK
    raise SystemExit(main())
