---
description: 自动执行 编码 -> 静态检查/格式化 -> 双盲测试子代理 -> 缺陷修复 全闭环流水线
agent: build
---

请严格按项目双盲质量门禁闭环完成以下开发任务：

$ARGUMENTS

执行要求（全程自动推进，不要中途停下等待人工催促测试）：
1. **契约与实现**：确认或更新对应的 `.h` 头文件接口契约，在 `src/` 下完成实现（严禁读写 `tests/`）。
2. **源码门禁自收敛**：执行 `make check-src`（编译 + 自动格式化 + `clang-tidy` 零告警校验 + 格式终验），如有报错或告警立即修复并重跑，直至返回 0。
3. **自动唤起 `test` 子代理**：调用 `subagent` 工具（`agent: "test"`），向其说明目标模块、`.h` 头文件路径及接口契约要求，让其在盲盒条件下编写/更新测试、跑通 `make check-test`（`clang-tidy` + `clang-format` + `ruff`），并运行 `make test` 与 `make smoke` 后回传脱敏测试报告。启动子代理后结束当前回复等待后台结果自动唤醒。
4. **自动修复迭代**：收到 `<background-result>` 后，若存在失败用例，根据失败场景与断言期望修复 `src/` 实现（如属测试侧理解偏差则通过原 `sessionID` 追问 `test` 子代理修正），每次改完 `src/` 必须重新跑通 `make check-src`，再执行 `make test` / `make smoke`（或让 `test` 子代理复验），如此循环直至 `make check-src`、`make check-test`、`make test`、`make smoke` 全部通过后再向用户交付最终总结。
