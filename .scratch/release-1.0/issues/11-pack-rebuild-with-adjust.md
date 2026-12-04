# 11: 打包器应用复权 + 重打数据包

**What to build:** 数据包里的价格就是复权后的价格，PC 与手机读到的是同一套数；回填与复权都定稿之后重打一版包，作为 1.0.0 的唯一数据载体。

**Blocked by:** 03, 05

**Status:** resolved

- [x] 打包时应用因子，包内即前复权价；同一票在包内读取与库内读取逐根一致（抽样 200 只）
- [x] 新包体积约 7.5 GB；`--check` 全绿（整文件 sha256 + 逐块 CRC）
- [x] 产出 5 个分卷 + sha256 清单 + 合并说明；按说明合并后 sha256 与清单一致
- [x] 打包器断点续跑幂等：中断后重跑与一次跑完结果一致
- [x] 旧 4.56 GB 包保留作回归对照，不被覆盖
- [x] 包内不存在「主板单日 |收益| > 21%」的根（和 05 的断言同一口径）

## 交付证据（2026-12-05）

解释器 `E:\ai_project\juejinshu-wt\_integration\.venv\Scripts\python.exe`，工作树 `E:\ai_project\juejinshu-wt\t11`。
产物全在仓库外 `E:\ai_project\juejinshu-wt\_shared\`（不进 git）。

### 1 全量包（复权价）

`python tools\pack_build.py --out E:\ai_project\juejinshu-wt\_shared\full-1.0.0.jjspack`
（后台，4,329.1 s = 72 min 9 s）：

| 项 | 值 |
|---|---|
| 体积 | **7,406,493,766 B（7.41 GB / 6.90 GiB）** |
| 票 / 根数 | **3,789 票**；日线 **14,559,840** + 5 分钟 **698,324,590**（合计 712,884,430 根） |
| 覆盖 | 分钟与日线都是 2000-01-04 .. 2026-02-27；`since` 0（未裁） |
| sha256 | `a6610a856a13f91ad3d6f1be8f2ffdbf085d0c08bbf0832f66f5977ea7d0fcee` |
| file_digest（头内） | `c8031a5ae1692d031642dd361a258add13726c4b685648fc7fa6b77d09320784` |
| 索引 | 185,895 B 压后（3,789 × 112 B 未压）；`packer_version` 1 |

### 2 `--check`（深检：整文件 sha256 + 逐块 CRC + 索引范围）

`python tools\pack_build.py --check --out ...\full-1.0.0.jjspack` → 退出 0，摘录：

```
逐块 CRC    7,566 块 / 7063.2 MB：全对
索引范围    数据区 [200,787, 7,406,493,766) 被索引正好盖满（无洞 / 无重叠）
file_digest c8031a5a…320784（与文件头一致）
sha256      a6610a85…d0fcee（与 .sha256 一致）
```

`--check` 的判据从「头 / 索引 / 摘要」扩到「每一块」（新增 `scan_blocks()`：逐块 CRC32 +
数据区被索引正好盖满）；`--quick` 保留原来那套快判据（7.5 GB 不读数据区）。`--checkpoint N`
一并开放到命令行（续跑幂等的实验要用）。

### 3 包内即复权价（两条判据）

`python tools\pack_probe.py --pack ...\full-1.0.0.jjspack --sample 200 --scan --report ...\pack-probe-1.0.0.json`
→ 退出 0：

- **抽样 200 只逐根比**「包内读取 vs 库内读取」（`FilePack.bars` vs `ResourceLibrary.daily_bars/minute_bars`，
  按 f32 投影比）：日线 **761,459 根** + 5 分钟 **36,521,659 根**，**全等**，417.3 s；
- **全包重扫**（与票 05 同一条口径：5 分钟折叠日 K、只比相邻交易日、因子变化按库的
  `adjust/factors.json` 判）：2,926 只主板 / 12,267,822 个交易日 / 读 2,920 块 5,626.3 MB →
  包内 |日收益| > 21% 的根 **439 根 / 355 只票**，其中**相邻交易日且当日因子变化 = 0 根**；
  残差 439 = 停复牌 328 + 个股异常 111（与票 05 在库上扫出的 439 根 / 因子变化 0 同一读数）。
  价格只从包里读，因子只用于分类 —— **没有再乘一次**（再乘就是 `f²`，本票一开始踩过：
  21% 命中从 12 根变成 11 根「因子变化」假红）。

### 4 分卷（5 卷 + 清单 + 合并说明 + 真合并验证）

`python tools\pack_split.py --pack ...\full-1.0.0.jjspack --parts 5 --split --verify` → 退出 0：

| 卷 | 字节 | sha256（前 12） |
|---|---|---|
| `full-1.0.0.jjspack.001` | 1,481,298,754 | `eddd727cf3ae` |
| `.002` | 1,481,298,753 | `82ebc0434e3d` |
| `.003` | 1,481,298,753 | `73bc7028952e` |
| `.004` | 1,481,298,753 | `6171cb05b44e` |
| `.005` | 1,481,298,753 | `73099e62a887` |

清单 `full-1.0.0.jjspack.parts.sha256`（`sha256sum -c` 认的一行）+ `.parts.json` + `.parts.txt`
（Windows `copy /b` / Linux `cat` 两种写法 + `--merge`）。**按 `.parts.txt` 的 Windows 写法真合并一次**：
`copy /b .001+.002+.003+.004+.005 → full-1.0.0.merged.jjspack`，15.4 s，7,406,493,766 B，
sha256 = `a6610a85…d0fcee`（与清单、与 `<pack>.sha256` 同一条链）；`--verify` 走工具再拼一遍也一致，
验完删除临时文件。再按**发版现场**跑一次（只给 5 卷 + 清单、没有包本体）：`--merge` 拼出
7,406,493,766 B / 同名 sha256，`pack_split.py` 的合并不再要求包本体先存在。

### 5 断点续跑幂等（真库、真杀进程）

`python tools\pack_resume_check.py --codes 20 --checkpoint 2 --interrupt-after 6` → 退出 0，60.9 s：

```
一次跑完     36,415,137 B  sha256 9c3eead7e7297e62
中断          state 说已写 6 票，`.part` 13,987,102 B（多塞了 4096 B 垃圾）
续跑完       36,415,137 B  sha256 0e0aa9f93f83444b
抹掉钟变字段 逐字节相等
逐根比       3,473,486 根：全等
```

（`built_at` 16..24 与随它变的 `file_digest` 128..160 抹掉再比，`adr/0017` §1.2 的口径；
续跑时 `.part` 尾巴那 4,096 B 被 state 截掉，不参与成包。）

### 6 `device.jjspack`（冒烟包）

`python tools\pack_build.py --codes smoke --out E:\ai_project\juejinshu-wt\_shared\device.jjspack` →
**19,539,000 B（18.6 MB）/ 10 票 / 日线 38,560 + 5 分钟 1,849,379 根**，
sha256 `b9555f2346906f1699e01e2cd7657549d6254651f2378167185034dbe05ed704`；
`--check` → 逐块 CRC 20 块全对、索引范围盖满、摘要一致，退出 0。同样是复权价。

### 7 旧包保留

`_shared\full.jjspack` = 4,556,997,536 B、`2026-11-30 01:42:36`、sha256 `72dd900e…398518`，
**一个字节没动**（新包另起名 `full-1.0.0.jjspack`）。

### 8 文档数字（按实测改写）

`adr/0022`（标题 7.4 GB、决定 1/4/5、后果；新增「票 11 实测」一节）、`adr/0017` §11 包体积行与
§11.1 表（新增 1.0.0 行 + 复权价说明）、`docs/00` D17、`docs/01` 数据基线（701,552,622 / 14,627,092
与包 7.41 GB）、`docs/04` §10（库实测与包实测）、`GLOSSARY`（资源库与数据包两行）、`README`
（体积、发版分卷、工具用法）。

### 9 新增/改动的代码

- `tools/pack_build.py`：`--check` 增逐块 CRC + 数据区连续性（`scan_blocks`），新增 `--quick` 与
  `--checkpoint`；
- `tools/pack_split.py`（新）：分卷 / 清单 / 合并说明 / `--merge` / `--verify`（真合并比 sha256，
  单卷 > 2 GiB 在切片前拒）；
- `tools/pack_probe.py`（新）：抽样逐根对库 + 包上重扫 21%（只借 `scan_adjust` 的判据与因子向量化）；
- `tools/pack_resume_check.py`（新）：真进程、真杀、真续跑，与一次跑完逐字节比；
- 用例：`analysis/tests/test_pack_build.py`（深检 4 条）、`test_pack_split.py`（10 条）、
  `test_pack_probe.py`（6 条）；`gate.py --lane docs,fast` 绿（1816 passed）。

## 已知偏差

- **包 7.41 GB，不是估算的 7.5 GB**（差 1.3%）：根数 7.13 亿 × 实测 10.4 B/根。门槛仍按 7.5 GB 写
  （宁可多留），文档已改成实测值。
- **包内 3,789 票**（`stocks.json` 全量），不是库的 3,808：多出的 25 只（退市/基金/占位，
  如 `sz150008`、`sh999999`）不在 `stocks.json`，旧包同样是 3,789；库内分钟 3,808 只这个数没变。
- **冒烟包 11 票 → 10 票**：旧包打的时候小规模池名单多一只；现在按 `build_smoke` 现算的 10 只
  （`docs/04` §1.1、`GLOSSARY` 都写 10 只）。
- 扫描残差 439 根（停复牌 328 + 个股异常 111）**不为 0 是口径本身决定的**：停复牌按「包的日历
  下标差 ≠ 1」摘出来，个股异常是 `adr/0023` 已登记的库内脏点之外的残余；本票的断言是
  「相邻交易日且因子变化 = 0」，这一条是 0。
