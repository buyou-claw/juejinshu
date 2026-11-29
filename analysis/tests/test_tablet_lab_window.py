# -*- coding: utf-8 -*-
"""窗口语义那几条判据**自己能不能红**（不需要平板，快车道）。

为什么要有这一份：`analysis/tablet_lab.py --apk --window` 的六条判据只有真平板才跑得起来，
而「判据自己会不会红」不该等一台平板 —— 评审清单第 1 条的机械版（先例：
`test_tablet_contract_logic.py` 对 sim/device 两环的判据做的是同一件事）。

做法：纯的那一半抽成函数（`uiautomator dump` 解析、`dumpsys window` 解析、旋转与错误页的
判决），这里逐项破坏一处、断言破坏点被点名。不碰 adb、不碰浏览器、不碰内核，毫秒级。
"""
from __future__ import annotations

import pytest

from analysis import tablet_lab as lab

#: 层声明（`docs/05` §4）：不碰内核、不碰浏览器 → 门自己的轻用例，跟 `--lane fast` 一起跑。
pytestmark = pytest.mark.gate

#: 一份真机形状的 `uiautomator dump`（系统 AlertDialog：标题 + 正文 + 两个按钮）。
#: 正文里**故意**同时写着两个按钮的名字 —— 这就是 `find_text` 必须先认完全相等的原因。
DIALOG_DUMP = """<?xml version='1.0' encoding='UTF-8' standalone='yes' ?>
<hierarchy rotation="1">
  <node index="0" text="" resource-id="" class="android.widget.FrameLayout" bounds="[0,0][3408,2272]">
    <node index="0" text="这一局还在进行" resource-id="android:id/alertTitle" class="android.widget.TextView" bounds="[120,900][1200,980]" />
    <node index="1" text="按「结束并结算」会把这一局存档；按「继续训练」接着这一局。" resource-id="android:id/message" class="android.widget.TextView" bounds="[120,1000][2000,1060]" />
    <node index="2" text="结束并结算" resource-id="android:id/button1" class="android.widget.Button" bounds="[2400,1100][3000,1180]" />
    <node index="3" text="继续训练" resource-id="android:id/button2" class="android.widget.Button" bounds="[1800,1100][2400,1180]" />
  </node>
</hierarchy>
"""


# --------------------------------------------------------------------------- dump 解析

def test_find_text_prefers_the_button_over_the_message_body():
    """正文里也写着按钮名：先认完全相等，否则「点结束并结算」会点到正文上（什么都不会发生）。"""
    nodes = lab.parse_ui_nodes(DIALOG_DUMP)
    finish = lab.find_text(nodes, lab.BACK_FINISH)
    assert finish is not None and finish["text"] == lab.BACK_FINISH
    assert finish["center"] == [(2400 + 3000) // 2, (1100 + 1180) // 2]
    keep = lab.find_text(nodes, lab.BACK_KEEP)
    assert keep is not None and keep["text"] == lab.BACK_KEEP
    assert keep["center"] == [(1800 + 2400) // 2, (1100 + 1180) // 2]


def test_parse_ui_nodes_skips_empty_text_and_unescapes():
    """空文本的容器节点不占读数；`&amp;` / `&quot;` / `&#10;` 要还原成人读到的那一句。"""
    nodes = lab.parse_ui_nodes(
        '<hierarchy><node text="" bounds="[0,0][10,10]" />'
        '<node text="PC 上起内核：python tools\\exp.py &amp; adb reverse &quot;tcp:1&quot;'
        '&#10;第二行" bounds="[5,6][7,8]" /></hierarchy>')
    assert len(nodes) == 1
    assert nodes[0]["text"] == 'PC 上起内核：python tools\\exp.py & adb reverse "tcp:1"\n第二行'
    assert nodes[0]["bounds"] == (5, 6, 7, 8)


def test_parse_ui_nodes_survives_a_broken_dump():
    """dump 半截（没有 bounds / 不是合法 XML）时只丢那一条，不整棵树报废。"""
    nodes = lab.parse_ui_nodes('<hierarchy><node text="重试" /><node text="" />')
    assert [n["text"] for n in nodes] == ["重试"]
    assert nodes[0]["bounds"] is None and nodes[0]["center"] is None
    assert lab.parse_ui_nodes("") == []


# --------------------------------------------------------------------------- dumpsys 解析

def test_parse_status_bars_shows_and_hides():
    """下滑那一刻 `visible=true`，2.5 s 后 `visible=false`：两条读数都要能判。"""
    shown = lab.parse_status_bars(
        "  InsetsSource: {type=statusBars, frame=[0,0][3408,126], visible=true}",
    )
    assert shown["found"] and shown["shown"] and not shown["hidden"]
    hidden = lab.parse_status_bars(
        "  InsetsSource: {type=statusBars, frame=[0,0][3408,126], visible=false}",
    )
    assert hidden["found"] and hidden["hidden"] and not hidden["shown"]


def test_parse_status_bars_ignores_other_windows_and_falls_back_to_view_visibility():
    """提到 statusbar 之外的行不算数；没有 `visible=` 时退一步看 `mViewVisibility`（0 = 可见）。"""
    noise = lab.parse_status_bars("  Window{1 u0 NavigationBar}: isVisible=false")
    assert not noise["found"] and not noise["shown"] and not noise["hidden"]
    fallback = lab.parse_status_bars(
        "  Window{2 u0 StatusBar}: mViewVisibility=0x0 mHasSurface=true")
    assert fallback["found"] and fallback["shown"]


def test_parse_status_bars_counts_the_differential():
    """窗口语义用**差分**：沉浸基线 1 行 true、摸出来 2 行、缩回又是 1 行。"""
    base = lab.parse_status_bars(
        "  InsetsSource id=1 type=statusBars frame=[0,0][3408,82] visible=false\n"
        "  mSource=InsetsSource id=1 type=statusBars frame=[0,0][3408,82] visible=true")
    shown = lab.parse_status_bars(
        "  InsetsSource id=1 type=statusBars frame=[0,0][3408,82] visible=true\n"
        "  mSource=InsetsSource id=1 type=statusBars frame=[0,0][3408,82] visible=true")
    assert base["count"] == 1 and shown["count"] == 2
    assert shown["count"] > base["count"]


def test_systemui_count_sees_the_bar_window_only_when_it_is_in_the_tree():
    """沉浸时 dump 里没有 systemui；摸出来的那一下才进树。"""
    immersed = ('<hierarchy><node text="训练" package="com.juejinshu.shell" '
                'bounds="[0,0][10,10]" /></hierarchy>')
    shown = ('<hierarchy><node text="" package="com.android.systemui" bounds="[0,0][3408,82]" />'
             '<node text="12:30" package="com.android.systemui" bounds="[40,20][120,60]" />'
             '<node text="训练" package="com.juejinshu.shell" bounds="[0,0][10,10]" /></hierarchy>')
    assert lab.systemui_count(immersed) == 0
    assert lab.systemui_count(shown) == 2
    assert lab.systemui_count("") == 0


def test_parse_status_bars_accepts_isvisible_spelling():
    """老一点的分支打的是 `isVisible=true`：大小写不敏感也要认。"""
    got = lab.parse_status_bars("  StatusBar: isVisible=true")
    assert got["shown"]


# --------------------------------------------------------------------------- 屏幕与局数

def test_logical_size_follows_rotation_and_ignores_override():
    size = "Physical size: 2272x3408\nOverride size: 1080x2400"
    assert lab.logical_size(size, 1) == (3408, 2272)
    assert lab.logical_size(size, 3) == (3408, 2272)
    assert lab.logical_size(size, 0) == (2272, 3408)
    assert lab.logical_size(size, 2) == (2272, 3408)
    assert lab.logical_size("", 1) is None


def test_sessions_count_reads_the_home_stat():
    assert lab.sessions_count("3 局") == 3
    assert lab.sessions_count("0 局") == 0
    assert lab.sessions_count("—") is None
    assert lab.sessions_count(None) is None


# --------------------------------------------------------------------------- 旋转判据

def test_rotation_is_green_on_a_real_rotation():
    assert lab.rotation_failures({"w": 909, "h": 1363}, {"w": 1363, "h": 909},
                                 "live", "live", 3, 3) == []


def test_rotation_flags_a_viewport_that_did_not_come_back():
    """把期望视口写成 1363×780 之外的东西（真机复跑时用的就是这一条）必须点名。"""
    bad = lab.rotation_failures({"w": 909, "h": 1363}, {"w": 1363, "h": 780},
                                "live", "live", 3, 3)
    assert len(bad) == 1 and "1363x780" in bad[0] and "1363x909" in bad[0]


def test_rotation_flags_a_page_reload_and_a_screen_switch():
    reloaded = lab.rotation_failures({"w": 909, "h": 1363}, {"w": 1363, "h": 909},
                                     "live", "live", 3, 0)
    assert len(reloaded) == 1 and "游标" in reloaded[0]
    switched = lab.rotation_failures({"w": 909, "h": 1363}, {"w": 1363, "h": 909},
                                     "live", "home", 3, 3)
    assert len(switched) == 1 and "当前屏" in switched[0]
    stuck = lab.rotation_failures({"w": 1363, "h": 909}, {"w": 1363, "h": 909},
                                  "live", "live", 3, 3)
    assert len(stuck) == 1 and "竖屏" in stuck[0]


# --------------------------------------------------------------------------- 错误页判据

GOOD_ERROR_PAGE = (
    "内核没连上\n"
    "http://127.0.0.1:9871/\n"
    "net::ERR_CONNECTION_REFUSED\n"
    "PC 上起内核：python tools\\exp.py；再确认 adb reverse tcp:PORT tcp:PORT 没掉。\n"
    "重试\n"
)


def test_error_page_is_green_when_all_three_pieces_are_there():
    assert lab.error_page_failures(GOOD_ERROR_PAGE, 9871) == []


def test_error_page_flags_each_missing_piece():
    assert len(lab.error_page_failures("内核没连上\nhttp://127.0.0.1:9871/", 9871)) == 1
    missing_url = lab.error_page_failures("内核没连上\nadb reverse tcp:PORT tcp:PORT", 9871)
    assert len(missing_url) == 1 and "地址" in missing_url[0]
    assert len(lab.error_page_failures("白屏", 9871)) == 3


# --------------------------------------------------------------------------- 开关本身

def test_window_without_apk_exits_2_before_touching_adb(monkeypatch, capsys):
    """`--window` 不带 `--apk`：退出 2 + 一句话，而且**一次 adb 都不许调**。"""
    def boom(*_args, **_kwargs):
        raise AssertionError("--window 不带 --apk 时不该去碰 adb")

    monkeypatch.setattr(lab, "find_adb", boom)
    code = lab.main(["--window"])
    out = capsys.readouterr().out
    assert code == 2
    assert "窗口语义只属于调试壳" in out


# --------------------------------------------------------------------------- 评审：「别处退出」的焦点判据

class _FocusAdb:
    """只答三种读数：焦点 / pid / 进程缓存行数（其余命令一律空串）。"""

    def __init__(self, focus: str, pid: str = "25180", cached: str = "22") -> None:
        self.focus, self.pid, self.cached = focus, pid, cached

    def shell(self, command: str, check: bool = False, timeout=None) -> str:
        if "mCurrentFocus" in command:
            return self.focus
        if command.startswith("pidof"):
            return self.pid
        if "grep -c juejinshu" in command:
            return self.cached
        return ""


def _ring_with_focus(focus: str, **kwargs) -> lab.WindowRing:
    ring = lab.WindowRing.__new__(lab.WindowRing)
    ring.adb = _FocusAdb(focus, **kwargs)
    return ring


def test_exited_requires_a_focus_read_that_left_the_shell():
    """焦点**读空** = 没验到，不许判成「退出了」（旧版 `APK_PKG not in ""` 恒真）。"""
    got = _ring_with_focus("")._exited(timeout=0.05)
    assert got["exited"] is False and got["focus_read"] is False and got["focus"] is None
    assert "读不到" in lab._exit_note(got)


def test_exited_judges_the_focus_not_the_cached_process():
    """进程留在缓存态不算没退：`pid` / `cached_process` 只进读数，判红只看焦点。"""
    away = _ring_with_focus("mCurrentFocus=Window{1 u0 com.miui.home/.Launcher}")._exited(
        timeout=0.05)
    assert away["exited"] is True and away["focus_read"] is True
    assert away["pid"] == "25180" and away["cached_process"] == 22
    assert "task_lines" not in away, "字段名要读出「进程缓存不判红」这个口径"
    stuck = _ring_with_focus(
        "mCurrentFocus=Window{2 u0 com.juejinshu.shell/.MainActivity}")._exited(timeout=0.05)
    assert stuck["exited"] is False and "焦点还在壳里" in lab._exit_note(stuck)
