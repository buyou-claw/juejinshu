"""资源库探测：`ResourceLibrary`（票 03 填证券清单与取数）。

探测顺序（`docs/03` §3 + 票面）：`YF_RESOURCE_LIB` → `JJS_RESOURCE_LIB` →
`<data_root>\\resource_lib` → `<repo>\\resource_lib`。
判据只有一条：目录里**有 `coverage.db`**。找不到返回 `None`，不抛异常。
"""
from __future__ import annotations

from pathlib import Path
from typing import Sequence

from ..core import paths

COVERAGE_DB = "coverage.db"
STOCKS_JSON = "stocks.json"
CALENDAR_JSON = "calendar.json"
DAILY_DB = "daily.db"


class ResourceLibrary:
    """一个资源库目录。只回答「在哪、全不全」，不解析行情（票 03 接）。"""

    def __init__(self, path: Path | str) -> None:
        self.path = Path(path)

    def __repr__(self) -> str:
        return f"ResourceLibrary({str(self.path)!r})"

    def __eq__(self, other: object) -> bool:
        return isinstance(other, ResourceLibrary) and other.path == self.path

    @property
    def ready(self) -> bool:
        """资源库可用的唯一判据。"""
        return (self.path / COVERAGE_DB).is_file()

    @property
    def coverage_db(self) -> Path:
        return self.path / COVERAGE_DB

    @property
    def stocks_json(self) -> Path:
        return self.path / STOCKS_JSON

    @property
    def calendar_json(self) -> Path:
        return self.path / CALENDAR_JSON

    @classmethod
    def find(cls, candidates: Sequence[Path] | None = None) -> "ResourceLibrary | None":
        for candidate in candidates if candidates is not None else paths.resource_lib_candidates():
            lib = cls(candidate)
            if lib.ready:
                return lib
        return None


def find_resource_lib(candidates: Sequence[Path] | None = None) -> ResourceLibrary | None:
    """探测资源库；失败返回 None（界面据此显示「找不到行情资源库」）。"""
    return ResourceLibrary.find(candidates)


class DirDataPack:
    """PC 版 `DataPack`：把资源库目录当数据源（票 03 实现 `bars()`）。"""

    def __init__(self, lib: ResourceLibrary) -> None:
        self.lib = lib

    def __repr__(self) -> str:
        return f"DirDataPack({str(self.lib.path)!r})"
