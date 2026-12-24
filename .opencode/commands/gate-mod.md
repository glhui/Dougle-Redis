---
description: 串行验证，按脱敏结果分流，最多修复三轮
agent: flow
---

补充要求为「$2」。先执行 `python3 scripts/harness.py ready $1`，失败即停。确认没有并行编辑后，执行 `make gate-mod MOD=$1`，按你的 Gate 规则处理。不得将 SKIP 汇报为验证通过。
