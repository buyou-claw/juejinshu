"""稳定控件编号（`data-id`）与可读值钩子（`data-test`）。

出处：`docs/02` §12 / `docs/03` §6。**只增不改**：门按 `[data-id="..."]` 定位，
不靠坐标；改名等于把门打断。界面（票 02 起）从这里抄字符串，不自己拼。
"""
from __future__ import annotations

# ---------------------------------------------------------------- 壳
NAV_HOME = "nav.home"
NAV_BACK = "nav.back"
NAV_SETTINGS = "nav.settings"
NAV_ARCHIVE = "nav.archive"
NAV_TOOLS = "nav.tools"
THEME_TOGGLE = "theme.toggle"
THEME_TWEAKS = "theme.tweaks"
APP_TOAST = "app.toast"

# ---------------------------------------------------------------- 首页
# 参数卡：11 项各一个控件，点一次就改（没有开合件，`adr/0010` 取代 adr/0002 的 chip 方案）。
# 编号用 `train.field.<Settings 字段名>`，与设置页的 `settings.field.<name>` 同名对齐。
TRAIN_START = "train.start"
TRAIN_FIELD_PREFIX = "train.field."  # + 11 个字段名（见 TRAIN_FIELD_NAMES）
TRAIN_SPAN_CUSTOM = "train.span.custom"
TRAIN_SPAN_UNLIMITED = "train.span.unlimited"
TRAIN_SPAN_INPUT = "train.span.input"
TRAIN_CASH_50000 = "train.cash.50000"
TRAIN_CASH_100000 = "train.cash.100000"
TRAIN_CASH_500000 = "train.cash.500000"
TRAIN_CASH_INPUT = "train.cash.input"
HOME_ARCHIVE_ROW = "home.archive.row"        # 带 data-archive-id；整行 → 复盘
HOME_ARCHIVE_DETAIL = "home.archive.detail"  # 行尾「详情」→ 11 列抽屉（不触发整行）

#: 参数卡的 11 项 = `docs/02` §3 那张表（常用 6 + 规则 5）；名字是 `Settings` 的字段名。
#: 常用 6：初始资金 / 跨度 / 允许做空 / 隐藏日期 / 隐藏名称 / 随机选股
#: 规则 5：交易费率 / 允许 T+0 / 涨跌停限制 / 随机选股池 / 买入设止损
TRAIN_FIELD_NAMES: tuple[str, ...] = (
    "initial_cash", "span_days", "allow_short", "hide_date", "hide_name", "random_stock",
    "fee_rate", "allow_t0", "price_limit", "pool_filter", "set_stop_on_buy",
)

# ---------------------------------------------------------------- 实战·状态条
STATUS_EXPIRED = "status.expired"
STATUS_TOOLS = "status.tools"
ACCOUNT_QTY = "account.qty"

# ---------------------------------------------------------------- 实战·工具条
CHART_PERIOD_5M = "chart.period.5m"
CHART_PERIOD_15M = "chart.period.15m"
CHART_PERIOD_30M = "chart.period.30m"
CHART_PERIOD_60M = "chart.period.60m"
CHART_PERIOD_120M = "chart.period.120m"
CHART_PERIOD_1D = "chart.period.1d"
CHART_PERIOD_1W = "chart.period.1w"
CHART_PERIOD_1M = "chart.period.1M"  # 月线；契约原文就是大写 M
CHART_ZOOM_OUT = "chart.zoom.out"
CHART_ZOOM_IN = "chart.zoom.in"
CHART_ZOOM_PCT = "chart.zoom.pct"
CHART_INDICATOR_MENU = "chart.indicator.menu"
CHART_INDICATOR_MAIN = "chart.indicator.main"
CHART_INDICATOR_SUB = "chart.indicator.sub"

# ---------------------------------------------------------------- 实战·图表与右键层
CHART_CANVAS = "chart.canvas"
CHART_MARKER = "chart.marker"  # 带 data-side / data-seq
CHART_CROSSHAIR = "chart.crosshair"
CHART_MENU = "chart.menu"
MENU_ANNOTATION = "menu.annotation"
MENU_RULER_WAVE = "menu.ruler.wave"
MENU_RULER_MEASURE = "menu.ruler.measure"
MENU_STOP = "menu.stop"
MENU_INDICATOR_PARAMS = "menu.indicator.params"
MENU_OVERLAY = "menu.overlay"
MENU_CHART_SETTINGS = "menu.chart.settings"
MENU_CSV = "menu.csv"

# ---------------------------------------------------------------- 实战·操作条
ORDER_BUY = "order.buy"
ORDER_SELL = "order.sell"
ORDER_SHORT = "order.short"
ORDER_COVER = "order.cover"
ORDER_HOLD = "order.hold"
REPLAY_NEXT = "replay.next"
REPLAY_PLAY = "replay.play"
REPLAY_SPEED_1 = "replay.speed.1"
REPLAY_SPEED_2 = "replay.speed.2"
REPLAY_SPEED_4 = "replay.speed.4"
SESSION_FINISH = "session.finish"

# ---------------------------------------------------------------- 弹层
ORDER_DIALOG = "order.dialog"
ORDER_QTY = "order.qty"
ORDER_PRICE = "order.price"
ORDER_SUBMIT = "order.submit"
ORDER_CANCEL = "order.cancel"
NOTE_BUBBLE = "note.bubble"
NOTE_EDITOR = "note.editor"
NOTE_SAVE = "note.save"
NOTE_CANCEL = "note.cancel"
CONFIRM_DIALOG = "confirm.dialog"
CONFIRM_YES = "confirm.yes"
CONFIRM_NO = "confirm.no"
TOOLS_WINDOW = "tools.window"
TOOLS_TRADE_HISTORY = "tools.trade_history"
TOOLS_JOURNAL = "tools.journal"
TOOLS_ORIG_DETAIL = "tools.orig_detail"

# ---------------------------------------------------------------- 结算
SETTLE_RETURN = "settle.return"
SETTLE_STATS_TOGGLE = "settle.stats.toggle"
SETTLE_MARKER_ROW = "settle.marker.row"  # 带 data-seq
SETTLE_REPLAY = "settle.replay"
SETTLE_AGAIN = "settle.again"
SETTLE_CSV = "settle.csv"

# ---------------------------------------------------------------- 设置
SETTINGS_TAB_APPEARANCE = "settings.tab.appearance"
SETTINGS_TAB_TRAINING = "settings.tab.training"
SETTINGS_TAB_DATA = "settings.tab.data"
SETTINGS_TAB_ABOUT = "settings.tab.about"
SETTINGS_FIELD_PREFIX = "settings.field."  # + 15 项字段名
THEME_RADIUS = "theme.radius"
THEME_FONT_SCALE = "theme.fontScale"
THEME_RESET = "theme.reset"
THEME_EXPORT = "theme.export"
THEME_IMPORT = "theme.import"
SETTINGS_DATA_PACK_IMPORT = "settings.data.pack_import"
SETTINGS_DATA_PACK_EXPORT = "settings.data.pack_export"

# 8 个可调界面色（均线色与红涨绿跌语义不在可调范围）
THEME_COLOR_KEYS = ("bg", "panel", "fg", "accent", "up", "down", "line", "muted")
THEME_COLOR_PREFIX = "theme.color."  # + THEME_COLOR_KEYS
THEME_COLOR_BG = "theme.color.bg"
THEME_COLOR_PANEL = "theme.color.panel"
THEME_COLOR_FG = "theme.color.fg"
THEME_COLOR_ACCENT = "theme.color.accent"
THEME_COLOR_UP = "theme.color.up"
THEME_COLOR_DOWN = "theme.color.down"
THEME_COLOR_LINE = "theme.color.line"
THEME_COLOR_MUTED = "theme.color.muted"

# ---------------------------------------------------------------- 存档
# 抽屉里只剩 复盘 / 删除 / 导出 / 导入（`adr/0010`：续训连命令层一起删了）
ARCHIVE_DETAIL = "archive.detail"
ARCHIVE_REVIEW = "archive.review"
ARCHIVE_DELETE = "archive.delete"
ARCHIVE_EXPORT = "archive.export"
ARCHIVE_IMPORT = "archive.import"
ARCHIVE_CLOSE = "archive.close"

# ---------------------------------------------------------------- 四态
STATE_LOADING = "state.loading"
STATE_EMPTY = "state.empty"
STATE_ERROR = "state.error"
STATE_ERROR_RETRY = "state.error.retry"

SHELL_IDS = (
    NAV_HOME, NAV_BACK, NAV_SETTINGS, NAV_ARCHIVE, NAV_TOOLS, THEME_TOGGLE,
    THEME_TWEAKS, APP_TOAST,
)
HOME_IDS = (
    TRAIN_START, TRAIN_SPAN_CUSTOM, TRAIN_SPAN_UNLIMITED, TRAIN_SPAN_INPUT,
    TRAIN_CASH_50000, TRAIN_CASH_100000, TRAIN_CASH_500000, TRAIN_CASH_INPUT,
    HOME_ARCHIVE_ROW, HOME_ARCHIVE_DETAIL,
)
LIVE_STATUS_IDS = (STATUS_EXPIRED, STATUS_TOOLS, ACCOUNT_QTY)
PERIOD_IDS = (
    CHART_PERIOD_5M, CHART_PERIOD_15M, CHART_PERIOD_30M, CHART_PERIOD_60M,
    CHART_PERIOD_120M, CHART_PERIOD_1D, CHART_PERIOD_1W, CHART_PERIOD_1M,
)
TOOLBAR_IDS = PERIOD_IDS + (
    CHART_ZOOM_OUT, CHART_ZOOM_IN, CHART_ZOOM_PCT, CHART_INDICATOR_MENU,
    CHART_INDICATOR_MAIN, CHART_INDICATOR_SUB,
)
CHART_IDS = (
    CHART_CANVAS, CHART_MARKER, CHART_CROSSHAIR, CHART_MENU, MENU_ANNOTATION,
    MENU_RULER_WAVE, MENU_RULER_MEASURE, MENU_STOP, MENU_INDICATOR_PARAMS,
    MENU_OVERLAY, MENU_CHART_SETTINGS, MENU_CSV,
)
ORDER_BAR_IDS = (
    ORDER_BUY, ORDER_SELL, ORDER_SHORT, ORDER_COVER, ORDER_HOLD, REPLAY_NEXT,
    REPLAY_PLAY, REPLAY_SPEED_1, REPLAY_SPEED_2, REPLAY_SPEED_4, SESSION_FINISH,
)
DIALOG_IDS = (
    ORDER_DIALOG, ORDER_QTY, ORDER_PRICE, ORDER_SUBMIT, ORDER_CANCEL, NOTE_BUBBLE,
    NOTE_EDITOR, NOTE_SAVE, NOTE_CANCEL, CONFIRM_DIALOG, CONFIRM_YES, CONFIRM_NO,
    TOOLS_WINDOW, TOOLS_TRADE_HISTORY, TOOLS_JOURNAL, TOOLS_ORIG_DETAIL,
)
SETTLE_IDS = (
    SETTLE_RETURN, SETTLE_STATS_TOGGLE, SETTLE_MARKER_ROW, SETTLE_REPLAY,
    SETTLE_AGAIN, SETTLE_CSV,
)
THEME_COLOR_IDS = tuple(THEME_COLOR_PREFIX + key for key in THEME_COLOR_KEYS)
SETTINGS_IDS = (
    SETTINGS_TAB_APPEARANCE, SETTINGS_TAB_TRAINING, SETTINGS_TAB_DATA,
    SETTINGS_TAB_ABOUT, THEME_RADIUS, THEME_FONT_SCALE, THEME_RESET, THEME_EXPORT,
    THEME_IMPORT, SETTINGS_DATA_PACK_IMPORT, SETTINGS_DATA_PACK_EXPORT,
) + THEME_COLOR_IDS
ARCHIVE_IDS = (
    ARCHIVE_DETAIL, ARCHIVE_REVIEW, ARCHIVE_DELETE, ARCHIVE_EXPORT, ARCHIVE_IMPORT,
    ARCHIVE_CLOSE,
)
STATE_IDS = (STATE_LOADING, STATE_EMPTY, STATE_ERROR, STATE_ERROR_RETRY)

ALL_IDS: tuple[str, ...] = (
    SHELL_IDS + HOME_IDS + LIVE_STATUS_IDS + TOOLBAR_IDS + CHART_IDS + ORDER_BAR_IDS
    + DIALOG_IDS + SETTLE_IDS + SETTINGS_IDS + ARCHIVE_IDS + STATE_IDS
)

# 带参数的两族只给前缀，具体值由 11 个首页字段 / 14 个设置字段 / 8 个颜色键拼出来
ID_PATTERNS = (SETTINGS_FIELD_PREFIX, THEME_COLOR_PREFIX, TRAIN_FIELD_PREFIX)


def settings_field(name: str) -> str:
    """`settings.field.<name>`，`name` 用 Settings 的 14 个字段名。"""
    return SETTINGS_FIELD_PREFIX + name


def train_field(name: str) -> str:
    """`train.field.<name>`，`name` 用首页参数卡那 11 个字段名（`TRAIN_FIELD_NAMES`）。"""
    return TRAIN_FIELD_PREFIX + name


# ---------------------------------------------------------------- data-test（可读值钩子）
DATA_TEST_STATUS_PRICE = "status.price"
DATA_TEST_STATUS_CHANGE = "status.change"
DATA_TEST_STATUS_CHANGE_PCT = "status.change_pct"
DATA_TEST_STATUS_OPEN = "status.open"
DATA_TEST_STATUS_HIGH = "status.high"
DATA_TEST_STATUS_LOW = "status.low"
DATA_TEST_STATUS_PROGRESS = "status.progress"
DATA_TEST_ACCOUNT_CASH = "account.cash"
DATA_TEST_ACCOUNT_QTY = "account.qty"
DATA_TEST_ACCOUNT_COST = "account.cost"
DATA_TEST_ACCOUNT_T1 = "account.t1"
DATA_TEST_CHART_BARS = "chart.bars"
DATA_TEST_CHART_PERIOD_LABEL = "chart.period_label"
DATA_TEST_CHART_ZOOM_LABEL = "chart.zoom_label"
DATA_TEST_SETTLE_RETURN = "settle.return"
DATA_TEST_SETTLE_STATS = "settle.stats"
DATA_TEST_SETTLE_TRADES = "settle.trades"
DATA_TEST_HOME_SESSIONS = "home.stat.sessions"
DATA_TEST_HOME_WINRATE = "home.stat.winrate"
DATA_TEST_HOME_RETURN = "home.stat.return"
DATA_TEST_HOME_DRAWDOWN = "home.stat.drawdown"
DATA_TEST_HOME_ARCHIVE_ROW = "home.archive.row"
DATA_TEST_TOAST_TEXT = "toast.text"
DATA_TEST_DATA_SUMMARY = "data.summary"

ALL_DATA_TEST: tuple[str, ...] = (
    DATA_TEST_STATUS_PRICE, DATA_TEST_STATUS_CHANGE, DATA_TEST_STATUS_CHANGE_PCT,
    DATA_TEST_STATUS_OPEN, DATA_TEST_STATUS_HIGH, DATA_TEST_STATUS_LOW,
    DATA_TEST_STATUS_PROGRESS, DATA_TEST_ACCOUNT_CASH, DATA_TEST_ACCOUNT_QTY,
    DATA_TEST_ACCOUNT_COST, DATA_TEST_ACCOUNT_T1, DATA_TEST_CHART_BARS,
    DATA_TEST_CHART_PERIOD_LABEL, DATA_TEST_CHART_ZOOM_LABEL, DATA_TEST_SETTLE_RETURN,
    DATA_TEST_SETTLE_STATS, DATA_TEST_SETTLE_TRADES, DATA_TEST_HOME_SESSIONS,
    DATA_TEST_HOME_WINRATE, DATA_TEST_HOME_RETURN, DATA_TEST_HOME_DRAWDOWN,
    DATA_TEST_HOME_ARCHIVE_ROW, DATA_TEST_TOAST_TEXT, DATA_TEST_DATA_SUMMARY,
)


def data_id_selector(data_id: str) -> str:
    """给门用：`[data-id="..."]`。"""
    return f'[data-id="{data_id}"]'


def data_test_selector(key: str) -> str:
    """给门用：`[data-test="..."]`。"""
    return f'[data-test="{key}"]'
