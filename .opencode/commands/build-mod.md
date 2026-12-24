---
description: 在独立会话按已审核契约实现 C 代码
agent: build
subagent: true
---

模块 `$1`。补充要求为「$2」。

1. 首先执行 `python3 scripts/harness.py ready $1`，失败立即停止。
2. 读取登记的规格与各公开头文件，只在目标模块的 .c 实现需求。修复时只额外使用本轮脱敏失败摘要。契约不明时报告编号并停回 Plan。
3. 执行 `make build-mod MOD=$1`。确认 build=DONE。仅汇报实现范围、检查结果和阻塞项，不启动 Test 或 Gate。
