# -*- coding: utf-8 -*-
"""首页那 9 张审核图：真界面拍一遍，只拍「首页」这一组。

为什么要单独一个脚本：`docs/02` §3 的首页从「5 个 chip + 高级设置」改成了**一张参数卡
11 项平铺**（`adr/0010` 取代 `adr/0002` 的 chip 方案），旧的 9 张图全部过期。
这个脚本只负责首页：

1. 起真内核 + headless Edge（`analysis/uiapp.py`，判据与门同一套 `data-id`）；
2. 摆好参数卡（点/填真控件，不直接改快照）→ 拍 9 张 → `shots/raw/<slug>.png`；
3. 把 `manifest.json` 与 `index.html` 里**首页那一组**的标题 / 张数改掉，
   同时把 `<no>-<slug>.png` 落到 `shots/`（编号 1–9 不变，后面各组不受影响）。

```powershell
python design\\ui-audit\\shoot_home.py                    # 跑场默认 <仓库>\\.tmp\\ui-audit-home
python design\\ui-audit\\shoot_home.py --root D:\\tmp\\uia  # 换一个跑场（临时根，不进库）
python design\\ui-audit\\shoot_home.py --keep             # 拍完保留跑场（默认也不删，方便复查）
```

`shots/*.png` 与 `shots/raw/*.png` 都是 gitignore 的：**图不进库**，只有脚本 / manifest /
index.html / README 进库。
"""
from __future__ import annotations

import argparse
import json
import shutil
import sys
import time
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
if str(Path(__file__).resolve().parent) not in sys.path:
    sys.path.insert(0, str(Path(__file__).resolve().parent))

import gallery_docs                                    # noqa: E402 — 同目录：派生物的唯一出口
from analysis.accept_v0 import resolve_resource_lib      # noqa: E402 — 四跳探测只留一份
from analysis.uiapp import App                          # noqa: E402

AUDIT = ROOT / "design" / "ui-audit"
RAW = AUDIT / "shots" / "raw"
SHOTS = AUDIT / "shots"
MANIFEST = AUDIT / "manifest.json"
INDEX = AUDIT / "index.html"

#: 首页这一组：顺序即 `index.html` 里第 1–9 张的编号。
#: `home-field-*` 对应参数卡的 11 项（`train.field.<Settings 字段名>`）。
SHOTS_SPEC: tuple[tuple[str, str, str], ...] = (
    ("home-day", "首页·日间（无存档，参数卡 11 项平铺）",
     "品牌 + 统计条（四等分）+ 一张参数卡（常用 6 / 规则 5）+ 最近存档空态；没有 chip、没有高级设置"),
    ("home-night", "首页·夜间",
     "同一份界面只换 token（`adr/0003`）；红涨绿跌与均线色不在可调范围"),
    ("home-with-archive", "首页·有存档（整行进复盘 / 行尾「详情」）",
     "最近存档：时间·跨度 / 收益 / 胜率；整行点 = 复盘（`review.open`），行尾详情开 11 列抽屉"),
    ("home-field-cash", "首页·初始资金（三档快捷键 + 数字框）",
     "点这一格就改：5 万 / 10 万 / 50 万，或直接在数字框里输入；只影响收益率算法，不影响行情"),
    ("home-field-span", "首页·跨度（313 / 自定义 300–500 / 不限）",
     "点「自定义」出现输入框；这一局走多少交易日，走完就到期、只能平仓"),
    ("home-field-short", "首页·允许做空（默认关）",
     "开了才有「开空 / 平空」；A 股普通账户不能做空，所以默认关"),
    ("home-field-hide", "首页·隐藏日期 / 隐藏名称（默认都开）",
     "横轴只显示 T-N，标题只显示 GP 假名；双盲靠这两项，不是靠遮罩"),
    ("home-field-random", "首页·随机选股（默认开）",
     "从资源库随机抽一只；关掉就用上次那只（选股池「个股 / 全部」在规则段）"),
    ("home-field-rules", "首页·规则 5 项（费率 / T+0 / 涨跌停 / 选股池 / 买入设止损）",
     "改哪项都只点一次，改完立刻写 `cache/config.json`；设置页读同一份"),
)

#: 删续训（票 05、`adr/0010`）之后**变了样**的两帧抽屉图：编号取自 `index.html` 的 `DATA`
#: （`archive-detail` = 87、`archive-detail-from-home` = 88），只换图与说明 ——
#: 抽屉里现在只有 复盘 / 删除 / 导出 / 导入，留着旧图会与说明对不上。
EXTRA_SPEC: tuple[tuple[str, int, str, str], ...] = (
    ("archive-detail", 87, "存档详情（11 列 + 复盘 / 删除 / 导出 / 导入）",
     "抽屉只剩复盘 / 删除 / 导出 / 导入；「复盘」= 读档回看（`review.open`），续训已删（`adr/0010`）"),
    ("archive-detail-from-home", 88, "首页点行尾「详情」→ 抽屉（11 列 + 四个动作）",
     "整行点进复盘、行尾「详情」开抽屉，两件事互不抢；抽屉里没有「继续训练」"),
    ("settings-training", 81, "设置·训练（8 项，与首页参数卡同一份数据）",
     "初始资金 / 跨度 / 费率 / 做空 / T+0 / 涨跌停 / 选股池 / 买入设止损；"
     "`keep_lines`（保留画线）已从设置里删掉（`adr/0010`）"),
)


# ---------------------------------------------------------------- 小工具

def wait(app: App, pred, what: str, timeout: float = 60.0) -> None:
    if not app.wait_until(pred, timeout=timeout):
        raise SystemExit("等不到：%s（phase=%r）" % (what, app.snapshot().get("phase")))


def to_idle(app: App) -> None:
    """回首页 idle（截图起点统一）。由命令收摊，不靠界面屏栈。"""
    if app.snapshot().get("phase") != "idle":
        app.command("train.finish", {"choice": "abandon"})
        wait(app, lambda: app.snapshot().get("phase") == "idle", "回 idle")
    app.eval_js("JJS.state.pinned = null")


def set_theme(app: App, theme: str) -> None:
    if (app.snapshot().get("theme") or {}).get("theme") != theme:
        app.command("theme.set", {"theme": theme})
        wait(app, lambda: (app.snapshot().get("theme") or {}).get("theme") == theme,
             "换到 %s 主题" % theme)
    time.sleep(0.3)


def scroll(app: App, selector: str | None) -> None:
    """把要拍的那块挪进视口（拍的是窗口，不滚动会拍到半张卡）。"""
    if selector is None:
        app.eval_js("window.scrollTo(0, 0)")
    else:
        app.eval_js(
            "(() => { const el = document.querySelector(%s);"
            " if (!el) return false; el.scrollIntoView({block: 'center'}); return true; })()"
            % json.dumps(selector))
    time.sleep(0.35)


def shot(app: App, slug: str) -> Path:
    RAW.mkdir(parents=True, exist_ok=True)
    path = RAW / ("%s.png" % slug)
    app.cdp.screenshot(path)
    print("  [shot] %-20s %s" % (slug, path.name))
    return path


def make_archive(app: App) -> None:
    """造一条真存档（首页「有存档」那张要有真行）：开局 → 走几根 → Ctrl+S → 放弃。"""
    to_idle(app)
    app.command("train.start", {"cash": 100000, "span_days": 313, "allow_short": True,
                                "hide_date": True, "hide_name": True, "random_pick": True})
    wait(app, lambda: app.snapshot().get("phase") == "training", "开局")
    for _ in range(6):
        app.command("replay.next", {})
    app.command("archive.save", {})
    app.command("train.finish", {"choice": "abandon"})
    wait(app, lambda: app.snapshot().get("phase") == "idle", "收摊回 idle")
    wait(app, lambda: len(app.snapshot()["home"]["archives"]) >= 1, "首页出现存档行")


def click(app: App, data_id: str) -> None:
    app.click(data_id)
    time.sleep(0.45)


def fill(app: App, data_id: str, value: str) -> None:
    app.fill(data_id, value)
    app.press("Tab")
    time.sleep(0.45)


#: 参数卡 11 项的默认值（`docs/02` §3）。每次拍照前先回到这一组：
#: 拍图脚本必须**幂等** —— 参数是持久化的，第二次跑时「点一下就翻面」的写法会拍到反面
#: （实测：上一轮留下 `allow_short=True`，这一轮点一下变 False，等 True 等到超时）。
DEFAULTS: dict[str, Any] = {
    "initial_cash": 100000, "span_days": 313, "allow_short": False,
    "hide_date": True, "hide_name": True, "random_stock": True,
    "fee_rate": 0.003, "allow_t0": False, "price_limit": True,
    "pool_filter": "stock", "set_stop_on_buy": False,
}

#: `start` 分区里的同义键（先读它，读不到再读 `settings`）
START_KEY = {"random_stock": "random_pick"}


def read_field(app: App, name: str) -> Any:
    snap = app.snapshot()
    key = START_KEY.get(name, name)
    start = snap.get("start") or {}
    if key in start:
        return start[key]
    return (snap.get("settings") or {}).get(key)


def set_bool(app: App, name: str, want: bool) -> None:
    """把开关摆成 `want`：已经对就一次都不点（幂等），不对才点一次。"""
    if bool(read_field(app, name)) != want:
        click(app, "train.field." + name)
    wait(app, lambda: bool(read_field(app, name)) is want, "%s = %r" % (name, want))


def set_pool(app: App, want: str) -> None:
    if str(app.attr("train.field.pool_filter", "data-value") or "stock") != want:
        click(app, "train.field.pool_filter")
    wait(app, lambda: str(app.attr("train.field.pool_filter", "data-value")) == want,
         "选股池 = %s" % want)


def reset_params(app: App) -> None:
    """回到参数卡默认值（只动这个跑场里的 `cache/config.json`，不碰仓库）。"""
    to_idle(app)
    for name, value in DEFAULTS.items():
        if read_field(app, name) != value:
            app.command("settings.update", {"section": "training", "values": {name: value}})
    for name, value in DEFAULTS.items():
        wait(app, lambda: read_field(app, name) == value, "回到默认 %s=%r" % (name, value))
    time.sleep(0.3)


# ---------------------------------------------------------------- 九张

def stage(app: App, slug: str) -> None:
    """每个 slug 一个「摆场」，拍完不动数据（下一次自己会再摆）。"""
    if slug == "home-day":
        to_idle(app)
        set_theme(app, "day")
        scroll(app, None)
        return
    if slug == "home-night":
        to_idle(app)
        set_theme(app, "night")
        scroll(app, None)
        return
    if slug == "home-with-archive":
        to_idle(app)
        set_theme(app, "day")
        make_archive(app)
        scroll(app, None)
        return
    if slug == "home-field-cash":
        reset_params(app)
        set_theme(app, "day")
        click(app, "train.cash.500000")
        wait(app, lambda: app.snapshot()["start"]["cash"] == 500000.0, "初始资金 50 万")
        scroll(app, '[data-id="train.field.initial_cash"]')
        return
    if slug == "home-field-span":
        reset_params(app)
        set_theme(app, "day")
        click(app, "train.span.custom")
        fill(app, "train.span.input", "360")
        wait(app, lambda: app.snapshot()["start"]["span_days"] == 360, "跨度 360")
        scroll(app, '[data-id="train.field.span_days"]')
        return
    if slug == "home-field-short":
        reset_params(app)
        set_theme(app, "day")
        set_bool(app, "allow_short", True)
        scroll(app, '[data-id="train.field.allow_short"]')
        return
    if slug == "home-field-hide":
        reset_params(app)
        set_theme(app, "day")
        set_bool(app, "hide_date", False)
        set_bool(app, "hide_name", False)
        scroll(app, '[data-id="train.field.hide_date"]')
        return
    if slug == "home-field-random":
        reset_params(app)
        set_theme(app, "day")
        set_bool(app, "random_stock", False)
        scroll(app, '[data-id="train.field.random_stock"]')
        return
    if slug == "home-field-rules":
        reset_params(app)
        set_theme(app, "day")
        fill(app, "train.field.fee_rate", "0.0045")
        set_bool(app, "allow_t0", True)
        set_pool(app, "all")
        set_bool(app, "set_stop_on_buy", True)
        wait(app, lambda: abs(app.snapshot()["settings"]["fee_rate"] - 0.0045) < 1e-9,
             "费率 0.0045")
        scroll(app, '[data-id="train.field.fee_rate"]')
        return
    raise SystemExit("没登记这一张：%s" % slug)


def stage_drawer(app: App, slug: str) -> None:
    """抽屉那两帧：首页有真存档 → 点行尾「详情」→ 抽屉打开。

    拍之前把参数卡摆回默认值：抽屉后面那张首页不该带着上一轮留下的非默认参数。
    """
    reset_params(app)
    set_theme(app, "day")
    if len(app.snapshot()["home"]["archives"]) < 1:
        make_archive(app)
    scroll(app, '[data-id="home.archive.row"]')
    click(app, "home.archive.detail")
    wait(app, lambda: app.eval_js(
        "document.getElementById('archive-drawer').hidden === false"), "抽屉打开")
    scroll(app, '[data-id="home.archive.row"]')
    time.sleep(0.35)


def stage_settings(app: App, slug: str) -> None:
    """设置·训练那一帧：`keep_lines` 删掉之后，旧图还画着「保留画线」开关。"""
    reset_params(app)
    set_theme(app, "day")
    click(app, "nav.settings")
    click(app, "settings.tab.training")
    scroll(app, '[data-id="settings.field.initial_cash"]')
    time.sleep(0.35)


def leave_settings(app: App) -> None:
    """从设置屏回首页（`nav.home` 只换屏，不动内核状态）。"""
    click(app, "nav.home")
    wait(app, lambda: app.visible("train.start"), "回到首页")


def close_drawer(app: App) -> None:
    if app.eval_js("document.getElementById('archive-drawer').hidden === false"):
        click(app, "archive.close")
        wait(app, lambda: app.eval_js(
            "document.getElementById('archive-drawer').hidden === true"), "抽屉关掉")


def copy_extras() -> None:
    """按 `manifest.json` 里的**老编号**落盘（不重排后面的组，编号一乱全库都对不上）。"""
    SHOTS.mkdir(parents=True, exist_ok=True)
    for slug, number, _title, _note in EXTRA_SPEC:
        source = RAW / ("%s.png" % slug)
        if not source.is_file():
            print("  [WARN] 缺图：%s" % source.name)
            continue
        name = "%02d-%s.png" % (number, slug)
        shutil.copyfile(source, SHOTS / name)
        print("  [shot] %-28s %s" % (slug, name))


# ---------------------------------------------------------------- 索引

def home_pages() -> list[dict]:
    return [
        {"no": number, "file": "shots/%02d-%s.png" % (number, slug),
         "slug": slug, "group": "首页", "title": title, "note": note}
        for number, (slug, title, note) in enumerate(SHOTS_SPEC, start=1)
    ]


def patch_manifest() -> None:
    """删掉：`manifest.json` 与 `LIST.md` 现在由 `gallery_docs.py` 从 `DATA` 派生。

    两份拷贝各写一遍就是分叉的来源（2026-11-22 踩过：抽屉两帧按 manifest 的下标落盘，
    落到了 85/91，真正该覆盖的是 87/88）。保留这个函数名只为提醒后来人别再补回来。
    """
    raise AssertionError("manifest 由 gallery_docs.py 从 DATA 派生，别在这里手写")


def patch_index() -> None:
    html = INDEX.read_text(encoding="utf-8")
    head = "const DATA = "
    start = html.index(head) + len(head)
    end = html.index(";\nconst pages = DATA.pages;", start)
    data = json.loads(html[start:end])
    others = [page for page in data["pages"] if page.get("group") != "首页"]
    data["pages"] = home_pages() + others
    groups = [group for group in data["groups"] if group.get("name") != "首页"]
    data["groups"] = [{"name": "首页", "count": len(SHOTS_SPEC),
                       "from": 1, "to": len(SHOTS_SPEC)}] + groups
    # 抽屉那两帧：只改说明，编号与文件名都不动
    extra = {slug: (title, note) for slug, _number, title, note in EXTRA_SPEC}
    for page in data["pages"]:
        hit = extra.get(page.get("slug"))
        if hit is not None:
            page["title"], page["note"] = hit
    INDEX.write_text(html[:start] + json.dumps(data, ensure_ascii=False, indent=1)
                     + html[end:], encoding="utf-8")
    print("  [index] 首页 %d 张已刷新（共 %d 张 · %d 组）"
          % (len(SHOTS_SPEC), len(data["pages"]), len(data["groups"])))


def copy_shots() -> None:
    SHOTS.mkdir(parents=True, exist_ok=True)
    stale = {path.name for path in SHOTS.glob("*.png") if path.name[:2] in {
        "%02d" % number for number in range(1, len(SHOTS_SPEC) + 1)}}
    for number, (slug, _title, _note) in enumerate(SHOTS_SPEC, start=1):
        name = "%02d-%s.png" % (number, slug)
        source = RAW / ("%s.png" % slug)
        if not source.is_file():
            print("  [WARN] 缺图：%s" % source.name)
            continue
        shutil.copyfile(source, SHOTS / name)
        stale.discard(name)
    for name in sorted(stale):
        (SHOTS / name).unlink()
        print("  [clean] 删掉过期首页图 %s" % name)
    for slug in ("home-chip-cash", "home-chip-span", "home-chip-short", "home-chip-hide",
                 "home-chip-random", "home-advanced"):
        old = RAW / ("%s.png" % slug)
        if old.is_file():
            old.unlink()


# ---------------------------------------------------------------- 主流程

def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")
        except Exception:                                    # noqa: BLE001
            pass
    parser = argparse.ArgumentParser(prog="shoot_home", description="重拍首页那 9 张审核图")
    parser.add_argument("--root", default=str(ROOT / ".tmp" / "ui-audit-home"),
                        help="跑场（内核的 JJS_ROOT；临时件，不进库）")
    parser.add_argument("--lib", default=None, help="行情资源库（默认四跳探测）")
    parser.add_argument("--seed", type=int, default=20260101, help="固定种子（图可复现）")
    parser.add_argument("--keep", action="store_true", help="保留跑场（默认也不删）")
    args = parser.parse_args(argv)

    lib = resolve_resource_lib(args.lib)
    root = Path(args.root)
    print("[shoot_home] 跑场=%s 资源库=%s" % (root, lib))
    with App(root=root, resource_lib=lib, seed=args.seed,
             window_size=(1440, 900), timeout=90.0, keep=True) as app:
        app.wait_for("train.start", timeout=60)
        for slug, title, _note in SHOTS_SPEC:
            print("== %s（%s）" % (title, slug))
            stage(app, slug)
            shot(app, slug)
        for slug, _number, title, _note in EXTRA_SPEC:
            print("== %s（%s）" % (title, slug))
            if slug == "settings-training":
                stage_settings(app, slug)
            else:
                stage_drawer(app, slug)
            shot(app, slug)
            if slug == "settings-training":
                leave_settings(app)
            else:
                close_drawer(app)

    copy_shots()
    copy_extras()
    patch_index()                     # 写 `DATA`（图库页的渲染源）
    left = gallery_docs.sync_all()    # 从 `DATA` 派生 `manifest.json` + `LIST.md` 并自检
    if left:
        raise SystemExit("派生物没对齐：%r" % (left,))
    print("[shoot_home] 完成：首页 %d 张 + 抽屉 %d 张（%s）"
          % (len(SHOTS_SPEC), len(EXTRA_SPEC), SHOTS))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
