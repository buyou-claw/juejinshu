# ADR-0009 · 存档索引增补第 8 个键 `Status`

- 状态：已接受（2026-11-22）；**取值集合已被 `adr/0010` 取代**：现在是「已完成 / 快照」，
  「续训中」不再产生（老档里的旧值读出来按「快照」对待）。第 8 个键本身、读写口径不变。
- 相关：`docs/04` §7、`docs/03` §9、`adr/0008`（同一批「只增」的契约登记）、票 11

## 背景

硬规矩 3 要求「口径照 v1：交易、费用、T+1、跨度、**存档字段**、CSV 列一律不改；要改先写 ADR」，
右列写的症状就是「存档或 CSV 字段变了却没有 ADR」。

v1 的存档索引每条 `[JyData{k}]` 只写 **7 个键**（`E:\ai_project\trader-pratice\yifei_clone\records.py:224-233`）：

```ini
[JyData1]
JyDate= / StartDate= / Startid= / EndDate= / FileName= / CSZJ= / YkNum=
```

v2 的 `domain/archive.py` 写 **8 个**：前 7 个键名与顺序与 v1 逐字一致，第 8 个是
`Status=已完成|续训中`（`archive.INI_KEYS`、`Record.section()`）。这份增补此前在
`docs/*.md` 与 `docs/adr/*.md` 里都没有决策痕迹（搜 `history.ini` 与 `Status=` 在 ADR 里 0 命中），
属于「代码跑在文档前面」。

## 决定

1. `[JyData{k}]` 的第 8 个键 `Status`，紧跟 `YkNum` 之后；取值只有 `已完成` / `续训中` 两个词
   （`archive.STATUS_DONE` / `archive.STATUS_RESUMING`），不写别的词。
2. **兼容性（v1 侧，读）**：v1 `records._read_ini()`（`records.py:128-142`）用 `configparser`
   （`interpolation=None`，`optionxform=str` 保大小写）把整段读进来，而 `load_archives()`
   （`records.py:145-172`）只**按名字取**那 7 个键 —— 多出来的 `Status=` 被忽略，不报错、
   不影响任何一条记录的解析。所以 v1 打开同一份 `history.ini` 照常见到全部记录。
3. **兼容性（v1 侧，写）**：v1 `save_archives()`（`records.py:202-235`）是**整份重写**那 7 个键；
   只要 v1 回写过这一份文件，`Status` 就被抹掉。v2 读盘缺键时按 `已完成` 兜底
   （`archive.record_from_section()`），不会因此崩、也不会丢记录 —— 只会丢掉「续训中」这个瞬时态。
4. **影响面**：①`tools.orig_detail`（原版明细，11 列只读表）读它当「当前状态」列
   （`kernel/providers/tools.py` 的 `STATUS_KEYS`，兼容 v1 可能出现的 `State` / `当前状态`，
   都没有就现算 `已完成`）；②存档列表第 11 列与 `home.archives[].status` 用它区分
   「已完成 / 续训中」。两处都只**读**这一个键，没有第二份状态源。
5. 前 7 个键的**名字、顺序、格式、GBK + CRLF** 一个字不动（`docs/04` §7）。

## 后果

- 存档列表与「原版明细」不用为每条记录开 `jyRec<k>.json` 就知道这条是打完了还是接着打的。
- 代价：这不是 v1 的字段 —— v1 读到就当没有；两边轮流写同一份存档目录时，状态会退回「已完成」。
- 代价：`docs/04` §7 从「7 个键的样例」改成**逐字列 8 个**并标注第 8 个的出处（本次一并改）。
- 代价：`history.ini` 不再与 v1 逐字节同构，跨版本比对存档索引时要允许第 8 行存在。

## 替代方案

- **不写状态**，续训状态从明细文件的 `finished` 反推：字段与 v1 完全一致，但存档列表要为每条
  记录多开一个 `jyRec<k>.json`（列表变慢），而「原版明细」只有 `history.ini` 可读、拿不到状态。否决。
- **另建 sidecar**（如 `history.status.json`）：状态与索引分成两份写、两份读，可能不同步，
  等于给「当前状态」造第二个真源。否决。
- 把状态塞进 `JyDate` 之类的老键（如 `2026-11-21*`）：当场污染 v1 要解析的字段，否决。
