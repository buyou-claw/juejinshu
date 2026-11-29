# -*- coding: utf-8 -*-
"""容器复核那四条判据**自己能不能红**（不需要平板，快车道）。

为什么要有这一份：`analysis/tablet_lab.py --apk --container` 的四条只有真平板才跑得起来，
而「判据自己会不会红」不该等一台平板（评审清单第 1 条的机械版；先例
`test_tablet_lab_window.py` / `test_tablet_contract_logic.py`）。

做法同先例：纯的那一半抽成函数（菜单真值解析、软键盘读数解析、布局→可视视口换算、
四条判决），这里逐项破坏一处、断言破坏点被点名。不碰 adb、不碰浏览器、不碰内核，毫秒级。
"""
from __future__ import annotations

import pytest

from analysis import tablet_lab as lab

#: 层声明（`docs/05` §4）：不碰内核、不碰浏览器 → 门自己的轻用例，跟 `--lane fast` 一起跑。
pytestmark = pytest.mark.gate


# --------------------------------------------------------------------------- 菜单真值

def test_menu_truth_comes_from_index_html_and_is_19():
    """票面钉的是「19 项菜单」。真值在 `index.html`，这里直接从它读，不抄一份常量。"""
    ids = lab.parse_menu_ids(lab.INDEX_HTML.read_text(encoding="utf-8"))
    assert len(ids) == 19 == lab.MENU_COUNT
    assert len(set(ids)) == 19, "菜单项不许重名"
    assert all(i.startswith("menu.") for i in ids)


def test_menu_is_eight_plus_eleven_not_eighteen():
    """19 = 第一列 8 项 + 画线那列 11 项。

    这条挡的是**选择器写窄**：`[data-id^="menu.draw."]` 只数得到 11，照着它把票面的 19 改成 11
    就等于把「菜单少了 8 项」判成绿。`index.html` 里那句「18 项」的老注释也是同一个坑。
    """
    ids = lab.parse_menu_ids(lab.INDEX_HTML.read_text(encoding="utf-8"))
    draw = [i for i in ids if i.startswith("menu.draw.")]
    plain = [i for i in ids if not i.startswith("menu.draw.")]
    assert len(draw) == 11 == lab.MENU_DRAW_COUNT
    assert len(plain) == 8
    assert lab.MENU_ITEM in ids
    assert ids[:8] == plain and ids[8:] == draw, "保序：第一列 8 项在前、画线那列在后"


def test_parse_menu_ids_ignores_the_container_and_other_ids():
    """`chart.menu` 是那个容器，不是菜单项；别的 `data-id` 一个都不许算进来。"""
    html = ('<div class="ctx-menu" data-id="chart.menu">'
            '<button data-id="menu.draw.horizontal">水平线</button>'
            '<button data-id="menu.csv">导出 CSV</button>'
            '<button data-id="order.buy">买</button>'
            '<button data-id="menu.draw.horizontal">水平线</button>'
            '</div>')
    assert lab.parse_menu_ids(html) == ["menu.draw.horizontal", "menu.csv"]
    assert lab.parse_menu_ids("") == []


# --------------------------------------------------------------------------- 长按菜单判决

def test_long_press_menu_is_green_when_19_items_are_there_and_the_item_arms():
    assert lab.menu_failures(in_page=19, expected=19, draw_items=11,
                             pressed="menu.draw.horizontal",
                             armed_tool="horizontal", menu_hidden=True) == []


def test_long_press_names_a_wrong_item_count():
    """把 19 写成 18（或把选择器写窄成 11）必须点名；报错里要带上两个选择器各自的读数。"""
    bad = lab.menu_failures(in_page=18, expected=19, draw_items=11,
                            pressed="menu.draw.horizontal",
                            armed_tool="horizontal", menu_hidden=True)
    assert len(bad) == 1 and "18" in bad[0] and "19" in bad[0] and "11" in bad[0]
    narrow = lab.menu_failures(in_page=11, expected=19, draw_items=11,
                               pressed="menu.draw.horizontal",
                               armed_tool="horizontal", menu_hidden=True)
    assert len(narrow) == 1 and "11 个" in narrow[0]


def test_long_press_names_an_unarmed_tool():
    """系统长按把我们的菜单顶掉时，这一项点不中 → `armedTool` 读不到。"""
    bad = lab.menu_failures(in_page=19, expected=19, draw_items=11,
                            pressed="menu.draw.horizontal",
                            armed_tool=None, menu_hidden=False)
    assert len(bad) == 2
    assert any("armedTool" in line for line in bad)
    assert any("菜单还开着" in line for line in bad)


def test_long_press_names_a_menu_that_stayed_open():
    bad = lab.menu_failures(in_page=19, expected=19, draw_items=11,
                            pressed="menu.draw.rect", armed_tool="rect", menu_hidden=False)
    assert len(bad) == 1 and "还开着" in bad[0]


# --------------------------------------------------------------------------- 双击 / 捏合

def test_double_tap_is_green_when_scale_and_doc_are_untouched():
    doc = {"sw": 1363, "sh": 909}
    assert lab.zoom_failures(scale_before=1.0, scale_after=1.0,
                             doc_before=doc, doc_after=dict(doc)) == []


def test_double_tap_names_the_zoom():
    """双击真放大了（scale 1 → 1.8）：必须点名，并写出前后读数。"""
    doc = {"sw": 1363, "sh": 909}
    bad = lab.zoom_failures(scale_before=1.0, scale_after=1.8,
                            doc_before=doc, doc_after=dict(doc))
    assert len(bad) == 1 and "1.8" in bad[0] and "scale" in bad[0]


def test_double_tap_names_a_grown_document():
    bad = lab.zoom_failures(scale_before=1.0, scale_after=1.0,
                            doc_before={"sw": 1363, "sh": 909},
                            doc_after={"sw": 1363, "sh": 1100})
    assert len(bad) == 1 and "909" in bad[0] and "1100" in bad[0]


def test_double_tap_names_an_unreadable_scale():
    bad = lab.zoom_failures(scale_before=1.0, scale_after=None,
                            doc_before={"sw": 1, "sh": 1}, doc_after={"sw": 1, "sh": 1})
    assert len(bad) == 1 and "读不到" in bad[0]


def test_pinch_must_actually_zoom_and_come_back():
    """捏合是「唯一那条缩放的路」：它得真放大（scale ≠ 1），收回来还得是 1。"""
    assert lab.pinch_failures(scale_after_pinch=2.0, scale_restored=1.0) == []
    stuck = lab.pinch_failures(scale_after_pinch=2.0, scale_restored=1.8)
    assert len(stuck) == 1 and "放大态" in stuck[0]
    dead = lab.pinch_failures(scale_after_pinch=1.0, scale_restored=1.0)
    assert len(dead) == 1 and "捏合" in dead[0]


def test_pinch_failure_says_where_the_pinch_was():
    """读数里要写清捏在哪儿：图表区 `touch-action:none` 捏不动是设计，断言在图表区之外。"""
    bad = lab.pinch_failures(scale_after_pinch=1.0, scale_restored=1.0, where="顶栏")
    assert "顶栏" in bad[0]


# --------------------------------------------------------------------------- 软键盘

IME_SHOWN = ("  mInputShown=true\n  mCurMethodId=com.sohu.inputmethod.sogou/.SogouIME\n")
IME_HIDDEN = ("  mInputShown=false\n  mCurMethodId=com.sohu.inputmethod.sogou/.SogouIME\n")


def test_parse_ime_shown_reads_both_states():
    assert lab.parse_ime_shown(IME_SHOWN) is True
    assert lab.parse_ime_shown(IME_HIDDEN) is False


def test_parse_ime_shown_does_not_guess():
    """读不出来是 `None`，不许当成「键盘没弹」—— 那会把「没验过」判成「验过了」。"""
    assert lab.parse_ime_shown("") is None
    assert lab.parse_ime_shown("mInputShown=\n") is None
    assert lab.parse_ime_shown("Service: InputMethodManagerService") is None


def test_parse_ime_shown_accepts_the_old_spelling():
    assert lab.parse_ime_shown("InputShown=true") is True


def test_parse_ime_shown_does_not_invent_fields():
    """`dumpsys` 里没有 `isInputShown` 这个字段名：撞上它要当「读不到」，不许猜成 false。"""
    assert lab.parse_ime_shown("  isInputShown=false") is None


def test_keyboard_is_green_when_the_order_fills_with_the_ime_up():
    box = {"x": 700.0, "y": 500.0, "width": 200.0, "height": 68.0}
    assert lab.keyboard_failures(ime_shown=True, submit_before=box, submit_after=dict(box),
                                qty_before=0, qty_after=100, dialog_open=False) == []


def test_keyboard_names_an_ime_that_never_showed():
    """键盘没弹出来 = 这一条根本没考到，必须红（红在「没验过」，不是红在「成交了」）。"""
    box = {"x": 700.0, "y": 500.0, "width": 200.0, "height": 68.0}
    bad = lab.keyboard_failures(ime_shown=False, submit_before=box, submit_after=dict(box),
                                qty_before=0, qty_after=100, dialog_open=False)
    assert len(bad) == 1 and "没弹出来" in bad[0]


def test_keyboard_names_a_submit_that_landed_on_nothing():
    """坐标被键盘顶跑：框还开着（那一下落到背景上，界面送 order.cancel）。"""
    box = {"x": 700.0, "y": 500.0, "width": 200.0, "height": 68.0}
    bad = lab.keyboard_failures(ime_shown=True, submit_before=box, submit_after=dict(box),
                                qty_before=0, qty_after=0, dialog_open=True)
    assert len(bad) == 1 and "下单框还开着" in bad[0]


def test_keyboard_names_a_qty_that_did_not_move():
    box = {"x": 700.0, "y": 500.0, "width": 200.0, "height": 68.0}
    bad = lab.keyboard_failures(ime_shown=True, submit_before=box, submit_after=dict(box),
                                qty_before=0, qty_after=0, dialog_open=False)
    assert len(bad) == 1 and "没变" in bad[0]


def test_keyboard_names_a_submit_box_that_moved_while_the_ime_was_up():
    before = {"x": 700.0, "y": 500.0, "width": 200.0, "height": 68.0}
    after = dict(before, y=560.0)
    bad = lab.keyboard_failures(ime_shown=True, submit_before=before, submit_after=after,
                                qty_before=0, qty_after=100, dialog_open=False)
    assert len(bad) == 1 and "挪了" in bad[0] and "60.0" in bad[0]


def test_keyboard_names_a_missing_rect_and_unreadable_state():
    """没有 rect / 读不到键盘状态：两条都要说，且不能说成「成交了」。"""
    bad = lab.keyboard_failures(ime_shown=None, submit_before=None, submit_after=None,
                               qty_before=0, qty_after=100, dialog_open=False)
    assert len(bad) == 2
    assert any("读不到软键盘状态" in line for line in bad)
    assert any("order.submit" in line for line in bad)


# --------------------------------------------------------------------------- 布局 → 可视视口

def test_dispatch_point_is_the_box_centre_when_nothing_moved():
    box = {"x": 100.0, "y": 200.0, "width": 40.0, "height": 20.0}
    assert lab.dispatch_point(box, {"scale": 1.0, "offX": 0.0, "offY": 0.0}) == (120.0, 210.0)


def test_dispatch_point_follows_the_soft_keyboard_pan():
    """键盘把可视视口往下顶了 54 px：同一个盒子，派发点要跟着抬 54 px（`docs/05` §13.3）。"""
    box = {"x": 100.0, "y": 200.0, "width": 40.0, "height": 20.0}
    got = lab.dispatch_point(box, {"scale": 1.0, "offX": 0.0, "offY": 54.0})
    assert got == (120.0, 156.0)


def test_dispatch_point_follows_the_zoom():
    """scale=2 时布局坐标要折半（可视视口里 1 CSS px 覆盖 2 个布局像素）。"""
    box = {"x": 100.0, "y": 200.0, "width": 40.0, "height": 20.0}
    assert lab.dispatch_point(box, {"scale": 2.0, "offX": 0.0, "offY": 0.0}) == (60.0, 105.0)


def test_dispatch_point_survives_a_probe_without_a_visual_viewport():
    """探针读不到 `visualViewport`（老 WebView）：按 1 倍、不位移算，不许炸。"""
    box = {"x": 10.0, "y": 10.0, "width": 10.0, "height": 10.0}
    assert lab.dispatch_point(box, {}) == (15.0, 15.0)


# --------------------------------------------------------------------------- overscroll

DOC_STILL = {"seTop": 0.0, "seSH": 909, "sw": 1363, "sh": 909}


def test_overscroll_is_green_when_nothing_moved():
    assert lab.overscroll_failures(
        doc=dict(DOC_STILL), vp={"w": 1363, "h": 909},
        url_before="http://127.0.0.1:7777/", url_after="http://127.0.0.1:7777/",
        screen_before="live", screen_after="live", index_before=3, index_after=3,
        on_home={"before": False, "after": False}) == []


def test_overscroll_names_a_scrolled_document():
    bad = lab.overscroll_failures(
        doc={"seTop": 42.0, "seSH": 951, "sw": 1363, "sh": 951}, vp={"w": 1363, "h": 909},
        url_before="u", url_after="u", screen_before="live", screen_after="live",
        index_before=3, index_after=3, on_home={"before": False, "after": False})
    assert any("scrollTop" in line for line in bad)
    assert any("长高了" in line for line in bad)


def test_overscroll_names_a_pull_to_refresh():
    """下拉刷新 = 页面重载：`train.start` 回来了、游标归零、屏换了。三样都要点名。"""
    bad = lab.overscroll_failures(
        doc=dict(DOC_STILL), vp={"w": 1363, "h": 909},
        url_before="u", url_after="u", screen_before="live", screen_after="home",
        index_before=3, index_after=0, on_home={"before": False, "after": True})
    assert len(bad) == 3
    assert any("当前屏" in line for line in bad)
    assert any("交易游标" in line for line in bad)
    assert any("train.start" in line for line in bad)


def test_overscroll_names_a_changed_url_and_unreadable_doc():
    bad = lab.overscroll_failures(
        doc={}, vp={"w": 1363, "h": 909},
        url_before="http://a/", url_after="http://b/",
        screen_before="live", screen_after="live", index_before=3, index_after=3,
        on_home={"before": False, "after": False})
    assert any("地址" in line for line in bad)
    # seTop / seSH 两条读不到（`innerH` 有值，和 seSH 同一句里说）→ 两句「读不到」
    assert sum(1 for line in bad if "读不到" in line) == 2


# --------------------------------------------------------------------------- 环境前提

def test_keyguard_locked_reads_the_field():
    """壳被锁屏盖住时 renderer 不 ack 触摸：这是环境不合格（退出 2），要能提前认出来。"""
    assert lab.keyguard_locked("  mShowingDream=false mDreamingLockscreen=true") is True
    assert lab.keyguard_locked("  mShowingDream=false mDreamingLockscreen=false") is False
    assert lab.keyguard_locked("  mShowingLockscreen=true") is True


def test_keyguard_locked_does_not_guess():
    """读不到 `mDreamingLockscreen` 就当没锁（让触摸超时那条自己说话，别误判成环境红）。"""
    assert lab.keyguard_locked("") is False
    assert lab.keyguard_locked("mCurrentFocus=Window{1 u0 com.juejinshu.shell/.MainActivity}") is False


# --------------------------------------------------------------------------- 开关本身

def test_container_without_apk_exits_2_before_touching_adb(monkeypatch, capsys):
    """`--container` 不带 `--apk`：退出 2 + 一句话，而且**一次 adb 都不许调**。"""
    def boom(*_args, **_kwargs):
        raise AssertionError("--container 不带 --apk 时不该去碰 adb")

    monkeypatch.setattr(lab, "find_adb", boom)
    code = lab.main(["--container"])
    out = capsys.readouterr().out
    assert code == 2
    assert "容器复核只在壳里成立" in out


def test_container_report_is_a_separate_file_from_the_geometry_ring():
    """证据落独立文件：不许盖几何环的 `tablet-device.json`（那张是票 04 的 Edge 780 现场）。"""
    assert lab.CONTAINER_REPORT.name == "tablet-device-container.json"
    assert lab.CONTAINER_REPORT != lab.DEVICE_REPORT
    assert lab.CONTAINER_REPORT != lab.WINDOW_REPORT
    assert lab.CONTAINER_REPORT.parent == lab.DEVICE_REPORT.parent


def test_ring_runs_do_not_land_in_the_geometry_report():
    """没显式给 `--json` 时按本环落点取名；显式给了就听给的（票 01 的证据命令就是这么用的）。"""
    default = str(lab.DEVICE_REPORT)
    assert lab.ring_report_path(default, window=False, container=True) == str(lab.CONTAINER_REPORT)
    assert lab.ring_report_path(default, window=True, container=False) == str(lab.WINDOW_REPORT)
    explicit = ".tmp_x/report.json"
    assert lab.ring_report_path(explicit, window=False, container=True) == explicit
    # 两个都不开（默认 Edge 几何环）：一个字节都不动
    assert lab.ring_report_path(default, window=False, container=False) == default


def test_env_readings_do_not_block_the_four_criteria():
    """`run()` 开头那四样只是读数：adb 卡死时记进 `env.read_error`，四条判据照跑。

    这条用桩把 `ContainerRing.run` 之外的设备动作全换掉，只验「env 读数炸了不往外抛」。
    """
    class FakeAdb:
        def shell(self, *_args, **_kwargs):
            raise lab.EnvError("adb shell dumpsys window 超过 30 s 没回：adbd 卡住了")

    ring = lab.ContainerRing.__new__(lab.ContainerRing)
    ring.adb = FakeAdb()
    ring.report = {"steps": []}
    ring.reattaches = 0
    ring.menu_ids = []
    ring.menu_error = ""
    ring.out = {"kind": "tablet-device-container", "steps": [], "failures": [],
                "env": {}, "menu": {}}
    ring.page = None
    ring.port = 0
    ring.kernel_url = "http://127.0.0.1:1/"
    for name in ("long_press_menu", "double_tap", "soft_keyboard", "overscroll"):
        setattr(ring, name, lambda: None)      # 四步不碰设备
    ring.run()                                  # 不许抛出去
    assert "adbd 卡住了" in ring.out["env"]["read_error"]
    assert ring.out["verdict"] == "pass"        # 四步都空过：读数炸了本身不判红
    assert ring.report["container"]["env"]["read_error"]
    """四条跑完汇进主报告的 `container` 块（与 `WindowRing` 的 `window` 块同一形状）。"""
    ring = lab.ContainerRing.__new__(lab.ContainerRing)
    ring.reattaches = 0
    ring.report = {"steps": []}
    ring.out = {"steps": [
        {"at": "container.long-press-menu", "ok": True, "failures": []},
        {"at": "container.overscroll", "ok": False, "failures": ["页面文档滚了 42 px"]}],
        "failures": [], "env": {}, "menu": {}}
    block = ring.finalize()
    assert block["ok"] is False
    assert block["steps"] == ["container.long-press-menu", "container.overscroll"]
    assert block["failures"] == ["页面文档滚了 42 px"]
    assert ring.report["container"] is block
    assert block["expect_viewport"] == list(lab.CONTAINER_VIEWPORT)


def test_container_ring_carries_the_menu_truth_into_the_report():
    """报告里留一份「菜单真值是多少项」：改天有人动菜单，翻证据就对得上。"""
    ids = lab.parse_menu_ids(lab.INDEX_HTML.read_text(encoding="utf-8"))
    ring = lab.ContainerRing.__new__(lab.ContainerRing)
    ring.reattaches = 0
    ring.report = {"steps": []}
    ring.out = {"steps": [], "failures": [], "env": {},
                "menu": {"items": ids, "items_count": len(ids),
                         "draw_count": sum(1 for i in ids if i.startswith("menu.draw."))}}
    block = ring.finalize()
    assert block["menu"]["items_count"] == 19
    assert block["menu"]["draw_count"] == 11
