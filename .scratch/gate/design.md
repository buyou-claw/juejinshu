# `analysis/gate.py` 设计（模块形状 / gate.json / 迁移四步）

> 规格：`docs/05-测试框架.md`（2026-11-22 定稿）。本文只给形状与验收判据，**不含实现**。
> 基线：HEAD `2a57f33`，分支 `v0-integration`；实测时间 2026-11-22 下午，本机空闲。

## 0 落地前先校正的七条事实

规格里几个数字与今天的树对不上。设计按实测走，规格随后补更正（改 `docs/05`，不改代码）。

| # | 规格说 | 实测 | 对设计的影响 |
|---|---|---|---|
| F1 | `uiapp.App(` 20 处（§5 "第一批 18/20"） | **35 处 / 15 文件** | 共享的收益上限按 35 算 |
| F2 | 16 个 `*_ui.py` | **11 个**（+4 个漏网 +`test_cdp_smoke.py`） | 车道计数按 15/16 文件 |
| F3 | 漏网 4 文件 9 处（判据 = 出现 `uiapp.App(` 或 `import uiapp`） | 还有第 5 个：`test_cdp_smoke.py` 7 用例直连 `cdp.CDP`，**今天的快车道里真起 Edge**；规格判据抓不到它 | 第 7 条检查的判据要含 `cdp.CDP(` / `import cdp` |
| F4 | §4：`--lane fast` 下"任何子进程启动直接抛" | L2 用例（`test_kernel_*`、`test_shell_launcher`）**必须**起子进程，照字面做会灭掉半条快车道 | 守卫只拦**浏览器**（`uiapp.App.__init__` / `cdp.CDP.launch`），不拦子进程 |
| F5 | §6：`step.txt`"门（已有）" | 门里没有 step.txt、没有诊断包目录；只有一处内联 diagnosis 字符串（`accept_v0.py:1498`） | 诊断包六件**全是新活**，是第 3 步的主要工作量 |
| F6 | `ui` 约 200 s，"成本主要是 20 处 App 启停" | `ui` 实测 **176.03 s**（118 passed / 1 skipped）；一次 App 启停 **2.04 s** ⇒ 35 处 ≈ **71 s**（40%）；单条 `test_speeds_really_scale_the_number_of_bars_advanced` **28.13 s** | ≤120 s 不能只靠共享实例凑出来（见 §5 与 R1） |
| F7 | §4 注册 `slow` | `slow` 至今 0 使用；`test_accept_run.py:14` 留了注释"pytest.ini 不归本票" | 第 1 步顺手把该文件的 `ACCEPT_V0_SKIP_SLOW` 换成正牌 `@pytest.mark.slow` |

用例基线（`pytest --collect-only -q`，0.71 s）：**总计 1000**。分层：
`ui` 126（119 + cdp_smoke 7）／`gate` 8（`test_accept_run` 3 + `test_accept_v0` 5）／其余 **866**。
39 键 = 31 行键 + 7 流程键 + 1 旁支（`menu.no_linetool`），唯一来源 `accept_v0.ALL_KEYS`。

## 1 调用方视图（先写这个，类型从它长出来）

```powershell
python analysis\gate.py                       # 默认 fast
python analysis\gate.py --lane docs           # 提交前（0.7 s）
python analysis\gate.py --lane fast           # 迭代门（今天 69.4 s，目标 ≤50 s）
python analysis\gate.py --lane ui             # 改界面（今天 176 s）
python analysis\gate.py --lane e2e            # 只问 39 键（74.6 s）
python analysis\gate.py --lane teeth          # 门自己不许说假话
python analysis\gate.py --lane full           # 收工
python analysis\gate.py --lane docs,fast -q   # 并列（pre-commit 用这一条）
python analysis\gate.py --lane soak --repeat 3 --seed 42
python analysis\gate.py --changed             # 读 diff 自己选
python analysis\gate.py --key chart.indicators    # 只跑绑该键的用例（跨层，排除 gate 层）
python analysis\gate.py --lane fast --key start.span
```

退出码：`0` 全绿 / `1` 产品红 / `2` 环境、结论无效或用法错误（重跑或改参数）。尾行：

```
[gate] lane=fast ok=1 exit=0 866 passed 0 failed 44.2s HEAD=2a57f33 dirty=0
```

## 2 模块形状

### 2.1 文件

| 文件 | 角色 | 动没动产品代码 |
|---|---|---|
| `analysis/gate.py` | **唯一入口**：选 → 跑 → 判 → 写报告 | 否（新文件） |
| `analysis/l3.py` | L3 宿主：App 池（键控）+ 复位 + 诊断包 + 计数 | 否（新文件） |
| `analysis/uiapp.py` | 只加能力：`reset_to_home` / `click_until` / `last_action` / `diagnostics` | 否（测试宿主） |
| `analysis/tests/conftest.py` | 车道守卫 + `--jjs-key` 收集过滤 + ui 失败钩子 | 否 |
| `pytest.ini` | 7 个 marker + `--strict-markers` + `testpaths` | 否（新文件） |
| `analysis/check_docs.py` | 第 7、8 条检查（现有 7/8/9 顺延为 9/10/11） | 否 |
| `analysis/accept_v0.py` | `_goto_home`/`ensure_clean`/`_click_retry` 改成调用 uiapp | 否（39 键与判据逐个不动） |
| `analysis/tests/test_gate_plan.py` | 八条映射 + 选择器 + 报告 schema 的单测 | 否（新文件） |
| `.githooks/pre-commit` | 换 `gate.py --lane docs,fast -q` | 否 |
| `.gitignore` | 加 `analysis/reports/fail/` | 否 |

### 2.2 `analysis/gate.py`

```python
Lane = Literal["docs", "fast", "ui", "e2e", "teeth", "full", "soak"]
LANES: tuple[Lane, ...]                      # 顺序即执行顺序（docs→fast→ui→e2e→teeth→full→soak）
EXIT_OK, EXIT_RED, EXIT_ENV = 0, 1, 2
StepKind = Literal["docs", "pytest", "accept", "selfcheck"]

@dataclass(frozen=True)
class Selection:                              # 「跑什么」的纯值
    lanes: frozenset[Lane] = frozenset({"fast"})
    markers: frozenset[str] = frozenset()      # 只收窄 fast 车道（§7 的 domain/kernel）
    files: tuple[str, ...] = ()                # 只给「改了 analysis/tests/**」用：精确文件
    keys: tuple[str, ...] = ()                 # 已按 ALL_KEYS 校过
    repeat: int = 1
    changed: tuple[str, ...] = ()
    forced: Lane | None = None
    reason: str = ""                            # 一句话：「为什么是这些」

@dataclass(frozen=True)
class PlannedStep:
    kind: StepKind
    lane: str                                  # 报告里的 lanes[].name
    argv: tuple[str, ...]                      # 完整命令行，报告可直接复现
    timeout_s: int

@dataclass(frozen=True)
class Plan:
    selection: Selection
    steps: tuple[PlannedStep, ...]
    notes: tuple[str, ...]                     # 给控制台与 gate.json.notes 的提醒

# —— 选（纯函数，不碰磁盘）——
def selection_of(lane_spec: str | None, *, changed: bool, keys: Sequence[str],
                 repeat: int) -> Selection
def plan_from_changed(paths: Sequence[str], *, lane_spec: str | None = None,
                      keys: Sequence[str] = (), repeat: int = 3) -> Plan   # §7 八条
def plan(sel: Selection, *, timeout_s: int = 600) -> Plan
def changed_paths() -> list[str]              # git diff --name-only HEAD + ls-files --others

# —— 跑（子进程；不 import pytest，不调用 accept_v0 的任何运行函数）——
def run(plan: Plan, *, json_path: Path | None = None, keep: bool = False,
        quiet: bool = False, seed: int | None = None) -> Report
def _run_step(step: PlannedStep, env: Mapping[str, str]) -> LaneResult

# —— 判（纯函数）——
def parse_pytest(stdout: str) -> dict          # passed/failed/skipped/errors/failures[]
def verdict(results: Sequence[LaneResult], *, stale: bool, fatal: str | None
            ) -> tuple[bool, int, str]         # (ok, exit, verdict 词)

# —— 写 ——
def write_report(report: Report, path: Path) -> None    # store.write_json_atomic（T6）
def tail_line(report: Report) -> str
def main(argv: Sequence[str] | None = None) -> int
```

承载决定（load-bearing）：

- **三层切开**：`selection_of`/`plan_from_changed`/`plan` 纯输入输出，`run` 只起子进程，`verdict` 只读结果。
  八条映射与退出码因此可以**在 tmp git 仓库里单测**，不用起浏览器（§10 第 2 步的验收就靠这条）。
- **`gate.py` 的唯一 import 面**：`analysis.accept_v0.ALL_KEYS`、`analysis.accept_v0.git_info`、
  `juejinshu.core.store.write_json_atomic`。39 键与 SHA 戳**不抄第二份**（"hand-synced list" 的反面）；
  不 import `uiapp`/`cdp`/`pytest`（子进程边界让"环境失败"可归因，也让 gate 不会因产品 import 崩掉）。
- **报告只有一个写者**：`gate.json` 只由 gate.py 整份重写；`accept_v0.json` 只由 accept_v0 写，
  gate 只读它、在 `lanes[].report` 里指过去。不做增量合并。
- **每个 step 的子进程 env**：`JJS_LANE=<当前车道>`、`JJS_SEED`、`JJS_BUNDLE_DIR=<本次诊断包目录>`、
  `PYTHONIOENCODING=utf-8`、`JJS_GATE=1`。`JJS_BUNDLE_DIR` 由 gate.py 先建好再传，
  conftest 失败时往里写四件、gate 补 `pytest.txt` —— **诊断包路径只有一个生产者**。
- **`--key` 单独给**时跨层只跑带该键的用例（`-m "key and not gate"` + `--jjs-key`），
  `lanes[].name = "keys"`；与 `--lane` 同给则是交集。`gate` 层永不参与（它测的是门本身）。
- **选择为空 = 退出 2**，不是绿。"0 passed" 是静默通过的最常见形态。

### 2.3 `analysis/l3.py`（第 3 步）

```python
@dataclass(frozen=True)
class AppSpec:                     # 池的键 = 构造参数的全量值
    root: str                      # 规范化绝对路径
    resource_lib: str
    seed: int | None
    window_size: tuple[int, int]
    page: str | None
    env: tuple[tuple[str, str], ...]        # 排序后元组，可哈希

class Session:
    def __init__(self, *, isolate: bool = False) -> None
    def app(self, **overrides) -> App        # 池取或新建；取用前后各 reset_to_home()
    def release(self, app: App) -> None      # 复位；isolate 时 close
    def counters(self) -> dict[str, int]     # instances / resets / retries / leaks
    def bundle_for(self, nodeid: str) -> Path
    def close(self) -> None                  # sessionfinish：关池
```

对外只有三样：`app` fixture、`L3_SPEC` 模块常量、`JJS_L3_ISOLATE=1` 开关。

### 2.4 `analysis/uiapp.py` 新增（能力，不改既有语义）

```python
class App:
    last_action: dict[str, Any]      # {"verb": "click", "id": "nav.home", "ts": ...}（step.txt 的来源）
    retries: int                     # click_until 累计重试次数（gate.json 的 lanes[].retries）
    def reset_to_home(self, *, timeout: float = 20.0, tries: int = 3) -> None
    def click_until(self, data_id: str, pred: Callable[[], bool], *,
                    tries: int = 3, per: float = 8.0) -> bool
    def diagnostics(self, where: Path, *, shot: str | None = "failure") -> list[Path]
```

`reset_to_home` 的契约（`docs/05` §5 的判据 + 现 `ensure_clean` 的收尾，**合并成一份**）：

1. 关浮层：`chart.menu`（Esc）、`theme.tweaks`（关闭钮）、下单框（Esc）、存档抽屉；
2. 等 `nav.home` **真能点**（`visible` 且非 0 尺寸）再点，点完等屏真的切过去（最多 3 次）；
3. 终态三条：`phase == "idle"`、`document.body.dataset.screen == "home"`、`JJS.state.pinned === null`；
4. 失败抛 `AppError`（带现场：当前屏、phase、pinned、哪个浮层还开着）。

`accept_v0._goto_home` / `ensure_clean` 改成调用它，并保留**翻译层**：

```python
def _goto_home(g, timeout=20.0):
    try:    g.app.reset_to_home(timeout=timeout)
    except uiapp.AppError as exc: raise StepFail(str(exc))   # 产品红/环境红的分类不许变
```

这一层是硬约束：把 `AppError` 直接漏出去，`Gate.run` 会走 `except Exception` 分支去判浏览器是否掉线，
`nav.back` 这类步骤的 `env`/`fail` 分类会跟今天不一样 —— 39 键的判据事实上被改了。

### 2.5 `pytest.ini`

```ini
[pytest]
testpaths = analysis/tests
addopts = -q --strict-markers
markers =
    domain: L1 纯逻辑（core/domain/data 口径）
    kernel: L2 内核/协议（bridge/server/providers/store）
    ui:     L3 真内核 + headless Edge
    gate:   L4 门本体/牙齿（跑 accept_v0）
    slow:   真起浏览器或跑整局的用例（只给 -m "not slow" 用）
    key(key): 绑 docs/03 §14 的步骤键
    isolate: 该文件的 ui 用例不许复用共享实例
```

注册 7 个（规格只列了 5 个）：`key` 与 `isolate` 不注册，`--strict-markers` 会直接红。
`slow` 第 1 步只给 `test_accept_run.py` 用（把 `ACCEPT_V0_SKIP_SLOW` 换成它），
**不给任何 fast 用例挂** —— 挂上就等于减少快车道用例数，与"用例数不减"的判据冲突（R3）。

### 2.6 车道 → 选择（唯一表）

| 车道 | kind | 选择 | 今天 | 目标 |
|---|---|---|---|---|
| `docs` | 子进程 | `python analysis/check_docs.py` | 0.7 s | ≤2 s |
| `fast` | pytest | `-m "(<markers>) and not ui and not gate and not slow"` | 69.4 s / 873 | ≤50 s |
| `ui` | pytest | `-m "ui"` | 176 s / 119 | 见 R1 |
| `e2e` | 子进程 | `python analysis/accept_v0.py --json <tmp>` | 74.6 s | 不变 |
| `teeth` | 子进程 + pytest | `accept_v0 --selfcheck` **+** `-m "gate"`（`test_accept_run` 接 `slow`） | ~75 s + 8 用例 | 不变 |
| `full` | 组合 | `docs` + pytest 无 `-m`（1000）+ `e2e` | 5–7 min | 4–5 min |
| `soak` | 组合×N | 内层车道（默认 `ui`，`--lane soak,e2e` 可换）同 seed 连跑 | N× | — |

`gate` 层的 8 个用例只由 `teeth`（和 `full` 的无过滤跑）执行 —— 它们在验"门会不会红"，
和 `accept_v0 --selfcheck` 是同一类东西。这样 `full` 不必为它们多付一遍真门时间。

### 2.7 第 7、8 条检查（`check_docs.py`）

现有 1–6 + 卫生两条，新加两条排到第 7、8 位，原 7/8/9 顺延为 9/10/11；docstring 的"六件事"改"八件事"。

- **第 7 条 · 层的声明必须与行为一致**
  - (a) 凡测试文件出现 `uiapp.App(`、`from analysis import uiapp`、`import uiapp`、`cdp.CDP(`、
    `from analysis import cdp`、`import cdp` 之一 ⇒ 模块级 `pytestmark` 必须含 `pytest.mark.ui`
    （比规格多出的两个 cdp 判据抓 `test_cdp_smoke.py`，F3）；
  - (b) 模块级 `pytestmark` 必须含 `domain|kernel|ui|gate` 之一（90 个文件一次机械分类）；
  - (c) 防"顺手把 skip 丢掉"：文件里引用了 `requires_lib`/`requires_v1` 的，模块级 `pytestmark`
    必须仍含它（今天 `test_order_ui.py:31`、`test_replay_ui.py:28` 是 `pytestmark = requires_lib`，
    改成单值时最容易把它覆盖掉，测试会在没资源库的机器上假红）；
  - (d) `pytest.ini` 必须注册 7 个 mark（`--strict-markers` 红起来时要能一眼看出是漏注册）。
- **第 8 条 · 39 个键每个都得有非 gate 用例**
  - 用 `accept_v0.ALL_KEYS` 当清单，扫 `analysis/tests/test_*.py` 的 `pytest.mark.key("...")`；
  - 某个键只被 `gate` 层覆盖 ⇒ 红，并点名该去哪个文件加；
  - 反向：`mark.key` 里出现 `ALL_KEYS` 之外的键 ⇒ 红（拼错不许静默失效）。

两条都用 `ast.parse`（90 文件、毫秒级，`docs` 车道 2 s 预算够）。第 8 条必须与它的打标在**同一提交**落地，
否则从落地那一刻起 `docs` 车道就是红的，`pre-commit` 会把所有人挡在门外。

## 3 `gate.json` schema（v1.0，字段只增不改）

```json
{
  "version": "1.0",
  "lane": "docs,fast",
  "ok": true,
  "exit": 0,
  "verdict": "green",
  "started_at": "2026-11-22T15:02:11+08:00",
  "finished_at": "2026-11-22T15:03:20+08:00",
  "duration_ms": 69400,
  "git": {"branch": "v0-integration", "head": "2a57f33", "head_after": "2a57f33", "dirty": "0"},
  "stale": false,
  "seed": null,
  "repeat": 1,
  "timeout_s": 600,
  "filters": {"lane_spec": "docs,fast", "markers": [], "files": [], "keys": [],
              "changed": [], "forced": null, "reason": "显式 --lane"},
  "lanes": [
    {"name": "docs", "kind": "docs", "ok": true, "exit": 0, "duration_ms": 740,
     "passed": 0, "failed": 0, "skipped": 0, "errors": 0,
     "retries": null, "instances": null,
     "selector": "analysis/check_docs.py", "report": null, "env_reason": null},
    {"name": "fast", "kind": "pytest", "ok": true, "exit": 0, "duration_ms": 44200,
     "passed": 866, "failed": 0, "skipped": 0, "errors": 0,
     "retries": null, "instances": null,
     "selector": "analysis/tests -m \"not ui and not gate and not slow\"",
     "report": null, "env_reason": null}
  ],
  "failures": [
    {"lane": "ui", "test": "analysis/tests/test_live_ui.py::test_start_lands_on_live_screen_under_two_seconds",
     "key": "chart.daily", "status": "fail", "retries": 1,
     "bundle": "analysis/reports/fail/ui-20261122-150211/01-test-start-lands/",
     "detail": "nav.settings：期望 screen=settings，实际 home"}
  ],
  "artifacts_failed": 0,
  "notes": ["docs/01 改过 → 强制 full（--lane 未收窄）"],
  "host": {"python": "3.14.7", "pytest": "9.1.1", "os": "Windows-11", "lane_env": "JJS_LANE=fast"}
}
```

规格里已有的字段一个不改（`version/lane/ok/exit/duration_ms/started_at/git/stale/lanes/failures`），
新增的是 `verdict`、`finished_at`、`seed`、`repeat`、`timeout_s`、`filters`、`host`、
`lanes[].{kind,errors,retries,instances,selector,report,env_reason}`、`failures[].{lane,status,detail}`。

约定（写进 `docs/05` §3）：

- `lane` 是**原样的车道串**（逗号并列就照抄）；`--changed` 时写 `changed:<推导出的车道串>`；只有 `--key` 时写 `keys`。
- `lanes[]` 顺序 = 执行顺序；`soak` 的内层记成 `name = "soak[ui]"`。
- `retries` / `instances` 用 `null` 表示"这条车道不产这类信息"，**不是 0**。
- `failures[]` 每条都指向一个目录；目录里六件（§6）。一个车道跑里多条失败 = 同一 `<lane>-<stamp>/` 下多条子目录。
- `ok` = 所有 `lanes[].ok` 且非 `stale` 且无 `fatal`。
- `exit` 只由 `verdict()` 推一次：

| 情形 | verdict | exit |
|---|---|---|
| 任一 product failure（`lanes[].failed > 0` 或 accept_v0 `verdict=red`） | `red` | 1 |
| 只有 env（accept_v0 `verdict=env`，或车道 `env_reason` 非空） | `env` | 2 |
| `head != head_after` | `stale` | 2 |
| 用法错误 / 选择为空 / 超时被杀 / gate 自身崩溃（且没有产品红） | `crash` | 2 |
| 其余 | `green` | 0 |

`red` 优先于 `env`：确定性的事实先报，环境红的下一步是"重跑一次"，产品红不是。
`stale` 升成 `2`（accept_v0 今天只警告）：规格说"那份不算结论"，那它就不该是 0。

## 4 迁移四步与验收判据

"跑过"= 命令 + 实测数字贴进提交说明。没有数字的步骤不算完成。

### 第 1 步 · marker 化 + 车道守卫 + 第 7 条检查

做：`pytest.ini`；90 个测试文件机械分类（一次性脚本产出 + 人工复核约 15 个存疑文件）；
16 个碰浏览器的文件挂 `ui`（含 `test_cdp_smoke.py`，并合并已有的 `requires_lib`）；
`conftest.py` 装守卫（`JJS_LANE ∈ {docs, fast}` 时 `uiapp.App.__init__` / `cdp.CDP.launch` 直接抛，
带一条指向 `docs/05` §4 的错误文案）；`check_docs.py` 第 7 条 + 编号顺延；`test_accept_run.py` 换 `@pytest.mark.slow`。

验收：
1. `pytest analysis/tests -m "not ui and not gate and not slow" -q` ⇒ **866 passed**，**≤50 s**（今天 873 / 69.4 s；
   省下来的 9×2.04 s App + 7×1.04 s CDP 要对得上账）。
2. `pytest analysis/tests -m ui --collect-only -q | tail -1` ⇒ **126**；`-m "" ` ⇒ **1000**（用例数一分不减）。
3. 快车道**零浏览器**：临时把一个 `test_data_home_section.py` 的 `ui` 改成 `domain`，快车道必须红、文案点名该文件；
   改回来即绿（演示一次，不入库）。
4. `check_docs.py` ⇒ 退出 0，打印"八件事"；同一演示（第 3 条那处改错）下第 7 条必须点名。
5. `@pytest.mark.typo` 临时写进任一文件 ⇒ `--strict-markers` 直接报错（演示后删除）。
6. `pre-commit` 不动：`check_docs + run_tests --fast` 墙钟仍 ≤70 s。

### 第 2 步 · `gate.py` + `gate.json` + `--changed` / `--key` + 第 8 条

拆三个可独立验证的小单元，按序做：

- **2a 骨架**：七车道表、`plan`、`run`、`verdict`、`gate.json`、尾行。
  验收：`--lane docs` 退出 0 且 ≤2 s；`--lane fast` 的 `passed` 与直接跑 pytest 一致；
  `--lane e2e` 与当次 `accept_v0.py` 的退出码**完全一致**（各跑 3 次比对，seed 可不同）；
  故意改坏 `check_docs` 一条 ⇒ `--lane docs` 退出 1 且 `verdict=red`；
  临时改一行 `docs/01` 制造 `stale` ⇒ `verdict=stale`、退出 2；
  `test_gate_plan.py` 断言 `gate.json` 必填键都在且类型对（含 `retries: null`）。
- **2b `--changed`**：八条映射 + `Selection` 求交 + `forced`。
  验收：八条映射各一条单测（tmp git 仓库造 8 种 diff，断言 `lanes/markers/files/forced`）；
  `docs/01` 改动在 `--lane fast` 下仍强制 `full` 并写 `notes`；干净树 ⇒ 一条 note + 跑 `fast`（不许静默绿）；
  `analysis/tests/**` 只跑被改的文件；`--changed` 读得到未跟踪文件（今天 `docs/05` 就是未跟踪的）。
- **2c `--key`**：conftest 的 `--jjs-key` 收集过滤；39 键打标；第 8 条检查。
  验收：`--key chart.indicators` 跑到的用例数 = 打标数，且不含 `gate` 层；
  未知键 ⇒ 退出 2、不跑；某键只被 gate 覆盖 ⇒ 退出 2 且文案指向第 8 条；
  第 8 条 **39/39** 通过，删掉任一 `mark.key` 必须点名该键；
  打标与第 8 条在**同一提交**（否则 `docs` 车道从落地起就红）。
- **2d 钩子换门**：`pre-commit` 改 `gate.py --lane docs,fast -q`。
  验收：钩子墙钟 ≤55 s；故意改坏一条 fast 断言 ⇒ 提交被拒且尾行能一眼读出红在哪条车道。

### 第 3 步 · `ui` 共享实例 + `reset_to_home` 下沉 + 诊断包

- **3a 下沉**（先做，风险最高、最容易验证）：`reset_to_home`、`click_until`、`last_action`、
  `diagnostics` 进 `uiapp`；`accept_v0` 的 `_goto_home`/`ensure_clean`/`_click_retry` 改成调用，
  保留 `AppError → StepFail` 翻译层（§2.4）。
  验收：`accept_v0.py` 连跑 2 次全绿，`steps` 的 39 个 key、顺序、`detail` 形态与今天逐字相同
  （`git diff` 只碰三个函数的**函数体**）；`--selfcheck` 仍退出 0；人为让 `reset_to_home` 失败 ⇒
  `nav.back` 仍判 `fail`（不是 `env`）。
- **3b 池 + 逐文件切换**：`l3.Session`、`conftest` 的 `app` fixture、`L3_SPEC`。
  **共享子集按文件 opt-in**：文件声明 `L3_SPEC = {"seed": ...}` 并把本地 fixture 删掉才算切过来；
  一对一（重启后还在/参数变体/生命周期）和 `test_uiapp_smoke.py` 一律 `isolate`。
  验收：`ui` 车道 `instances` ≤20（今天 35）、墙钟 ≤150 s（今天 176 s）、**用例数 126 不减**、
  连跑 3 次全绿；`JJS_L3_ISOLATE=1` 下同样全绿（退回旧行为，证明自愈开关真的自愈）；
  `gate.json.lanes[].instances` 有值且与实际启停次数一致。
- **3c 诊断包**：`fail/<lane>-<stamp>/NN-<slug>/` 六件；滚动留 5 份；`.gitignore` 加目录。
  验收：人为在 `ui` 车道造一次失败 ⇒ 六件齐全（`step.txt` 里有控件编号 + 期望 + 实际 + 该步耗时），
  `failures[0].bundle` 指过去；连造 7 次 ⇒ 只剩 5 份；`--keep` ⇒ 7 份都在；
  截图失败只进 `artifacts_failed`、不判红；`git status` 干净（诊断包不入库）。

### 第 4 步 · `soak` / `teeth` 进检查单

验收：
1. `gate.py --lane soak --repeat 3 --seed 42` ⇒ 三次 `passed/failed/skipped` 与失败集合完全一致，
   `gate.json.lanes[]` 三条都记着同一个 seed。
2. `teeth`：把 `step_chart_daily` 的期望改坏（`selfcheck` 的同一处）⇒ `--lane teeth` 退出 1；
   恢复 ⇒ 退出 0。
3. 收工清单里写死：`gate.py --lane full` 与 `gate.py --lane teeth` 各一次（`AGENTS.md` 门表同步更新）。

## 5 取舍与备选（为什么不是"一个 session App"）

**选中的形状**（"规格键控池 + 每文件自报 spec + 复位 + isolate"）隐藏了：App 的生命周期、root/seed/lib 的
组合、复位的完整步骤、诊断包目录结构与滚动策略、重试策略 —— 调用方只看见 `app` fixture 和一行 `L3_SPEC`。
这就是接口深度：公开面 2 个名字，藏着 ~200 行时序与清理逻辑。

**备选 A（规格字面）**：一个 session App 跑完整条 `ui` 车道。**不可实现**，不是"难"：

- 15 个文件里 12 个 fixture 各带不同 `seed`（20260101/20260110/20260111/20260501）与 `resource_lib`
  （真库 vs `_fake_resource_lib` vs 空库），`App` 的 seed/lib/window_size 都是**构造期**参数；
- `test_uiapp_smoke.py` 5 处测的就是 App 的启停与清理，共享等于把被测对象禁掉；
- `test_settings_ui.py` 9 处里有 4 处是"改完重起内核还在"（`run` → `again`），共享一个内核就测不到；
- 跨文件共享 root 会串档：`test_change_setting_then_restart_kernel` 把 `initial_cash` 改成 5000，
  后面的文件断言默认 100000 就会毫无道理地红 —— 这正是规格 §5 自己担心的"状态泄漏"。
- 规格 §5 点名的"第一批 18/20"（settings 9 + smoke 5 + menu 4）恰好是**最不能共享**的三个文件。

**备选 C**：只做诊断包、不动共享。零风险，但 D2 的性能目标一分不交付。

**备选 D/E**：`pytest-xdist` / 把界面断言换成内部 setter —— 规格 §11 已明令不做（端口争用变 `env` 红；
真实输入是门的根）。

`l3` 池的代价：池化后 `instances` 会随文件的 spec 数量长；`reset_to_home` 多一层失败可能（最深 3 次 × 20 s）。
换来的是 `ui` 红的时候第一眼能看见现场，而不是"再跑一次看看"。

## 6 待裁决（按影响排序）

- **R1 `ui` ≤120 s 做不到，改判据还是加杠杆？** 实测 176 s；启停 71 s 是上限，池化后实测可省 25–45 s
  ⇒ 131–151 s。第二杠杆只有一条：`test_speeds_really_scale_the_number_of_bars_advanced` 的 28.13 s
  里有 `time.sleep(3.0)`（+ 若干实时等待）—— 改成轮询同一个终态不放松断言，能省约 15 s。
  建议：判据定 **≤150 s**（实测可验），`≤120 s` 作为加了第二杠杆后的 stretch。
- **R2 第 7 条判据扩到 `cdp.CDP`**（规格只写 `uiapp.App`）：不扩，`test_cdp_smoke.py` 的 7 个真起 Edge 用例
  永远留在快车道，`fast ≤50 s` 也就永远差 7 个 CDP 启动。
- **R3 `slow` 第 1 步只给 `test_accept_run.py`**：给 fast 用例挂 `slow` 就等于减少快车道用例数，
  与"用例数不减"直接冲突。接受"`slow` 只有一个占用者"这个状态吗？
- **R4 `--changed` 行 6（改 `gate/accept_v0/uiapp/cdp`）不含 `ui` 车道**：改 `uiapp.click` 的语义时
  `ui` 会静默不跑。建议 `notes` 里强制打一行提醒（不偷偷加跑 176 s）。
- **R5 `stale → exit 2`**：并行提交时的正常情况会变成红。接受还是保持 0 + 只在尾行喊一声？
- **R6 90 个文件的人工分类**：接受"一次机械分类 + 第 7 条与守卫双保险"，还是只标 `ui`/`gate` 两层的
  `slow`，其余默认落 `fast`（那份 spec 的 §4 "每文件一行" 就不照做）？

## 7 下一步

先写 `analysis/tests/test_gate_plan.py` 里的**选择器单测**（八条映射 + `verdict` 表 + `gate.json` 必填键），
再写 `gate.py` 的空壳让它们变绿 —— 顺序反过来会得到一份"能跑但判据说不清"的门。
