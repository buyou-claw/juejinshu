# -*- coding: utf-8 -*-
"""公开面扫描：仓库里不该有的东西（行情数据 / 运行产物 / 凭据 / 私人绝对路径）。

用法
----
```
python analysis\\tools_scan_public.py                 # 扫「会进仓库的文件」
python analysis\\tools_scan_public.py --list-policy   # 逐条列出豁免与理由
python analysis\\tools_scan_public.py --show-exempt   # 把豁免命中也打出来（审账用）
python analysis\\tools_scan_public.py --json          # 给机器读
python analysis\\tools_scan_public.py --self-check    # 用合成样本证明它抓得住
```

退出码：`0` 没有未豁免命中 / `1` 有未豁免命中 / `2` 用法或环境不合格（不是 git 仓库、
`git` 不可用、参数写错）。

扫的是什么
----------
「会进仓库的文件」= `git ls-files --cached --others --exclude-standard`：已跟踪的，加上
还没被 `.gitignore` 挡住的未跟踪文件。**不扫** `.git/` 与被忽略的运行期目录 —— 那些本来
就不会进仓库；它们的忽略规则另由 `--check-ignore`（默认开）验证，规则被人删掉会当场报
`ignore-gap`，不必等下一次误提交。

四类硬禁
--------
1. **行情数据**：`.bin.z` / `.jjspack` / `.dat` / `.idx` / `coverage.db` / `daily.db` 等；
2. **存档与运行期产物**：`cache/`、`.tmp*`、`analysis/reports/fail/`、`.venv/`、
   `__pycache__/`、`*.log`、`analysis/reports/*.png`；
3. **凭据**：`*.keystore` / `*.jks` / `*.pem` / `*.key` / `.env` / `local.properties` 等；
4. **私人绝对路径**：盘符开头的路径（`X:` 后接斜杠或反斜杠）、`/home/<name>/`、
   `/Users/<name>/`（`http://` 不算）。

豁免不是「看不见」
------------------
仓库里有一批**生成物**与**冻结面**：门禁报告、历史审计账本、批次票据、Android 工程、
验收门与打包器里可被环境变量覆盖的本机兜底路径。它们在 `POLICY` 里逐条登记，输出会打印
豁免条数与理由；`--list-policy` 可以逐条复核。**改豁免必须在 `POLICY` 里写理由**，
不许靠改扫描逻辑让它消失。
"""
from __future__ import annotations

import argparse
import fnmatch
import json
import os
import re
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable

sys.stdout.reconfigure(encoding="utf-8")  # T1：控制台是 GBK

KIND_DATA = "data"
KIND_ARTIFACT = "artifact"
KIND_CREDENTIAL = "credential"
KIND_ABS_PATH = "abs-path"
KIND_IGNORE_GAP = "ignore-gap"

KIND_LABEL = {
    KIND_DATA: "行情/数据文件",
    KIND_ARTIFACT: "存档/运行期产物",
    KIND_CREDENTIAL: "凭据文件",
    KIND_ABS_PATH: "绝对路径",
    KIND_IGNORE_GAP: "忽略规则缺口",
}

#: 每类命中的「怎么处理」：红了要能照着做，不许只回一句「有未豁免命中」。
#: 判据是「这条凭什么是缺陷」——删得掉的删掉，删不掉的进 `POLICY` 并写理由。
KIND_FIX = {
    KIND_DATA: "删掉它（行情数据不进库）",
    KIND_ARTIFACT: "删掉它（运行期产物不进库）",
    KIND_CREDENTIAL: "立刻删掉它（凭据绝不入库）",
    KIND_ABS_PATH: "改成相对路径 / 环境变量；改不动就进 POLICY 并写理由",
    KIND_IGNORE_GAP: ".gitignore 补回这条规则",
}

#: 行情数据文件的后缀（大小写不敏感；`.part.state.json` 单独判）
DATA_SUFFIXES = (
    ".bin.z",
    ".jjspack",
    ".part",
    ".dat",
    ".idx",
    ".db",
    ".sqlite",
    ".sqlite3",
    ".zip",
    ".7z",
    ".rar",
    ".tar",
    ".tgz",
    ".gz",
)

#: 名字就是数据/进度的文件
DATA_NAMES = frozenset(
    {
        "coverage.db",
        "daily.db",
        "rights.dat",
        "rights.idx",
        "progress.jsonl",
        "finance.dat",
    }
)

CREDENTIAL_SUFFIXES = (".keystore", ".jks", ".pem", ".key", ".p12", ".pfx", ".kdbx")
CREDENTIAL_NAMES = frozenset(
    {".env", "id_rsa", "id_ed25519", "local.properties", "credential.json", "credentials.json"}
)
CREDENTIAL_GLOBS = ("credential*.json", "credentials*.json", "secret*.json", "secrets*.json", ".env.*")

#: 运行期产物/存档：路径形状（`*` 不跨目录，规则里显式写 `/`）
ARTIFACT_RE = re.compile(
    r"""(?ix)
      (^|/)(cache|\.venv|venv|__pycache__|\.pytest_cache|node_modules|\.gradle)/
    | (^|/)\.tmp[^/]*(/|$)
    | (^|/)analysis/reports/fail/
    | (^|/)analysis/reports/[^/]+\.png$
    | (^|/)[^/]+\.(log|pyc|pyo|orig|rej)$
    """
)

#: 私人绝对路径：盘符与 `home`/`Users` 目录。
#: 盘符那条不用再看冒号后面是不是 `//`：`http://` 的冒号前面是字母 `p`，已经被
#: 反向断言挡住；反过来，源码里的盘符加双反斜杠也必须算命中。
#: **盘符之后一路吃到「像路径的字符」为止**（票 04）：只报出「盘符 + 一个斜杠」三个字符时，
#: 读报告的人还得自己去那一行找是哪个路径 —— 红的文案要能直接照着处理。
#: 所以字符类把空白与中英标点/引号都排掉（真路径里不会出现它们）。
ABS_PATH_RE = re.compile(
    r"""(?x)
      (?<![A-Za-z0-9_])[A-Za-z]:[\\/][^\s"'`<>|()（）【】「」，。；：、]*
    | (?<![\w.-])/(?:home|Users)/[A-Za-z0-9._-]+(?:/|$)
    """
)


@dataclass(frozen=True)
class Policy:
    """一条豁免：路径 glob + 适用类别 + 理由（理由要能让人复核，不是「历史原因」四个字）。"""

    pattern: str
    kinds: tuple[str, ...]
    reason: str


#: 豁免表。新增一条之前先问：这是生成物、冻结面，还是「我的私人路径」？
#: 私人路径能改就改；改不动（生成物/不可变 ADR/本票禁改）才登记在这里。
POLICY: tuple[Policy, ...] = (
    Policy(
        "analysis/reports/*",
        (KIND_ABS_PATH,),
        "门禁报告由 `gate.py` / `accept_v0.py` / `journey.py` / `tablet_lab.py` 写出，"
        "`.gitattributes` 标了 merge=ours，`check_docs` 第 14 条要求入库；"
        "里面的路径是当时机器的读数（截图目录 / 资源库位置 / adb），不是源码或凭据",
    ),
    Policy(
        ".audit/*",
        (KIND_ABS_PATH,),
        "历史审计账本记录的是当时的命令与读数；里面的盘符是反例参数，不是可执行路径",
    ),
    Policy(
        ".scratch/*",
        (KIND_ABS_PATH,),
        "批次票据按 issue-tracker 生命周期「进行中入库、结项删除」；工作树路径是协议本身的记录对象",
    ),
    Policy(
        "android/*",
        (KIND_ABS_PATH,),
        "Android 工程不在本票改动面；Gradle 的本机解释器兜底路径可用 `-Ppython` 覆盖",
    ),
    Policy(
        "analysis/accept_v0.py",
        (KIND_ABS_PATH,),
        "验收门冻结；v1 主 clone 是第五跳数据探测，`JJS_V1_ROOT` / `YF_RESOURCE_LIB` 可覆盖",
    ),
    Policy(
        "tools/pack_build.py",
        (KIND_ABS_PATH,),
        "打包器行为冻结；`DEFAULT_V1_ROOT` 是本机兜底，`JJS_V1_ROOT` 可覆盖",
    ),
    Policy(
        "tools/exp.py",
        (KIND_ABS_PATH,),
        "体验启动器的本机兜底路径，`JJS_V1_ROOT` 可覆盖；改默认值会破坏 `start.cmd` 的第五跳",
    ),
    Policy(
        "tools/pool_build.py",
        (KIND_ABS_PATH,),
        "池子构建器的本机兜底路径，`JJS_V1_ROOT` 可覆盖",
    ),
    Policy(
        "tools/scan_lib.py",
        (KIND_ABS_PATH,),
        "数据不变量扫描的 `resolve_lib` 本机 v1 兜底路径（与 `tools/pool_build.py` 同一套），"
        "`JJS_V1_ROOT` 可覆盖",
    ),
    Policy(
        "analysis/gate.py",
        (KIND_ABS_PATH,),
        "门入口的本机数据兜底路径，`JJS_V1_ROOT` 可覆盖",
    ),
    Policy(
        "analysis/tablet_lab.py",
        (KIND_ABS_PATH,),
        "真机环的本机数据兜底路径，`JJS_V1_ROOT` 可覆盖",
    ),
    Policy(
        "analysis/tests/*",
        (KIND_ABS_PATH,),
        "pytest 用例用假盘符 / 临时目录构造边界（`test_core_paths` / `test_pack_file` / "
        "`test_kernel_server_gzip` 等；真实数据一律走 `tmp_path`），不指向本机",
    ),
    Policy(
        "analysis/cdp.py",
        (KIND_ABS_PATH,),
        "Microsoft Edge 的默认安装位置（`EDGE_CANDIDATES`，公共路径），不是私人目录",
    ),
    Policy(
        "juejinshu/launcher.py",
        (KIND_ABS_PATH,),
        "Microsoft Edge 的默认安装位置（`BROWSER_CANDIDATES`，公共路径），不是私人目录",
    ),
    Policy(
        "docs/adr/0009-*",
        (KIND_ABS_PATH,),
        "ADR 是不可变记录（`adr/0017` 的口径），改路径等于改写历史决策",
    ),
    Policy(
        "docs/adr/0016-*",
        (KIND_ABS_PATH,),
        "ADR 是不可变记录（`adr/0017` 的口径），改路径等于改写历史决策",
    ),
    Policy(
        "docs/adr/0017-*",
        (KIND_ABS_PATH,),
        "ADR 是不可变记录；§11.1 的落点是当时的交付路径",
    ),
    # ---- 票 04 接线时暴露的既有命中 -------------------------------------------
    # 这几处一直存在，但**在这张表被接进 `--lane docs` 之前没人跑过它**，所以没人登记。
    # 它们都在票 04 的写作用域之外（票 01 / 02 的文件、产品代码本批只读、不可变 ADR），
    # 改一行就是合并冲突 —— 按「改不动（生成物 / 不可变记录 / 本票禁改）才登记」的口径逐条登记。
    # **逐条登记、不放宽 `tools/*` 那条 glob**：放宽一条就等于放走真正该抓的私人路径。
    # 能改成相对路径的地方由各自那张票清理（清理完把这一条删掉）。
    Policy(
        "tools/factor_build.py",
        (KIND_ABS_PATH,),
        "票 01 的工具：`DEFAULT_V1_ROOT` / `DEFAULT_PACK_ROOT` 是本机兜底（`JJS_V1_ROOT` 可覆盖），"
        "模块头那段是本机运行命令示例",
    ),
    Policy(
        "tools/rebuild_lib.py",
        (KIND_ABS_PATH,),
        "票 01 的工具：`docs/09` 的**生成器**，命中的是它写进文档的「复跑」命令"
        "（与入库的 docs/09 必须逐字一致）",
    ),
    Policy(
        "tools/scan_adjust.py",
        (KIND_ABS_PATH,),
        "`JJS_V1_ROOT` 的本机兜底 + 模块头的运行命令示例；票 01 之后新增的工具脚本",
    ),
    Policy(
        "tools/snapshot_budget.py",
        (KIND_ABS_PATH,),
        "`DEFAULT_V1_ROOT` 是本机兜底（`JJS_V1_ROOT` 可覆盖），与 `tools/pack_build.py` 同一形状",
    ),
    Policy(
        "docs/09-数据质量.md",
        (KIND_ABS_PATH,),
        "票 02 的文档：§「复跑」那段是本机命令示例，由 `tools/rebuild_lib.py` 生成"
        "（改它要同时改生成器）",
    ),
    Policy(
        "docs/adr/0022-*",
        (KIND_ABS_PATH,),
        "ADR 是不可变记录（adr/0017 的口径）；§ 里点的包路径是当时的交付落点",
    ),
    Policy(
        "docs/adr/0023-*",
        (KIND_ABS_PATH,),
        "ADR 是不可变记录；命中的是解释「厂商空闲区残字不是字段」的那个盘符路径例子"
        "（`T0002` 那一段），不是本机路径",
    ),
    Policy(
        "juejinshu/data/rights.py",
        (KIND_ABS_PATH,),
        "产品代码本批只读（BRIEF §2）；命中是 docstring 里解释厂商空闲区残字的同一个例子，"
        "不是本机路径",
    ),
)

#: 忽略规则探针：这些路径必须被 `.gitignore` 挡住；挡不住就报 `ignore-gap`
IGNORE_PROBES: tuple[tuple[str, str], ...] = (
    ("cache/theme.json", "运行期状态目录"),
    (".tmp_probe/run.txt", "临时目录"),
    ("analysis/reports/fail/run.json", "失败诊断包"),
    (".venv/pyvenv.cfg", "Python 虚拟环境"),
    ("android/local.properties", "本机 SDK 路径"),
    ("android/app/build/outputs/apk/debug/app-debug.apk", "Gradle 产物"),
    ("juejinshu/__pycache__/x.pyc", "字节码"),
)

#: 单个文件最多记几条（避免一份报告刷屏；`--max-per-file 0` = 不设上限）
DEFAULT_MAX_PER_FILE = 4
#: 超过这个大小的文本文件只扫前 4 MiB（仓库里的证据 JSON 最大约 2 MiB）
MAX_TEXT_BYTES = 4 << 20


@dataclass(frozen=True)
class Finding:
    path: str
    line: int
    kind: str
    match: str
    detail: str = ""

    def as_dict(self) -> dict:
        return {
            "path": self.path,
            "line": self.line,
            "kind": self.kind,
            "match": self.match,
            "detail": self.detail,
        }


# ---------------------------------------------------------------- 文件清单


def _git(root: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["git", "-C", str(root), *args],
        capture_output=True,
        check=False,
    )


def list_files(root: Path) -> list[str]:
    """会进仓库的文件：已跟踪 + 未忽略的新文件（NUL 分隔，路径用 `/`）。"""
    proc = _git(root, "ls-files", "-z", "--cached", "--others", "--exclude-standard")
    if proc.returncode != 0:
        raise RuntimeError(
            "git ls-files 失败（不是 git 仓库，或 git 不可用）："
            + proc.stderr.decode("utf-8", "replace").strip()
        )
    raw = proc.stdout.split(b"\x00")
    return [p.decode("utf-8", "surrogateescape") for p in raw if p]


def check_ignore_rules(root: Path) -> list[Finding]:
    """`.gitignore` 必须挡住运行期目录；规则被删掉时当场报，不等误提交。"""
    gaps: list[Finding] = []
    for probe, label in IGNORE_PROBES:
        proc = _git(root, "check-ignore", "-q", "--no-index", "--", probe)
        if proc.returncode != 0:
            gaps.append(
                Finding(
                    path=probe,
                    line=0,
                    kind=KIND_IGNORE_GAP,
                    match=probe,
                    detail=f"{label}没有被 .gitignore 挡住",
                )
            )
    return gaps


# ---------------------------------------------------------------- 分类


def classify_path(path: str) -> list[tuple[str, str]]:
    """按路径判数据/产物/凭据；返回 `(kind, detail)` 列表。"""
    lowered = path.lower()
    name = lowered.rsplit("/", 1)[-1]
    hits: list[tuple[str, str]] = []

    if (
        lowered.endswith(DATA_SUFFIXES)
        or name in DATA_NAMES
        or lowered.endswith(".part.state.json")
    ):
        hits.append((KIND_DATA, "行情数据或数据包"))

    if ARTIFACT_RE.search(path):
        hits.append((KIND_ARTIFACT, "存档/运行期产物"))

    if (
        lowered.endswith(CREDENTIAL_SUFFIXES)
        or name in CREDENTIAL_NAMES
        or any(fnmatch.fnmatchcase(name, pattern) for pattern in CREDENTIAL_GLOBS)
    ):
        hits.append((KIND_CREDENTIAL, "凭据/密钥"))

    return hits


def scan_text(text: str) -> Iterable[tuple[int, str]]:
    """逐行找私人绝对路径，产出 `(行号, 命中的那段)`。"""
    for lineno, line in enumerate(text.splitlines(), start=1):
        for match in ABS_PATH_RE.finditer(line):
            yield lineno, match.group(0)


def _is_binary(raw: bytes) -> bool:
    return b"\x00" in raw[:8192]


def scan_file(root: Path, rel: str, max_per_file: int) -> list[Finding]:
    findings: list[Finding] = []

    for kind, detail in classify_path(rel):
        findings.append(Finding(path=rel, line=0, kind=kind, match=rel, detail=detail))

    absolute = root / rel
    try:
        raw = absolute.read_bytes()
    except OSError:
        return findings
    if _is_binary(raw):
        return findings

    text = raw[:MAX_TEXT_BYTES].decode("utf-8", "replace")
    count = 0
    for lineno, match in scan_text(text):
        findings.append(
            Finding(
                path=rel,
                line=lineno,
                kind=KIND_ABS_PATH,
                match=match,
                detail="私人绝对路径",
            )
        )
        count += 1
        if max_per_file and count >= max_per_file:
            break
    return findings


# ---------------------------------------------------------------- 豁免


def policy_for(path: str, kind: str) -> Policy | None:
    for policy in POLICY:
        if kind in policy.kinds and fnmatch.fnmatchcase(path, policy.pattern):
            return policy
    return None


def split_findings(findings: list[Finding]) -> tuple[list[Finding], list[tuple[Finding, str]]]:
    """把命中分成「未豁免」与「豁免（带理由）」。"""
    errors: list[Finding] = []
    exempt: list[tuple[Finding, str]] = []
    for finding in findings:
        policy = policy_for(finding.path, finding.kind)
        if policy is None:
            errors.append(finding)
        else:
            exempt.append((finding, policy.reason))
    return errors, exempt


# ---------------------------------------------------------------- 扫描入口


def scan(root: Path, max_per_file: int = DEFAULT_MAX_PER_FILE) -> dict:
    files = list_files(root)
    findings: list[Finding] = []
    findings.extend(check_ignore_rules(root))
    for rel in files:
        findings.extend(scan_file(root, rel, max_per_file))

    errors, exempt = split_findings(findings)
    counts: dict[str, int] = {}
    for finding in findings:
        counts[finding.kind] = counts.get(finding.kind, 0) + 1
    exempt_counts: dict[str, int] = {}
    for finding, _reason in exempt:
        exempt_counts[finding.kind] = exempt_counts.get(finding.kind, 0) + 1

    return {
        "root": str(root),
        "scanned": len(files),
        "findings": len(findings),
        "errors": [f.as_dict() for f in errors],
        "exempt": [
            {**f.as_dict(), "reason": reason} for f, reason in exempt
        ],
        "counts": counts,
        "exempt_counts": exempt_counts,
        "ok": not errors,
    }


def _print_finding(finding: Finding) -> None:
    """一条未豁免命中：**哪个文件哪一行、什么类别、怎么处理**（三样缺一不可）。

    行尾的 `← 怎么处理` 不只是给人看的：`gate.py --lane docs` 的这一步按同一行解析
    （`gate.parse_scan_findings`），红了它要点名到 `failures[]` 里去。
    """
    where = finding.path if not finding.line else f"{finding.path}:{finding.line}"
    label = KIND_LABEL.get(finding.kind, finding.kind)
    fix = KIND_FIX.get(finding.kind, "看这条命中，处理好再提交")
    print(f"  [{label}] {where}  {finding.match}  ← {fix}")


#: 红了之后的「怎么办」：这段是给**读钩子输出的人**看的，排在结论前面（尾巴一定读得到）。
FIX_HINT = (
    "[scan] 怎么处理：① 删掉命中的内容（私人路径能改就改：相对路径 / 环境变量 / tmp_path）；\n"
    "[scan]           ② 确实拆不掉的（生成物 / 冻结面 / 不归这张票管的文件）就加进 "
    "analysis/tools_scan_public.py 的 POLICY，\n"
    "[scan]              写清「为什么它必须留在这里」—— `--list-policy` 可逐条复核。"
    "改豁免必须在 POLICY 里写理由，不许靠改扫描逻辑让它消失。"
)


def print_report(result: dict, show_exempt: bool = False) -> None:
    print(f"[scan] 仓库：{result['root']}")
    print(f"[scan] 扫描文件：{result['scanned']} 个（已跟踪 + 未被忽略的新文件）")

    counts = result["counts"]
    if counts:
        parts = [f"{KIND_LABEL.get(k, k)} {v}" for k, v in sorted(counts.items())]
        print("[scan] 原始命中：" + "；".join(parts))
    else:
        print("[scan] 原始命中：0")

    exempt = result["exempt"]
    if exempt:
        by_kind: dict[str, list[dict]] = {}
        for item in exempt:
            by_kind.setdefault(item["kind"], []).append(item)
        print(f"[scan] 已登记豁免：{len(exempt)} 处（理由见 --list-policy）")
        for kind, items in sorted(by_kind.items()):
            print(f"  - {KIND_LABEL.get(kind, kind)}：{len(items)} 处")
            if show_exempt:
                for item in items:
                    reason = item["reason"]
                    print(f"      {item['path']}:{item['line']}  {item['match']}  ← {reason}")

    errors = result["errors"]
    if errors:
        print(f"[scan] 未豁免命中：{len(errors)} 处")
        for raw in errors:
            _print_finding(Finding(**{k: raw[k] for k in ("path", "line", "kind", "match", "detail")}))
        print(FIX_HINT)
    else:
        print("[scan] 未豁免命中：0 处")

    print("[scan] 结论：" + ("0 处未豁免（退出 0）" if result["ok"] else "有未豁免命中（退出 1）"))


def print_policy() -> None:
    print("[policy] 豁免表（路径 glob / 类别 / 理由）")
    for policy in POLICY:
        kinds = "、".join(KIND_LABEL.get(k, k) for k in policy.kinds)
        print(f"  - {policy.pattern}  [{kinds}]")
        print(f"      {policy.reason}")


def _self_check() -> int:
    """用合成样本证明分类器抓得住；不读仓库。"""
    fake_drive = "C:" + "\\Users\\someone\\work"
    home_path = "/" + "home" + "/someone/work"
    cases: list[tuple[str, str, bool]] = [
        ("src/app.py", fake_drive, True),
        ("src/app.py", home_path, True),
        ("src/app.py", "http://127.0.0.1:8000/", False),
        ("src/app.py", "resource_lib", False),
    ]
    failures: list[str] = []
    for rel, text, expected in cases:
        hits = list(scan_text(text))
        got = bool(hits)
        if got != expected:
            failures.append(f"文本分类错误：{rel} {text!r} 期望 {expected} 实际 {got}")

    # 报出来的**那一整段**要是能照着处理的东西（票 04：红了别只回一个盘符）
    shown = [match for _line, match in scan_text("见 " + fake_drive + " 里的文件。")]
    if shown != [fake_drive]:
        failures.append(f"命中文案不完整：{shown!r} 期望 {[fake_drive]!r}")
    tail_fix = [match for _line, match in scan_text("路径 " + fake_drive + "）后面跟着标点")]
    if tail_fix != [fake_drive]:
        failures.append(f"命中把标点也吃进去了：{tail_fix!r}")

    path_cases: list[tuple[str, str, bool]] = [
        ("bars/sh600000.bin.z", KIND_DATA, True),
        ("data/full.jjspack", KIND_DATA, True),
        ("cache/theme.json", KIND_ARTIFACT, True),
        (".tmp_probe/run.txt", KIND_ARTIFACT, True),
        ("analysis/reports/fail/run.json", KIND_ARTIFACT, True),
        ("deploy/release.keystore", KIND_CREDENTIAL, True),
        ("config/credential.json", KIND_CREDENTIAL, True),
        ("juejinshu/ui/app.js", KIND_DATA, False),
        ("docs/02-界面规格.md", KIND_CREDENTIAL, False),
    ]
    for rel, kind, expected in path_cases:
        got = any(hit_kind == kind for hit_kind, _detail in classify_path(rel))
        if got != expected:
            failures.append(f"路径分类错误：{rel} 类别 {kind} 期望 {expected} 实际 {got}")

    # 豁免只对登记过的路径生效
    if policy_for("analysis/reports/journey.json", KIND_ABS_PATH) is None:
        failures.append("豁免表失效：analysis/reports/* 应该被登记")
    if policy_for("juejinshu/ui/app.js", KIND_ABS_PATH) is not None:
        failures.append("豁免表过宽：juejinshu/ui/app.js 不该被豁免")
    # 豁免是**按类别**生效的（票 04 加了 9 条只针对绝对路径的登记）：同一条登记的路径上
    # 出现凭据 / 行情数据仍然要红 —— 否则一条「路径示例」的豁免就顺手放走了一个 .pem。
    for path in ("tools/snapshot_budget.py",
                 "docs/09-数据质量.md", "juejinshu/data/rights.py"):
        for kind in (KIND_DATA, KIND_CREDENTIAL):
            if policy_for(path, kind) is not None:
                failures.append(f"豁免表过宽：{path} 只该豁免绝对路径一类，不该放走 {kind}")
    # 我们自己的生成物不许靠豁免过关（评审 R1 的 S1）：`analysis/pool-counts.json` 进仓库，
    # 「私人绝对路径不许混进会进仓库的文件」这条判据对它**从第一天**就该成立。
    # 生成器已经只写目录名 + 指纹（`tools/pool_build.py` 的 `_library_state`）；
    # 谁把它改回写绝对路径、再给这条登记豁免，自检就红。
    for kind in (KIND_ABS_PATH, KIND_DATA, KIND_CREDENTIAL, KIND_ARTIFACT):
        if policy_for("analysis/pool-counts.json", kind) is not None:
            failures.append("analysis/pool-counts.json 不该被任何类别豁免"
                            "（生成物要可携带：只留目录名 + 指纹）")

    if failures:
        for line in failures:
            print("[self-check] " + line)
        print(f"[self-check] 失败 {len(failures)} 项")
        return 1
    print("[self-check] 通过：路径/文本分类与豁免边界都符合预期")
    return 0


# ---------------------------------------------------------------- CLI


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="tools_scan_public.py",
        description="扫描仓库公开面：数据文件 / 运行产物 / 凭据 / 私人绝对路径。"
        "退出码 0=干净、1=有未豁免命中、2=用法或环境不合格。",
    )
    parser.add_argument("--root", default=str(Path(__file__).resolve().parents[1]), help="仓库根（默认脚本所在仓库）")
    parser.add_argument("--json", action="store_true", help="输出 JSON（给机器读）")
    parser.add_argument("--list-policy", action="store_true", help="列出全部豁免与理由")
    parser.add_argument("--show-exempt", action="store_true", help="把豁免命中也逐条打印（审账用）")
    parser.add_argument("--max-per-file", type=int, default=DEFAULT_MAX_PER_FILE, help="单个文件最多记几条（0=不设上限）")
    parser.add_argument("--self-check", action="store_true", help="用合成样本自检分类器，不读仓库")
    args = parser.parse_args(argv)

    if args.list_policy:
        print_policy()
        return 0
    if args.self_check:
        return _self_check()

    root = Path(args.root).resolve()
    try:
        result = scan(root, max_per_file=max(0, args.max_per_file))
    except RuntimeError as exc:
        print(f"[scan] 环境不合格：{exc}", file=sys.stderr)
        return 2

    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        print_report(result, show_exempt=args.show_exempt)
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
