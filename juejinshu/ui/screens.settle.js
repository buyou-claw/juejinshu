/* screens.settle.js · 结算屏（空壳，归 09 号票）
   ----------------------------------------------------------------------------
   本票只放 DOM 与 data-id / data-test（settle.*），并留两个装配点：
     JJS.screens.settle.render(settlement)   按 docs/03 §8 填 6 项摘要 + 14 项完整统计
     JJS.screens.settle.markers(settlement)  填 settle.marker.row（data-seq），点行跳 K 线
   形状：summary{return_pct,win_rate,profit_factor,max_drawdown,trades,duration_days,flat_days}
         full{14 项}、markers[{seq,time,action,price,reason,return_pct}]、csv_path
*/
(function () {
  "use strict";
  var JJS = (window.JJS = window.JJS || {});
  JJS.screens = JJS.screens || {};
  JJS.screens.settle = {
    render: function (/* settlement */) { /* 09 */ },
    markers: function (/* settlement */) { /* 09 */ }
  };
})();
