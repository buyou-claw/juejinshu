/* menu.js · 右键层 / 下单框 / 理由气泡 / 确认框 / 工具窗（空壳，归 07 / 10 / 13 号票）
   ----------------------------------------------------------------------------
   DOM 已经在 index.html 里（chart.menu 的 8 项、order.dialog、note.bubble、confirm.dialog、
   tools.window），全部带 data-id 并写明置灰原因。本文件只留装配点：
     JJS.menu.openChart(x, y)        右键图表 → chart.menu（PC 右键 / 平板长按，同一份定义）
     JJS.menu.openOrder(side)        order.dialog（07）
     JJS.menu.openNote(seq)          note.bubble（10）
     JJS.menu.confirm(opts)          confirm.dialog（04/09 的二次确认）
     JJS.menu.closeAll()             收起所有弹层
   注意：`docs/02` §7.3 明确没有「画线工具」，8 项里也不含它。
*/
(function () {
  "use strict";
  var JJS = (window.JJS = window.JJS || {});
  JJS.menu = {
    openChart: function (/* x, y */) { /* 13 */ },
    openOrder: function (/* side */) { /* 07 */ },
    openNote: function (/* seq */) { /* 10 */ },
    confirm: function (/* opts */) { /* 04/09 */ },
    closeAll: function () {
      ["#order-dialog", "#note-bubble", "#confirm-dialog"].forEach(function (sel) {
        var el = document.querySelector(sel);
        if (el) el.hidden = true;
      });
    }
  };
})();
