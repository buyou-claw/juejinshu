/* screens.live.js · 实战屏交互（空壳，归 04 / 05 / 06 / 07 / 08 号票）
   ----------------------------------------------------------------------------
   这里只留注册点：各票用 `JJS.on('<data-id>', fn)` 加自己的行为，不改 app.js。
   本票已经把 DOM、置灰原因（title）与命令转发放好：
     - 按钮 → 发 `/api/command`（order.open / order.hold / replay.next / replay.play /
       replay.speed / train.finish），内核那一半等对应票；
     - 到期徽标 `status.expired`、进度 `status.progress`、账户四项由 app.js 按快照填。
   待接入（docs/03 §5）：
     04 开局/推进/到期  05 播放与缩放  06 持仓与 T+1  07 下单框  08 周期与指标
*/
(function () {
  "use strict";
  var JJS = (window.JJS = window.JJS || {});
  JJS.screens = JJS.screens || {};
  JJS.screens.live = {
    mount: function (/* snapshot */) { /* 04：进屏时按快照初始化一次 */ },
    keys: function (/* keymap */) { /* 04/05：屏幕相关的键位补充 */ }
  };
})();
