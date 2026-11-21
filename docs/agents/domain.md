# Domain Docs

How the engineering skills should consume this repo's domain documentation when exploring the codebase.

## Before exploring, read these

- **`GLOSSARY.md`** at the repo root（单上下文；本仓库没有 `GLOSSARY-MAP.md`）。
- **`docs/adr/`**：读与你要动的区域相关的 ADR，编号从 `0001` 起，四位数字不复用。

这些文件现在都可能还不存在（仓库刚立项）。**不存在就走开，不要提示、不要建议先建**：
`/domain-modeling` 会在术语或决策真正被定下来的时候懒创建它们。

## File structure

Single-context repo：

```
/
├── GLOSSARY.md
├── docs/adr/
│   ├── 0001-<slug>.md
│   └── 0002-<slug>.md
└── <源码目录>
```

出现 `GLOSSARY-MAP.md` 才按多上下文处理（每个 context 一份 `GLOSSARY.md` + `docs/adr/`）。本仓库没有。

## Use the glossary's vocabulary

产出里命名一个领域概念时（票标题、重构提案、假设、测试名），用 `GLOSSARY.md` 里定义的那个词，
不要漂到它明确避开的同义词。

如果需要的概念还没进 glossary，那是一个信号：要么你在发明项目不用的语言（重想），
要么真的缺一个词（记下来，留给 `/domain-modeling`）。

## Flag ADR conflicts

产出与某条既有 ADR 冲突时，显式说出来，不要静默覆盖：

> _与 ADR-0007（事件溯源订单）冲突，但值得重开，因为……_
