# -*- coding: utf-8 -*-
"""票 10 真数据实测（不入库）：真资源库开一局 → 买一笔 → 写理由 → 导出 CSV → 结算解禁 → 删成交。"""
from __future__ import annotations

import csv
import io
import os
import sys
import tempfile
import time
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")
sys.path.insert(0, r"E:\ai_project\juejinshu-worktrees\t10")

from juejinshu.core import config                      # noqa: E402
from juejinshu.kernel import api, bridge               # noqa: E402

LIB = Path(r"E:\ai_project\trader-pratice\resource_lib")
os.environ["YF_RESOURCE_LIB"] = str(LIB)
root = Path(tempfile.mkdtemp(prefix="jjs-t10-real-"))
ctx = api.KernelContext(root=root, seed=20261121)
assert ctx.resource is not None and ctx.resource.ready, "资源库没就绪"
ctx.settings = config.Settings(initial_cash=100000.0, span_days=313,
                               hide_date=True, hide_name=True, allow_short=True)

bridge.dispatch(ctx, "train.start", {"cash": 100000.0, "span_days": 313,
                                     "allow_short": True, "hide_date": True,
                                     "hide_name": True})
snap = api.snapshot(ctx)
print("开局：phase=%s label=%s 已揭示=%d 根" %
      (snap["phase"], snap["session"]["symbol_label"], len(snap["chart"]["bars"])))
for _ in range(3):
    bridge.dispatch(ctx, "replay.next", {})
price = api.snapshot(ctx)["session"]["bar"]["close"]
bridge.dispatch(ctx, "order.submit", {"side": "buy", "qty": 1000, "price": price})
bridge.dispatch(ctx, "note.save", {"seq": 1, "text": "回踩 20 日线且量能萎缩"})
bridge.dispatch(ctx, "replay.next", {})
price2 = api.snapshot(ctx)["session"]["bar"]["close"]
bridge.dispatch(ctx, "order.submit", {"side": "sell", "qty": 1000, "price": price2})
bridge.dispatch(ctx, "note.save", {"seq": 2, "text": "跌破 5 日线，先出来"})
print("成交：", [(t["seq"], t["action"], round(t["price"], 2), t["reason"])
                 for t in api.snapshot(ctx)["trades"]])

# --- 训练中（双盲）导出
bridge.dispatch(ctx, "csv.export", {})
snap = api.snapshot(ctx)
toast = (snap.get("ui") or {}).get("toast") or {}
blind_path = Path(str(toast["text"]).split("已导出：")[-1])
raw = blind_path.read_bytes()
print("\n=== 训练中导出（双盲）: %s ===" % blind_path)
print("raw head:", raw[:60])
text = raw.decode("utf-8-sig")
lines = text.split("\r\n")
for line in lines[:4]:
    print(line)
print("CRLF 数 = %d, LF 数 = %d, BOM = %s" %
      (raw.count(b"\r\n"), raw.count(b"\n"), raw.startswith(b"\xef\xbb\xbf")))

# --- 结算 → 解禁
bridge.dispatch(ctx, "train.finish", {"choice": "settle"})
snap = api.snapshot(ctx)
marker = snap["chart"]["markers"][0]
trade = snap["trades"][0]
print("\n=== 四处同源（同一句理由） ===")
print("trades[0].reason        =", repr(trade["reason"]))
print("chart.markers[0].reason =", repr(marker["reason"]),
      "| index=%s chart_index=%s" % (marker["index"], marker["chart_index"]))
print("settlement.markers[0]   =", repr(snap["settlement"]["markers"][0]["reason"]))
print("tools.journal[0]        =", repr(snap["tools"]["journal"][0]["reason"]))

time.sleep(1.05)
bridge.dispatch(ctx, "csv.export", {})
snap = api.snapshot(ctx)
settled_path = Path(snap["settlement"]["csv_path"])
print("\n=== 结算后导出（解禁）: %s ===" % settled_path)
print("settlement.csv_path 与提示条一致：", str(settled_path) in
      str((snap.get("ui") or {}).get("toast", {}).get("text")))
rows = list(csv.reader(io.StringIO(settled_path.read_text(encoding="utf-8-sig"),
                                  newline="")))
for row in rows[:4]:
    print(row)
print("两条导出字节相同：", blind_path.read_bytes() == settled_path.read_bytes(),
      "（训练中打码 vs 结算后真值，本来就该不同：%s vs %s）"
      % (blind_path.name, settled_path.name))

# --- 同一状态（结算后）连导两次：这才是「结算页按钮 vs 右键菜单」那两条路
time.sleep(1.05)
bridge.dispatch(ctx, "csv.export", {})
second_path = Path(str((api.snapshot(ctx).get("ui") or {}).get("toast", {})
                       .get("text", "")).split("已导出：")[-1])
print("结算后连导两次（= 两条按钮路）逐字节相同：",
      settled_path.read_bytes() == second_path.read_bytes(),
      "（%s vs %s）" % (settled_path.name, second_path.name))

# --- 再导一次（同一局、结算前后各一次之外，再看两条路同内容）
bridge.dispatch(ctx, "csv.export", {"path": str(root / "副本.csv")})
copy_path = root / "副本.csv"
print("显式 path 导出与默认路径逐字节相同：",
      copy_path.read_bytes() == settled_path.read_bytes())

# --- 删成交：理由消失 + 统计变化
before = snap["settlement"]["summary"]
print("\n=== 删成交 ===")
print("删除前：trades=%d summary=%s" % (len(snap["trades"]),
                                    {k: round(float(before[k]), 4) for k in
                                     ("return_pct", "trades", "win_rate", "duration_days", "flat_days")}))
bridge.dispatch(ctx, "trade.delete", {"seq": 2})
snap = api.snapshot(ctx)
after = snap["settlement"]["summary"]
print("删除后：trades=%d summary=%s" % (len(snap["trades"]),
                                    {k: round(float(after[k]), 4) for k in
                                     ("return_pct", "trades", "win_rate", "duration_days", "flat_days")}))
print("删除后理由还出现在任何地方：",
      any("跌破 5 日线" in str(row.get("reason"))
          for row in (snap["trades"] + snap["chart"]["markers"]
                      + snap["tools"]["journal"] + snap["settlement"]["markers"])))
print("删除后两处索引：trades=%s chart.markers=%s settlement.markers=%s" % (
    [row["seq"] for row in snap["trades"]],
    [row["seq"] for row in snap["chart"]["markers"]],
    [row["seq"] for row in snap["settlement"]["markers"]]))
print("现金/持仓：", round(snap["account"]["cash"], 2), snap["account"]["long"]["qty"])
print("\nroot =", root)
