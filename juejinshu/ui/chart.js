/* chart.js · K 线渲染（空壳，归 04 / 05 / 08 / 13 号票）
   ----------------------------------------------------------------------------
   本票只把接口留在这里，不写一行渲染：
     JJS.chart.render(snapshot)      按 chart.bars / indicators / zoom 画主图+副图
     JJS.chart.markers(snapshot)     买卖点三角 + 备注圆点（chart.marker，含 data-side/data-seq）
     JJS.chart.crosshair(on)         十字光标（chart.crosshair）
     JJS.chart.ruler(on, mode)       波段尺 / 量度尺
     JJS.chart.reset()               清空图，回到占位
   宿主：`[data-id="chart.canvas"]`；颜色一律取 token（--up/--down/--line/--muted/--chart-bg），
   均线色固定 --ma5/--ma10/--ma20（docs/02 §1，不在可调范围）。
*/
(function () {
  "use strict";
  var JJS = (window.JJS = window.JJS || {});
  var host = function () { return document.querySelector('[data-id="chart.canvas"]'); };

  JJS.chart = {
    host: host,
    render: function (/* snapshot */) { /* 04/05/08：这里画 K 线、周期、指标 */ },
    markers: function (/* snapshot */) { /* 10/13：买卖点与备注 */ },
    crosshair: function (/* on */) { /* 05：十字光标 */ },
    ruler: function (/* on, mode */) { /* 13：尺子 */ },
    reset: function () {
      var el = host();
      if (el) el.querySelectorAll(".marker").forEach(function (n) { n.remove(); });
    }
  };
})();
