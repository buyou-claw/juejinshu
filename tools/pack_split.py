# -*- coding: utf-8 -*-
r"""数据包分卷：`.jjspack` → N 个片段 + `sha256` 清单 + 合并说明；并**真的合并回去验一次**。

为什么需要它
------------
`adr/0022` 决定 4：GitHub Releases 单文件上限 2 GiB，而 1.0.0 的包按实测约 7.5 GB，所以发 **5 卷**
（每卷约 1.5 GiB）+ `sha256` 清单 + 合并说明。分卷本身是 `split`/`cat` 就能做的事，容易出错的是
**清单与合并后摘要对不上**：两处字节数、三处摘要（每卷 / 整包 / 侧车 `<pack>.sha256`）必须闭合成
一条链。本工具把这条链做成一条命令，并且 `--verify` 会**真把片段拼起来算一遍 sha256**（不是只写文档）。

产物（与包同名同目录，或 `--out-dir`）
------------------------------------
* `<pack>.001` … `<pack>.00N`：片段（顺序拼接即得原包，不带头、不加尾）；
* `<pack>.parts.sha256`：`sha256sum` 兼容的每卷一行的清单；
* `<pack>.parts.json`：机器读的清单（整包字节数 / 整包 sha256 / 每卷名字·字节数·sha256）；
* `<pack>.parts.txt`：人读的合并说明（Windows `copy /b` / Linux `cat` / 本工具的 `--merge`）。

清单里**不写时间戳**：同一份包切两次，四个产物逐字节相同（与 `adr/0023` 决定 5 的
「生成戳是内容戳」同一个道理）。切片大小只由 `--parts` / `--part-size` 决定。

用法
----
```
python tools\pack_split.py --pack <包>.jjspack                    # 切 5 卷（缺省动作）
python tools\pack_split.py --pack <包>.jjspack --parts 6          # 换卷数
python tools\pack_split.py --pack <包>.jjspack --part-size 1500MiB
python tools\pack_split.py --pack <包>.jjspack --split --verify   # 切完立刻合并验一次
python tools\pack_split.py --pack <包>.jjspack --verify           # 只验盘上已切好的那一份
python tools\pack_split.py --merge --pack <包>.jjspack --out <合并>.jjspack
```

退出码：`0` 成功 / 一致；`1` 不一致（合并后 sha256 与清单不符、片段缺失或字节数不对）；
`2` 用法（包不在、卷数不是正数、片段大于 2 GiB 而没给 `--allow-large`）；
`3` 写不动（目标被占用 / 没权限）。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
from pathlib import Path
from typing import Any, Sequence

sys.stdout.reconfigure(encoding="utf-8")            # T1：控制台是 GBK

EXIT_OK = 0
EXIT_MISMATCH = 1
EXIT_USAGE = 2
EXIT_WRITE = 3

#: 一片的读块（与 `tools/pack_build.py::COPY_BLOCK` 同一个大小）
COPY_BLOCK = 8 << 20
#: GitHub Releases 的单文件上限（`adr/0022` 决定 4）
GITHUB_LIMIT = 2 * 1024 ** 3
#: 缺省卷数
DEFAULT_PARTS = 5
#: 清单 schema
SCHEMA = "jjs-pack-split-1"

_UNITS = {"": 1, "b": 1,
          "k": 1024, "kb": 1024, "kib": 1024,
          "m": 1024 ** 2, "mb": 1024 ** 2, "mib": 1024 ** 2,
          "g": 1024 ** 3, "gb": 1024 ** 3, "gib": 1024 ** 3}

_SIZE_RE = re.compile(r"([0-9]*[.]?[0-9]+)\s*([A-Za-z]*)")


def parse_size(text: str) -> int:
    """`"1536MiB"` / `"1.5GiB"` / `"800000000"` → 字节数（十进制与二进制都认）。"""
    raw = str(text).strip().replace("_", "")
    match = _SIZE_RE.fullmatch(raw)
    if not match:
        raise ValueError("看不懂的大小：%r" % (text,))
    value, unit = float(match.group(1)), match.group(2).lower()
    if unit not in _UNITS:
        raise ValueError("看不懂的单位：%r（认 B/K/KB/M/MB/G/GB，按 1024 进位）" % (unit,))
    return int(value * _UNITS[unit])


def gib(value: float) -> float:
    return float(value) / 1024 ** 3


def human(n: int) -> str:
    """文件大小的人读写法（GiB，两位小数）。"""
    return "%.2f GiB" % gib(n)


def sha256_file(path: Path | str) -> str:
    hasher = hashlib.sha256()
    with open(path, "rb") as handle:
        while True:
            block = handle.read(COPY_BLOCK)
            if not block:
                break
            hasher.update(block)
    return hasher.hexdigest()


def sidecar_digest(pack: Path) -> str | None:
    """`<pack>.sha256` 里声明的整包摘要（没有 / 读不了 → None）。"""
    side = pack.with_name(pack.name + ".sha256")
    try:
        return side.read_text(encoding="utf-8").split()[0].strip().lower()
    except (OSError, IndexError):
        return None


# ---------------------------------------------------------------- 切

def plan_parts(total: int, parts: int | None, part_size: int | None) -> list[int]:
    """算每一卷的字节数（前 N-1 卷等长，最后一卷收尾）。"""
    if total <= 0:
        raise ValueError("包是空的（0 B），没东西可切")
    if part_size is not None:
        size = int(part_size)
        if size <= 0:
            raise ValueError("--part-size 必须是正数")
        count = (total + size - 1) // size
        return [min(size, total - index * size) for index in range(count)]
    count = int(parts or DEFAULT_PARTS)
    if count <= 0:
        raise ValueError("--parts 必须是正数")
    base, extra = divmod(total, count)
    return [base + (1 if index < extra else 0) for index in range(count)]


def split_pack(pack: Path, out_dir: Path, sizes: Sequence[int],
               allow_large: bool = False) -> dict[str, Any]:
    """按 `sizes` 切片并写三份清单；返回清单字典。"""
    total = int(sum(sizes))
    biggest = max(sizes)
    if biggest > GITHUB_LIMIT and not allow_large:
        raise ValueError(
            "最大的一卷 %.2f GiB 超过 GitHub Releases 的 2 GiB 上限：换个更大的 --parts，"
            "或显式给 --allow-large（那就要另找分发渠道）" % gib(biggest))
    names = ["%s.%03d" % (pack.name, index + 1) for index in range(len(sizes))]
    parts: list[dict[str, Any]] = []
    hasher_total = hashlib.sha256()
    out_dir.mkdir(parents=True, exist_ok=True)
    with open(pack, "rb") as src:
        for name, size in zip(names, sizes):
            target = out_dir / name
            hasher = hashlib.sha256()
            written = 0
            with open(target, "wb", buffering=COPY_BLOCK) as dest:
                while written < size:
                    block = src.read(min(COPY_BLOCK, size - written))
                    if not block:
                        raise OSError("源包读短了：%s 只读到 %d B（计划 %d B）"
                                      % (pack, written, size))
                    dest.write(block)
                    hasher.update(block)
                    hasher_total.update(block)
                    written += len(block)
                dest.flush()
                os.fsync(dest.fileno())
            parts.append({"name": name, "bytes": int(size), "sha256": hasher.hexdigest()})
    digest = hasher_total.hexdigest()
    manifest = {
        "schema": SCHEMA,
        "generator": "tools/pack_split.py 1",
        "pack": pack.name,
        "bytes": int(total),
        "sha256": digest,
        "sidecar_sha256": sidecar_digest(pack),
        "part_count": len(parts),
        "parts": parts,
    }
    _write_manifest(out_dir, pack, manifest)
    return manifest


def _write_manifest(out_dir: Path, pack: Path, manifest: dict[str, Any]) -> None:
    """三份清单：`.parts.json` / `.parts.sha256` / `.parts.txt`（原子写）。"""
    json_path = out_dir / (pack.name + ".parts.json")
    _write_text(json_path, json.dumps(manifest, ensure_ascii=False, indent=1) + "\n")
    lines = ["%s  %s" % (part["sha256"], part["name"]) for part in manifest["parts"]]
    _write_text(out_dir / (pack.name + ".parts.sha256"), "\n".join(lines) + "\n")
    _write_text(out_dir / (pack.name + ".parts.txt"), merge_text(manifest))


def merge_text(manifest: dict[str, Any]) -> str:
    """合并说明（人读；命令里的文件名就是清单里的那串）。"""
    names = [part["name"] for part in manifest["parts"]]
    windows = "copy /b " + "+".join(names) + " " + manifest["pack"]
    linux = "cat " + " ".join(names) + " > " + manifest["pack"]
    return "\n".join([
        "# 数据包分卷合并说明（%d 卷 → 1 个 %s）" % (len(names), manifest["pack"]),
        "",
        "整包        %s B（%.2f GiB）" % (f"{manifest['bytes']:,}", gib(manifest["bytes"])),
        "整包 sha256 %s" % manifest["sha256"],
        "每卷 sha256 见 %s.parts.sha256（`sha256sum -c` 认这一种）" % manifest["pack"],
        "",
        "## Windows（cmd；PowerShell 里前面加 cmd /c）",
        "",
        "    " + windows,
        "",
        "    certutil -hashfile %s SHA256" % manifest["pack"],
        "",
        "## Linux / macOS",
        "",
        "    " + linux,
        "    sha256sum %s" % manifest["pack"],
        "",
        "## 本工具（跨平台，拼完自动比摘要）",
        "",
        "    python tools/pack_split.py --merge --pack %s --out %s"
        % (manifest["pack"], manifest["pack"]),
        "",
        "合并后 sha256 必须等于上面那一行；不等就是片段缺了 / 顺序错了 —— 别装。",
        "",
    ])


def _write_text(path: Path, text: str) -> None:
    tmp = path.with_name(path.name + ".tmp")
    with open(tmp, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(text)
        handle.flush()
        os.fsync(handle.fileno())
    os.replace(tmp, path)


# ---------------------------------------------------------------- 合

def load_manifest(pack: Path) -> dict[str, Any]:
    """读 `<pack>.parts.json`；没有就报错（合并必须按清单来，不靠通配符猜顺序）。"""
    path = pack.with_name(pack.name + ".parts.json")
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise ValueError("没有 %s：先跑一次不带 --merge/--verify 的分卷" % path) from None
    except ValueError as exc:
        raise ValueError("%s 不是合法 JSON：%s" % (path, exc)) from None
    if not isinstance(payload, dict) or payload.get("schema") != SCHEMA:
        raise ValueError("%s 的 schema 不是 %s" % (path, SCHEMA))
    return payload


def merge_parts(manifest: dict[str, Any], out: Path, base_dir: Path) -> tuple[str, int]:
    """按清单顺序拼接 → `out`，边写边算 sha256；返回 `(摘要, 字节数)`。"""
    hasher = hashlib.sha256()
    written = 0
    tmp = out.with_name(out.name + ".merge.tmp")
    try:
        with open(tmp, "wb", buffering=COPY_BLOCK) as dest:
            for part in manifest["parts"]:
                source = base_dir / part["name"]
                size = 0
                with open(source, "rb") as src:
                    while True:
                        block = src.read(COPY_BLOCK)
                        if not block:
                            break
                        dest.write(block)
                        hasher.update(block)
                        written += len(block)
                        size += len(block)
                if size != int(part["bytes"]):
                    raise ValueError("%s 是 %d B，清单说 %d B"
                                     % (source, size, int(part["bytes"])))
            dest.flush()
            os.fsync(dest.fileno())
        os.replace(tmp, out)
    finally:
        try:
            tmp.unlink()
        except FileNotFoundError:
            pass
    return hasher.hexdigest(), written


def verify_parts(manifest: dict[str, Any], base_dir: Path, out: Path) -> dict[str, Any]:
    """逐卷比 sha256，再**真合并一遍**比整包摘要（`out` 是合并落点，验完由调用方删）。"""
    bad: list[str] = []
    checked = 0
    for part in manifest["parts"]:
        path = base_dir / part["name"]
        if not path.is_file():
            bad.append("%s 不存在" % part["name"])
            continue
        got = sha256_file(path)
        checked += 1
        if got != part["sha256"]:
            bad.append("%s 的 sha256 不符（清单 %s，实际 %s）"
                       % (part["name"], part["sha256"], got))
    digest, written = merge_parts(manifest, out, base_dir)
    if written != int(manifest["bytes"]):
        bad.append("合并后 %d B，清单说 %d B" % (written, int(manifest["bytes"])))
    if digest != manifest["sha256"]:
        bad.append("合并后 sha256 %s 与清单 %s 不符" % (digest, manifest["sha256"]))
    claimed = manifest.get("sidecar_sha256")
    if claimed and claimed != manifest["sha256"]:
        bad.append("清单里的整包摘要与 <%s>.sha256 的记载不符（%s vs %s）"
                   % (manifest["pack"], manifest["sha256"], claimed))
    actual = sidecar_digest(base_dir / manifest["pack"])
    if actual and actual != manifest["sha256"]:
        bad.append("<%s>.sha256 与清单的整包摘要不符（侧车 %s）"
                   % (manifest["pack"], actual))
    return {"parts": len(manifest["parts"]), "checked": checked, "bytes": written,
            "sha256": digest, "bad": bad, "green": not bad}


# ---------------------------------------------------------------- 命令行

def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="pack_split.py",
        description="数据包分卷 / 合并 / 合并验证（sha256 清单 + 合并说明）",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="退出码：0 成功 / 1 不一致 / 2 用法 / 3 写不动")
    parser.add_argument("--pack", metavar="FILE", required=True,
                        help="包本体（分卷的目标；合并 / 验证时用来定位清单）")
    parser.add_argument("--out-dir", metavar="DIR",
                        help="片段与清单落哪（缺省 = 包所在目录）")
    parser.add_argument("--parts", type=int, default=None,
                        help=f"切几卷（缺省 {DEFAULT_PARTS}）")
    parser.add_argument("--part-size", metavar="SIZE", default=None,
                        help="按每卷字节数切（`1536MiB` / `1500MB`），与 --parts 二选一")
    parser.add_argument("--merge", action="store_true",
                        help="把片段拼回 --out（拼完比 sha256，不符就删掉产物）")
    parser.add_argument("--split", action="store_true",
                        help="显式分卷（缺省动作；与 --verify 一起用 = 先切再验）")
    parser.add_argument("--out", metavar="FILE", help="--merge 的落点")
    parser.add_argument("--verify", action="store_true",
                        help="**真的合并一遍**比整包 sha256：不带 --split 时只看盘上已切好的那份，"
                             "带 --split 时先切再验")
    parser.add_argument("--allow-large", action="store_true",
                        help="允许单卷超过 2 GiB（GitHub Releases 会拒收，要另找分发）")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(list(argv) if argv is not None else None)
    pack = Path(args.pack).expanduser()
    out_dir = Path(args.out_dir).expanduser() if args.out_dir else pack.parent
    do_split = args.split or not (args.verify or args.merge)
    # 分卷要读包本体；合并 / 验证只认清单 —— 发版场景里用户手上**只有片段与清单**，
    # 包本体正是要拼出来的那一个（所以这里不能要求它先存在）。
    if do_split and not pack.is_file():
        print("没有这个包：%s" % pack)
        return EXIT_USAGE
    try:
        if args.merge:
            manifest = load_manifest(pack)
            out = Path(args.out).expanduser() if args.out else pack
            digest, written = merge_parts(manifest, out, out_dir)
            print("- 合并 --------------------------------------------------")
            print("落点        %s" % out)
            print("字节        %s B（%.2f GiB）" % (f"{written:,}", gib(written)))
            print("sha256      %s" % digest)
            print("清单        %s（%s）"
                  % (manifest["sha256"], "一致" if digest == manifest["sha256"] else "不符"))
            if digest != manifest["sha256"]:
                print("合并出来的包与清单不符 —— 删掉它，别拿去装。")
                try:
                    out.unlink()
                except OSError:
                    pass
                return EXIT_MISMATCH
            return EXIT_OK

        if args.parts is not None and args.part_size is not None:
            print("--parts 与 --part-size 只用给一个")
            return EXIT_USAGE
        do_split = args.split or not (args.verify or args.merge)
        if do_split:
            sizes = plan_parts(pack.stat().st_size, args.parts,
                               parse_size(args.part_size) if args.part_size else None)
            manifest = split_pack(pack, out_dir, sizes, allow_large=args.allow_large)
        else:
            manifest = load_manifest(pack)          # --verify 只看盘上已经切好的那一份
    except ValueError as exc:
        print(str(exc))
        return EXIT_USAGE
    except PermissionError as exc:
        print("写不动：%s" % exc)
        return EXIT_WRITE
    except OSError as exc:
        print("分卷失败：%s" % exc)
        return EXIT_WRITE

    if do_split:
        print("- 分卷 --------------------------------------------------")
        print("包          %s（%s B = %.2f GiB）"
              % (pack, f"{manifest['bytes']:,}", gib(manifest["bytes"])))
        print("sha256      %s" % manifest["sha256"])
        for part in manifest["parts"]:
            print("  %-28s %14s B  %9s  %s"
                  % (part["name"], f"{part['bytes']:,}", human(part["bytes"]),
                     part["sha256"][:12]))
        print("清单        %s.parts.json / .parts.sha256 / .parts.txt"
              % (out_dir / pack.name))
    if not args.verify:
        if do_split:
            print("（要证明「按说明合并后摘要一致」，加 --verify）")
        return EXIT_OK

    tmp = out_dir / (pack.name + ".mergecheck")
    try:
        report = verify_parts(manifest, out_dir, tmp)
    finally:
        try:
            tmp.unlink()
        except FileNotFoundError:
            pass
    print("- 合并验证 ----------------------------------------------")
    print("逐卷         %d/%d 卷的 sha256 %s"
          % (report["checked"], report["parts"],
             "全对" if report["checked"] == report["parts"] and not report["bad"] else "有问题"))
    print("合并后       %s B，sha256 %s" % (f"{report['bytes']:,}", report["sha256"]))
    print("结论         %s" % ("一致（与清单、与 <%s>.sha256 同一条链）" % pack.name
                              if report["green"] else "不一致"))
    for line in report["bad"]:
        print("  %s" % line)
    return EXIT_OK if report["green"] else EXIT_MISMATCH


if __name__ == "__main__":
    raise SystemExit(main())
