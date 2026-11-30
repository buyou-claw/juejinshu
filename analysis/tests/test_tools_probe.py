# -*- coding: utf-8 -*-
"""设备探针（`tools/probe_device.py`，票 07）的**纯逻辑**判据：不碰 adb、不起浏览器。

为什么要这一份：探针的四个入口是给**真平板**用的，判据必须能在这里（没有平板的机器上）证明
「命令行的语义、JS 真假的口径、失败怎么分类、收摊撤了什么」。票面那四条真机取证由集成方在
设备上跑一次（`--snapshot` / `--click nav.settings`），命令与读数进票的交付证据；这里守的是
那四条路上**不需要设备**的那一半：

* **顺序**：`--click a --js b` 与 `--js b --click a` 是两件事（argparse 会把顺序丢掉）；
* **JS 真假**：`[]` 与 `{}` 在 JS 里为真、在 Python 里为假 —— `--wait` 照 JS 判，否则一条本来
  成立的谓词永远等不到，看起来像「产品不动」；
* **读数的形状**：`--snapshot` 打的是 `docs/03` §7 契约里的路径，缺字段写 `null` 而不是编一个；
* **失败分类**：链路断掉是环境不合格（退 2），页面上没那个元素是这一次问答没成（退 1）——
  与 `accept_v0` / `tablet_lab` 的 0/1/2 口径同一套；
* **收摊**：拆 `adb forward`、删镜像；`--keep` 时两样都留着。

真机部分**未验证**（本机没有平板）：`--snapshot` / `--click` 在 M367FC 上的读数要由集成方
跑一次并把命令行写进票 07 的交付证据 —— 这一份**不冒充**那次取证。
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

from tools import probe_device as probe

pytestmark = pytest.mark.gate

ROOT = Path(__file__).resolve().parents[2]


# --------------------------------------------------------------------- 假宿主

class FakeHost(probe.Host):
    """按脚本吐读数的宿主：`eval_js` 依次弹 `values`，点击只记账。

    特意继承 `probe.Host`：那样 `screen()` / `click_report()` 走的是**真实现**（拼选择器那一段），
    不是测试自己另写一份 —— 否则这两段漂了也没人知道。
    """

    route = "假宿主"

    def __init__(self, values=None, snapshot=None) -> None:
        self.values = list(values or [])
        self.snapshot_value = dict(snapshot or {})
        self.clicks: list[str] = []
        self.closed = False

    def eval_js(self, expression: str):
        if "aria-selected" in expression:
            return {"screen": "settings", "element": True, "selected": "true", "hidden": False}
        if "dataset.screen" in expression:
            return "live"
        return self.values.pop(0) if self.values else None

    def click(self, data_id: str) -> None:
        self.clicks.append(data_id)

    def snapshot(self):
        return self.snapshot_value


class FakeAdb:
    """只记账的 adb：`run` / `shell` 把命令记下来，什么都不执行。"""

    def __init__(self, fail_on_run: bool = False) -> None:
        self.calls: list[tuple[str, ...]] = []
        self.fail_on_run = fail_on_run
        self.serial = "fake:5555"

    def run(self, *args, check=True, timeout=None):
        self.calls.append(tuple(args))
        if self.fail_on_run:
            raise probe.lab.EnvError("adb %s 卡住了（测试造的红）" % " ".join(args))
        return ""

    def shell(self, command, check=True, timeout=None):
        self.calls.append(("shell", command))
        return ""


class FakeApp:
    """`DeviceApp` 的最小替身：`Session.close` 只调它的 `close()`。"""

    def __init__(self) -> None:
        self.closed = False

    def close(self) -> None:
        self.closed = True


# --------------------------------------------------------------------- 1 命令行

def test_actions_keep_the_order_they_were_typed():
    """顺序就是语义：点完再读，和读完再点，是两次不同的问题。"""
    opts = probe.parse_args(["--click", "nav.settings", "--js", "1+1", "--snapshot",
                             "--wait", "true"])
    assert [(action.kind, action.value) for action in opts.actions] == [
        ("click", "nav.settings"), ("js", "1+1"), ("snapshot", None), ("wait", "true")]


def test_numbers_and_switches_are_parsed():
    opts = probe.parse_args(["--snapshot", "--timeout", "30", "--interval", "0.05",
                             "--keep", "--shot", "--edge", "--adb", "C:\\adb.exe",
                             "--serial", "192.168.31.244:5555", "--lib", "D:\\lib"])
    assert opts.timeout == 30.0 and opts.interval == 0.05
    assert opts.keep and opts.shot and opts.edge
    assert (opts.adb, opts.serial, opts.lib) == ("C:\\adb.exe", "192.168.31.244:5555", "D:\\lib")


@pytest.mark.parametrize("argv,fragment", [
    (["--js"], "--js"),
    (["--click"], "--click"),
    (["--wait"], "--wait"),
    (["--snapshot", "--timeout", "abc"], "--timeout"),
    (["--snapshot", "--timeout", "0"], "正数"),
    (["--nope"], "--nope"),
    ([], "至少给一个入口"),
])
def test_bad_command_lines_are_usage_errors(argv, fragment):
    with pytest.raises(probe.UsageError) as caught:
        probe.parse_args(argv)
    assert fragment in str(caught.value)


def test_main_reports_usage_against_exit_code_2(capsys):
    """用法错退 2，但前缀是 `[用法]` —— 与 `[环境]` 分开念（不然查错方向就反了）。"""
    assert probe.main([]) == probe.EXIT_ENV == 2
    printed = capsys.readouterr().out
    assert "[用法]" in printed and "至少给一个入口" in printed


def test_help_documents_the_four_entries_and_says_it_is_not_a_gate(capsys):
    assert probe.main(["--help"]) == 0
    printed = capsys.readouterr().out
    for needle in ("--js", "--snapshot", "--click", "--wait", "不是门", "--keep", "--edge"):
        assert needle in printed, needle


def test_keep_implies_a_screenshot():
    """票面那句是「保留镜像**与**截图」：`--keep` 单独给也得截一张，否则那句话不成立。"""
    assert probe.should_shoot(probe.parse_args(["--snapshot"])) is False
    assert probe.should_shoot(probe.parse_args(["--snapshot", "--shot"])) is True
    assert probe.should_shoot(probe.parse_args(["--snapshot", "--keep"])) is True


# --------------------------------------------------------------------- 2 JS 真假

@pytest.mark.parametrize("value,want", [
    (None, False), (False, False), (0, False), (0.0, False), ("", False),
    ([], True), ({}, True), ("0", True), (1, True), (True, True), ([0], True),
])
def test_js_truthiness_matches_javascript_not_python(value, want):
    """`--wait` 的谓词按 **JS** 判真假：`[]` / `{}` 是真（照 Python 判会永远等不到）。"""
    assert probe.js_truthy(value) is want


# --------------------------------------------------------------------- 3 读数的形状

FAKE_SNAPSHOT = {
    "phase": "training",
    "data": {"ready": True, "source": "pack", "symbols": 3808,
             "daily_start": "2005-01-04", "daily_end": "2026-11-20",
             "minute_pack": {"state": "full", "path": None, "years": 26}},
    "session": {"symbol": None, "symbol_label": "股票 A", "span_days": 313,
                "index": 3, "total": 313, "expired": False},
    "chart": {"period": "1d", "zoom": {"visible": 120, "total": 313},
              "bars": [{"t": "2026-11-20"}], "drawings": []},
    "account": {"cash": 100000.0, "equity": 100050.0},
    "trades": [],
    "home": {"stats": {"sessions": 0}, "archives": []},
    "settings": {"initial_cash": 100000.0, "span_days": 313},
}


def test_snapshot_readings_follow_the_contract_paths():
    """`--snapshot` 打的是 `docs/03` §7 的路径；`screen` 在前（它来自 DOM，不在快照里）。"""
    rows = probe.snapshot_readings(FAKE_SNAPSHOT, screen="live")
    table = dict(rows)
    assert rows[0] == ("screen（DOM）", "live")
    assert table["phase"] == "training"
    assert table["data.source"] == "pack"
    assert table["data.minute_pack.state"] == "full"
    assert table["session.index"] == 3
    assert table["chart.period"] == "1d"
    assert table["chart.drawings"] == []            # 空列表也是真读数，不是 None
    assert table["settings.initial_cash"] == 100000.0
    # 票面点名的四个例子都得在这张表里
    labels = [label for label, _ in rows]
    for need in ("data.source", "session.index", "chart.period", "screen（DOM）"):
        assert need in labels, need


def test_a_missing_path_reads_null_instead_of_a_guess():
    rows = dict(probe.snapshot_readings({"phase": "idle"}, screen=None))
    assert rows["phase"] == "idle"
    assert rows["data.source"] is None
    assert probe.format_value(rows["data.source"]) == "null"


def test_dig_stops_at_a_scalar_instead_of_exploding():
    assert probe.dig({"a": {"b": {"c": 1}}}, "a.b.c") == 1
    assert probe.dig({"a": 1}, "a.b.c") is None
    assert probe.dig({}, "") is None


@pytest.mark.parametrize("value,want", [
    (None, "null"), (True, "true"), (False, "false"), (0, "0"), (3.0, "3.0"),
    ("pack", "pack"), ("", '""'), ([1, 2, 3], "[3 条]"),
])
def test_format_value_shapes(value, want):
    assert probe.format_value(value) == want


def test_format_value_keeps_a_dict_on_one_line_and_truncates_a_long_string():
    assert probe.format_value({"state": "full", "years": 26}) == '{"state": "full", "years": 26}'
    long_text = "字" * (probe.MAX_TEXT + 5)
    rendered = probe.format_value(long_text)
    assert rendered.startswith("字" * 10) and "共 %d 字" % len(long_text) in rendered


def test_pad_counts_full_width_characters():
    assert probe.pad("屏幕", 6) == "屏幕  "
    assert probe.pad("ab", 4) == "ab  "


# --------------------------------------------------------------------- 4 --wait 的轮询

def test_poll_js_stops_at_the_first_truthy_value():
    host = FakeHost([0, "", "yes"])
    got = probe.poll_js(host, "() => JJS.state.snap.phase", timeout=2.0, interval=0.0)
    assert (got.ok, got.value, got.polls) == (True, "yes", 3)
    assert got.ms >= 0.0


def test_poll_js_times_out_and_reports_the_last_value_it_saw():
    host = FakeHost([False] * 100)
    got = probe.poll_js(host, "false", timeout=0.05, interval=0.001)
    assert got.ok is False
    assert got.value is False and got.polls >= 1


def test_poll_js_lets_a_broken_predicate_fail_fast():
    """谓词自己抛错（JS 抛错 / 链路断）要立刻说出来，不能吞成「还没到」。"""

    class Broken(probe.Host):
        route = "坏谓词"

        def eval_js(self, expression: str):
            raise probe.cdp_mod.CDPError("JS 抛错：ReferenceError: nope is not defined")

    with pytest.raises(probe.cdp_mod.CDPError):
        probe.poll_js(Broken(), "nope()", timeout=1.0, interval=0.0)


# --------------------------------------------------------------------- 5 动作执行

def test_run_actions_prints_each_entry_in_order_and_keeps_the_worst_code():
    host = FakeHost(values=["live"], snapshot=FAKE_SNAPSHOT)
    lines: list[str] = []
    actions = [probe.Action("js", "window.JJS.state.snap.phase"),
               probe.Action("click", "nav.settings"),
               probe.Action("snapshot"),
               probe.Action("wait", "1 === 2")]
    code = probe.run_actions(host, actions, timeout=0.05, interval=0.001, out=lines.append)
    assert code == probe.EXIT_RED == 1              # `--wait` 没等到 → 1，但后面的动作照跑完
    text = "\n".join(lines)
    assert "→ js  window.JJS.state.snap.phase" in text
    assert "=  live" in text
    assert host.clicks == ["nav.settings"]
    assert "→ click  nav.settings  ⇒  screen=settings  aria-selected=true  hidden=false" in text
    assert "data.source" in text and "pack" in text
    assert "超时" in text and "最后读到 null" in text
    # 顺序照命令行：js → click → snapshot → wait
    assert [line.split()[1] for line in lines if line.startswith("→")] == \
        ["js", "click", "snapshot", "wait"]


def test_run_actions_wait_that_arrives_stays_green():
    host = FakeHost(values=[False, "training"])
    lines: list[str] = []
    code = probe.run_actions(host, [probe.Action("wait", "1")], timeout=2.0, interval=0.0,
                             out=lines.append)
    assert code == probe.EXIT_OK == 0
    assert "⇒ 真" in "\n".join(lines) and "training" in "\n".join(lines)


# --------------------------------------------------------------------- 6 失败分类

@pytest.mark.parametrize("text,want", [
    ("浏览器连接断了（timed out in 30.0s）", True),
    ("找不到可见元素：[data-id=\"nav.settings\"]（读到 None）", False),
    ("点在别的东西上：[data-id=\"nav.settings\"]（上是 order.dialog）", False),
    ("JS 抛错：TypeError: undefined is not an object", False),
    ("WebSocket 已关闭", True),
])
def test_only_transport_problems_count_as_environment(text, want):
    assert probe.is_transport_error(text) is want


def test_classify_sends_environment_and_product_red_to_different_codes():
    assert probe.classify(probe.lab.EnvError("没有已授权的 adb 设备"))[0] == 2
    assert probe.classify(probe.EnvProblem("--edge 缺资源库"))[0] == 2
    assert probe.classify(probe.UsageError("参数错"))[0] == 2
    red, prefix = probe.classify(probe.uiapp.AppError("click(nav.settings)：元素不在页面上"))
    assert (red, prefix) == (1, "[没答上]")
    env, prefix = probe.classify(probe.cdp_mod.CDPError("浏览器连接断了（timed out in 30.0s）"))
    assert (env, prefix) == (2, "[环境]")


def test_edge_route_refuses_a_library_without_coverage_db(tmp_path):
    """`--edge` 的内核在 PC 上 —— 库缺了就是环境不合格（退 2），说清缺哪个标记文件。"""
    with pytest.raises(probe.EnvProblem) as caught:
        probe.resolve_lib(str(tmp_path))
    assert "coverage.db" in str(caught.value)
    (tmp_path / "coverage.db").write_bytes(b"")
    assert probe.resolve_lib(str(tmp_path)) == tmp_path


# --------------------------------------------------------------------- 7 收摊

def test_close_removes_forwards_and_deletes_the_mirror(tmp_path):
    mirror = tmp_path / "mirror"
    mirror.mkdir()
    adb = FakeAdb()
    host = FakeHost()
    host.app = FakeApp()                                  # type: ignore[attr-defined]
    session = probe.Session(host=host, adb=adb, mirror=mirror, keep=False, kind="device",
                            forward_port=41000)
    session.close()
    assert ("forward", "--remove", "tcp:41000") in adb.calls
    assert host.app.closed and not mirror.exists()        # 关了壳、删了镜像


def test_close_with_keep_leaves_the_shell_and_the_mirror(tmp_path):
    mirror = tmp_path / "mirror"
    mirror.mkdir()
    adb = FakeAdb()
    host = FakeHost()
    host.app = FakeApp()                                  # type: ignore[attr-defined]
    session = probe.Session(host=host, adb=adb, mirror=mirror, keep=True, kind="device",
                            forward_port=41001)
    session.close()
    assert ("forward", "--remove", "tcp:41001") in adb.calls
    assert mirror.is_dir()                                # `--keep`：镜像与截图留着


def test_close_also_takes_the_edge_forward_and_reverse_down(tmp_path):
    mirror = tmp_path / "mirror"
    mirror.mkdir()
    adb = FakeAdb()
    session = probe.Session(host=FakeHost(), adb=adb, mirror=mirror, keep=False, kind="edge",
                            forward_port=41002, reverse_port=41003, page=None, kernel=None)
    session.close()
    assert ("forward", "--remove", "tcp:41002") in adb.calls
    assert ("reverse", "--remove", "tcp:41003") in adb.calls
    assert ("shell", "am force-stop %s" % probe.EDGE_PKG) in adb.calls


def test_close_records_but_does_not_raise_when_adb_is_stuck(tmp_path):
    """收拾得慢不是判据：`forward --remove` 超时只记一笔（T11 那台机器的常态）。"""
    mirror = tmp_path / "mirror"
    mirror.mkdir()
    adb = FakeAdb(fail_on_run=True)
    host = FakeHost()
    host.app = FakeApp()                                  # type: ignore[attr-defined]
    session = probe.Session(host=host, adb=adb, mirror=mirror, keep=False, kind="device",
                            forward_port=41004)
    session.close()
    assert session.notes and "41004" in session.notes[0]


def test_probe_does_not_inherit_the_clean_round(monkeypatch, tmp_path):
    """票 06 的「干净一跑」在 `DeviceApp.start()` 里会删设备根；探针**必须**要「不清」那一档。

    判据是构造参数：`keep=True`（= `DeviceApp` 的「不清」档，报告里记 `clean=skipped(keep)`）。
    这条用例守的是**合并之后**的语义 —— 06 改了 `device_app.py`，探针不能跟着变成「问一句先清一次」。
    """
    captured: dict[str, object] = {}

    class FakeDeviceApp:
        def __init__(self, adb, mirror, **kwargs):
            captured.update(kwargs)
            captured["mirror"] = mirror
            self.boot = {"port": 34347, "url": "http://127.0.0.1:34347/",
                         "pack": "files/pack/device.jjspack", "boot_ms": 69, "python": "3.12"}
            self.port = 0
            self.forward_port = 0
            self.device_root = "/data/user/0/com.juejinshu.shell/files/jjs-root"

        def start(self):
            captured["started"] = True

        def close(self):
            captured["closed"] = True

    monkeypatch.setattr(probe.device_mod, "DeviceApp", FakeDeviceApp)
    adb = FakeAdb()
    session = probe.open_device_session(probe.parse_args(["--snapshot"]), adb, tmp_path)
    assert captured["started"] is True
    assert captured["keep"] is True, "探针不许继承「干净一跑」：构造时恒 keep=True"
    assert session.kind == "device" and session.keep is False   # 但收摊仍按命令行来
    session.close()
    assert captured["closed"] is True
    assert ("shell", "am force-stop %s" % probe.lab.APK_PKG) in adb.calls


# --------------------------------------------------------------------- 8 镜像落点

def test_default_mirror_lives_under_the_tmp_prefix():
    path = probe.default_mirror("20260101-000000")
    assert path == ROOT / ".tmp_probe" / "20260101-000000"
    assert ".tmp" in str(path)                  # `.gitignore` 的 `.tmp*` 覆盖，不入库
    assert probe.MIRROR_PREFIX == ".tmp_probe"


def test_relative_mirror_is_resolved_against_the_repo(monkeypatch):
    seen: dict[str, object] = {}

    def fake_open(opts, adb, mirror):
        seen["mirror"] = mirror
        raise probe.EnvProblem("到此为止（这一条只验路径解析）")

    monkeypatch.setattr(probe, "open_adb", lambda opts: FakeAdb())
    monkeypatch.setattr(probe, "open_device_session", fake_open)
    assert probe.main(["--snapshot", "--mirror", ".tmp_x\\probe"]) == probe.EXIT_ENV == 2
    assert Path(seen["mirror"]).is_absolute()
    assert str(seen["mirror"]).endswith(str(Path(".tmp_x") / "probe"))
    # 只断言**这一条**镜像没留下：`.tmp_x\` 本身是给补丁用的目录（票 10），它存不存在不归这条用例管
    assert not (ROOT / ".tmp_x" / "probe").exists(), "起会话失败不该在工作树里留镜像"


if __name__ == "__main__":  # pragma: no cover
    sys.stdout.reconfigure(encoding="utf-8")
    raise SystemExit(pytest.main([__file__, "-q", "-s"]))
