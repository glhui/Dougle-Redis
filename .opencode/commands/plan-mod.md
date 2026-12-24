---
description: 写中文概览、契约和公开头文件，停在人工审核
agent: spec
---

为模块 `$1` 规划。补充要求为「$2」。只接受单个合法模块名作为首项。若只想听讲解，用 /learn-mod。

1. 读 `docs/learning/PROFILE.md`、`docs/learning/GLOSSARY.md`、登记项及已有契约、头文件和本模块笔记。按需查参考源码相关段落，不整篇加载产品分析。
2. 写 `docs/learning/modules/$1.md`。先用一屏中文说明用途、一个输入到结果的例子、需决定的行为，链接契约和头文件。列出 2～3 个可用 /learn-mod 展开的主题。除非点名，不预写长教程。保留已有选读并纠正过时内容。
3. 写 `specs/$1.md` 与公开 .h。用中文逐项列出可验证的行为，稳定编号如 MOD-01。每条只写一个条件和结果。覆盖返回值、边界、出错后的状态、Ownership 和明确的性能约束。不要指定私有实现。未知行为单独一行标 `[待确认]`，给出选项和建议，严禁自行认定。对齐笔记、契约与所有头文件。
4. 执行 `python3 scripts/harness.py plan-done $1`，新模块附加 `--category ds` 等实际目录。多个头文件或非默认实现路径用重复的 --header 或 --source 登记。不得手改 modules.json。
5. 只展示概览、变更和待决定项。若已无待确认项，告知用户审核后亲自在终端执行 `python3 scripts/harness.py approve $1`。停在这里。
