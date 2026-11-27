"""运行期路径解析（`docs/03` §3）。

| 变量 | 作用 | 默认 |
|---|---|---|
| `JJS_ROOT` | 运行期数据根（config/theme/records/logs） | `<仓库>\\cache` |
| `JJS_DATA_ROOT` | 数据根（数据包/资源库所在的根） | 同 `JJS_ROOT` |
| `JJS_RESOURCE_LIB` | 行情资源库目录 | `<data_root>\\resource_lib` |

所有函数**每次调用时读环境**：门用环境变量隔离，同一个进程里测试也能改。
"""
from __future__ import annotations

import os
from pathlib import Path

ENV_ROOT = "JJS_ROOT"
ENV_DATA_ROOT = "JJS_DATA_ROOT"
ENV_RESOURCE_LIB = "JJS_RESOURCE_LIB"
ENV_V1_RESOURCE_LIB = "YF_RESOURCE_LIB"  # v1 的旧名字，兼容存量环境
ENV_SEED = "JJS_SEED"
ENV_PORT = "JJS_PORT"
ENV_READY_FILE = "JJS_READY_FILE"
ENV_CAPABILITIES = "JJS_CAPABILITIES"


def _env(name: str) -> str:
    return os.environ.get(name, "").strip()


def repo_root() -> Path:
    """本仓库根目录（`juejinshu/core/paths.py` 往上三层）。"""
    return Path(__file__).resolve().parents[2]


def jjs_root() -> Path:
    """`JJS_ROOT` → `<仓库>\\cache`。"""
    raw = _env(ENV_ROOT)
    return Path(raw).expanduser() if raw else repo_root() / "cache"


def data_root() -> Path:
    """`JJS_DATA_ROOT` → `JJS_ROOT`。"""
    raw = _env(ENV_DATA_ROOT)
    return Path(raw).expanduser() if raw else jjs_root()


def resource_lib_candidates() -> tuple[Path, ...]:
    """资源库探测顺序：v1 变量 → 本产品变量 → 数据根旁 → 仓库旁。"""
    out: list[Path] = []
    for raw in (_env(ENV_V1_RESOURCE_LIB), _env(ENV_RESOURCE_LIB)):
        if raw:
            out.append(Path(raw).expanduser())
    out.append(data_root() / "resource_lib")
    out.append(repo_root() / "resource_lib")
    return tuple(out)


def config_path() -> Path:
    return data_root() / "config.json"


def theme_path() -> Path:
    return data_root() / "theme.json"


def migrations_path() -> Path:
    return data_root() / "migrations.json"


def records_dir() -> Path:
    return data_root() / "records"


def pool_path() -> Path:
    """训练池档案 `pool.json`（`tools/pool_build.py` 生成；`docs/04` §1）。

    放在运行期数据根、**不**放进资源库：资源库是只读数据集（`docs/04` §10），
    池子是它的派生物 —— 重建资源库后重跑生成脚本覆盖这一个文件就够。
    """
    return data_root() / "pool.json"


def smoke_path() -> Path:
    """小规模池档案 `smoke.json`（`tools/smoke_build.py` 生成；`docs/04` §1.1）。

    与 `pool.json` 同源：它从池子里按固定 seed 抽 10 只，池子重建后跟着重跑。
    同样**不**放进资源库（资源库只读）。
    """
    return data_root() / "smoke.json"


def logs_dir() -> Path:
    return data_root() / "logs"


def log_path() -> Path:
    return logs_dir() / "app.log"


def cron_dir() -> Path:
    """导出/预计算任务队列（票 09/11 用）。"""
    return data_root() / "tasks"
