---
description: 审核后分别启动 Build 和 Test，再串行验证
agent: flow
---

目标模块 `$1`。补充要求为「$2」。先执行 `python3 scripts/harness.py ready $1`，失败即停。
对同一份已审核契约，分别启动独立的 build 和 test 子会话。可并行。只传模块名、契约路径和对应阶段任务，不转发对话、源码或另一方结果。build 运行 make build-mod，test 只运行 make check-test，均指定 MOD=$1。
明确要求仅构建时只启动 build 后停止。测试已就绪且无需更新时复用。等待所需会话全部结束，阻塞就停止。检查 status 后按你的 Gate 规则串行验证。

测试失败时先让 test 子会话只凭契约、自己的测试和脱敏失败摘要核对 oracle 与断言，必要时补充 DIAG 信息。确定测试错误才修测试，确定实现违反契约才交 build。证据不足停止，契约歧义退回 Plan。
