# 11: 存档、续训与跨设备存档包

**What to build:** 一局结束写存档（11 列），首页最近存档能看到、点开是详情；能「继续训练」接着走、能删单条；能把存档导出成一个文件、在另一台机器导入，统计一致。

**Blocked by:** 09

**Status:** resolved

- [x] 存档 11 列字段与原版 `history.ini` 兼容（可被 v1 读、v1 的存档能被本版读）
- [x] 保存 → 关程序 → 重开 → 继续训练，游标、持仓、资金一致
- [x] 删除单条有二次确认，删完列表与统计同步
- [x] 导出的存档包在另一路径导入后，局数与统计一致
- [x] 存档目录不可写时有明确提示，不丢当前局

> **票 09 尚未合入**，所以「结算后写档」这一步由命令 `archive.save` 承接：谁结算谁发这条
> （`train.finish{choice:"settle"}` → 平仓 → 统计 → `archive.save`）。存档需要结算数据时
> **只消费** `ctx.settlement`（`docs/03` §8 的形状），不去改它的产出；没有它时 `summary` 给空对象。

## 交付证据（2026-11-21，分支 `ticket/11-archive-portability`）

- 域层 `juejinshu/domain/archive.py`（11 列 / `history.ini` / 明细 / `.zip` / 续训 / 统计）、
  命令胶水与首页分区 `juejinshu/kernel/providers/home.py`、
  界面 `ui/index.html`（存档详情 11 列表格 + 隐藏的导入文件框）、`ui/app.js`（抽屉渲染、
  二元确认、内核提示条、Ctrl+S）、`ui/styles.css`
- 测试：`analysis/tests/test_archive_{columns,ini,save,resume,delete_pack,unwritable}.py`
  + 测试台 `analysis/tests/archive_lab.py`（假资源库，快层，不碰 7 GB 真库）
- 真资源库实跑（`YF_RESOURCE_LIB=E:\ai_project\trader-pratice\resource_lib`，seed 20261121，
  `sz300477`，窗口 939→1251）一条真实存档：

  | 列 | 值 |
  |---|---|
  | 存档编号 | `B1` |
  | 训练日期 | `2026-11-21` |
  | 起止K线 | `2019-09-25—2019-11-06`（全角破折号） |
  | 天数 | `26` |
  | 初始资金 | `100000元` |
  | 结束资金 | `100097元` |
  | 盈亏 | `盈` |
  | 月收益率 | `0.07%`（简单除 `0.10/(26/20)`） |
  | 年收益率 | `0.90%`（简单除 `0.10/(26/240)`） |
  | 本次总收益 | `0.10%` |
  | 当前状态 | `已完成` |

  `history.ini`（GBK + CRLF，163 字节，11 个 CRLF、0 个落单 LF）：

  ```ini
  [System]
  RecordNum=1
  [JyData1]
  JyDate=2026-11-21
  StartDate=20190925
  Startid=939
  EndDate=20191106
  FileName=jyRec1.ini
  CSZJ=100000
  YkNum=97
  Status=已完成
  ```

- v1 互读（现 `import yifei_clone.records` 读同一份文件）：
  `load_archives` → `[(1, '2026-11-21', 20190925, 20191106, 100000.0, 97.0)]`；
  它的 11 列 `['B1','2026-11-21','20190925—20191106','26','100000元','100097元','盈','0.07%','0.90%','0.10%','']`
  —— 与这一版逐格相同，只有两处 v1 本来就不填的格子不同：起止日期 v1 打 8 位原样、第 11 列 v1 恒空。
  反向：v1 的 `save_archives()` 写的文件本版列得出来（`test_v1_writes_what_this_version_reads`）。
- 续训（内核重起）：保存前 `(cursor=964, qty=0, cash=100096.56)` → 续回后逐值相同；
  假名 `GP70835640 → GP22231335` 重生，真代码 `sz300477` 只在内核里。
- 删除：`archive.delete{id}` 只挂 `confirm.dialog`（文案 `删除存档 B1？删了不能恢复。`，
  按钮是 `confirm.yes/no`），`{confirm:true}` 才删 → 局数 `1 → 0`、明细文件消失；
  `{confirm:false}` 取消后列表不变。
- 存档包：`.zip`（`manifest.json` 11 列 + 版本号 `2.0.0`、`detail.json` 明细、`reasons.json` 理由）
  1978 字节；导出 → 删 → 导入后 `stats` 与 11 列逐值回到导出前。
- 不可写：`ARCHIVE_FAILED` + `写不了存档目录，这一局还在；检查目录权限后重试：[Errno 13] 拒绝访问`，
  `phase` 仍 `training`、会话仍在、游标不动、还能继续推。

### 与 09 / 14 的接口

- **谁写存档**：`archive.save`（本票）。票 09 的结算流程在 `force_close()` + 统计之后发这条命令；
  `ctx.settlement`（`docs/03` §8）存在时本票把它折进明细的 `summary`，不存在时 `summary={}`。
- **`accept_v0` 怎么触发**：流程 4 走「首页最近存档行 → 详情 11 列 → 继续训练 / 删除 / 导出 / 导入」，
  断言点用 `[data-test="home.archive.row"]`、`[data-test="home.stat.*"]`、
  `[data-test="archive.columns"]` 与 `[data-id="archive.*"]`。
