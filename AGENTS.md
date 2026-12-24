# Dougle-Redis — 代理工作指南

本项目是从零复刻 Redis 5.0.14 的学习型工程，由开发者主导、AI 辅助逐步实现。
参考源码在 `../redis-5.0.14.1-reference/`（仅 `spec` 只读，`build` 与 `test` 禁读，严禁修改），产品分析在 `docs/`。

## 硬性规则

1. **第三方依赖直接复用 `deps/`**（jemalloc-5.2.1、lua、hiredis、linenoise、geohash-int），
   一律不重新实现、不替换版本、不改 deps 内源码。`deps/jemalloc` 是指向 `jemalloc-5.2.1` 的软链接，勿删。
2. 自研业务代码只放在 `src/` 对应模块目录；测试只放在 `tests/`；模块规格与状态机清单放在 `specs/`；Harness 编排门禁脚本在 `scripts/harness.py`。
3. 不主动创建额外 README/闲散说明类文档（`specs/`、`docs/learning/` 和 `build/reports/` 中的工作流产物除外）。
4. **Git 人工控盘边界**：严禁任何 Agent 或 Harness 自动执行 `git add`、`git commit`、`git push`、`git merge`、`git rebase`、`git checkout`、`git reset`、`git restore`、`git tag`、`git clean` 等 Git 写操作；提交、合并、打标与回滚完全由开发者手动完成。
5. 未经开发者或当前任务要求，不要提前实现后续模块。
6. **除非非常有必要，否则不写注释**。以下注释一律不写：
   遗留未做完的问题 / TODO、当前欠下的技术债说明、局部修改的说明、
   参数或变量名字的解释。只有不读注释就无法理解意图的地方
   （非直观的算法、隐含契约、易错点）才允许写注释，中文或英文均可。
7. **除符号导出外，不使用宏**。禁止用宏实现函数式宏、常量宏、宏展开生成代码；
   常规代码一律用函数、`enum` / `const`、`static inline` 替代。
   仅允许的例外：符号导出/可见性控制、头文件 include guard。

## 目录结构

```
src/
  core/         服务器核心：入口 main、server 结构、配置、事件循环(ae)、命令表
  memory/       内存抽象：zmalloc.h + zmalloc_libc.c / zmalloc_jemalloc.c
  ds/           底层数据结构：sds、adlist、dict、intset、ziplist、quicklist、skiplist
  types/        对象系统与类型命令：object、t_string、t_list、t_hash、t_set、t_zset
  net/          网络：anet、networking、客户端连接
  persistence/  持久化：rdb、aof
  replication/  复制/哨兵/集群（后期）
  util/         通用工具：crc64、sha1、lzf、随机数、字符串工具
specs/
  modules.json  模块阶段状态机清单（plan / test / build / verify）
  <mod>.md      Build 和 Test 共享的行为契约，按编号逐条描述
tests/
  unit/         基础/单元测试（PyTest），命名 test_<模块>.py
  smoke/        核心冒烟测试（CTest/C），仅覆盖关键端到端路径
  integration/  集成测试（协议级/脚本）
scripts/
  harness.py    确定性 Harness 编排、构建/测试解耦门禁与脱敏报告生成器
build/
  reports/      Harness 输出的脱敏门禁报告 build/reports/<mod>.md
  sanitize/     隔离的 ASan + UBSan 构建与测试产物目录
deps/           复用 Redis 的第三方依赖（只读）
bin/            构建产物（dougle-server、smoke_*）
conf/           配置文件
docs/learning/  PROFILE.md、GLOSSARY.md 和 modules/<mod>.md 中文学习笔记
docker/         开发镜像 Dockerfile
```

## 构建与 Harness 门禁命令

```bash
make                          # 默认 MALLOC=libc，仅编译 src/（无 main 时构建 build/libdougle_test.so）
make MALLOC=jemalloc          # 自动构建 deps/jemalloc 并切换分配器
make check-src                # 纯 src/ 质量门禁：编译 + clang-format + clang-tidy + 格式复验
make build-mod MOD=<mod>      # Build 阶段独立门禁：编译检查 src/ 并更新 specs/modules.json（不依赖测试）
make check-test [MOD=<mod>]   # Test 阶段纯静态门禁：tests/** 的 clang-format + clang-tidy + ruff（不触发 src/ 编译）
make test-mod MOD=<mod>       # 纯测试运行：仅当 libdougle_test.so 已存在时运行，不隐式编译 src/，允许 RED 状态
make gate-mod MOD=<mod>       # Verify 统一门禁：构建 + 测试(无测试记 SKIP) + ASan/UBSan + 生成脱敏报告 build/reports/<mod>.md
make harness-status           # 查看模块状态机与只读 Git 摘要

```

- 编译选项：gcc，`-std=c11 -Wall -W -O2 -g`，include 根为 `src/`。
- 头文件引用带模块前缀：`#include "memory/zmalloc.h"`、`#include "ds/sds.h"`。
- 分配器用源文件选型：`memory/zmalloc_libc.c` 与 `memory/zmalloc_jemalloc.c` 是同一接口的两份自包含实现，切换 `MALLOC` 会自动清理常规与 `sanitize` 旧目标文件。

## 项目工作流

所有对人说明都用中文讲动作和结果。保留标准英文技术术语，代码名用行内代码。一个段落只讲一件事。简报先说做了什么、是否通过、还需人决定什么。不要把多个函数和异常情况挤进一行。只加载当前任务所需文件。

### 设计与学习

- `/plan-mod <mod> [需求]` 使用 `spec` 角色。内置 `plan` 只做对话规划。先读 `docs/learning/PROFILE.md`、`GLOSSARY.md` 和对应命令。写中文概览、可验证的 `specs/<mod>.md`、公开头文件。契约一条行为一个稳定编号。待决定的行为单列 `[待确认]`。禁止看测试或写实现。
- `/learn-mod <mod> [问题]` 使用 `tutor`。不带问题只看一屏概览。带问题只补该主题的折叠段。只写 `docs/learning/modules/<mod>.md`。实现讲解须用户点名，且有有效的 PASS。学习材料不产生契约。PROFILE 与 GLOSSARY 由开发者维护。
- 契约登记用 `python3 scripts/harness.py plan-done <mod>`。新模块带 `--category <dir>`。非默认路径通过重复的 `--header`、`--source` 指定。登记后停下，开发者解决待确认项、核对规格和头文件，亲自在项目终端执行 `python3 scripts/harness.py approve <mod>`。所有 Agent 禁止代为批准或直接编辑 modules.json。
- `ready <mod>` 校验规格和全部登记头文件的内容。审核列 `LEGACY` 表示旧记录尚无审核版本，已有模块无需重写，核对后首次批准即可。`REVIEW` 是待审核，`CHANGED` 是审核后有变化，`MISSING` 是文件缺失。只有 `OK` 可进入自动开发。历史 PASS 不代替审核。单独补学习笔记不影响审核。

### 独立实现与验证

- 先执行 `python3 scripts/harness.py ready <mod>`。失败立即停止。以登记的规格、公开 .h 和本文件为准。Build 与 Test 不读笔记、参考源码或彼此的工作。不同角色使用新会话，禁止把旧会话内容转发给子会话。
- `/build-mod <mod>` 只写本模块 `src/` 下的 .c，运行 `make build-mod MOD=<mod>`，确认 build=DONE。允许单独构建。修复时只参考本轮脱敏报告，不直接运行测试。
- `/test-mod <mod>` 只写 `tests/`。动态库优先使用 DOUGLE_TEST_LIB，回退到 build/libdougle_test.so。只运行 `make check-test MOD=<mod>`。READY 表示静态检查通过，尚未证明功能正确。只反馈契约覆盖、缺口与检查状态，不输出测试源码或日志。
- `/dev <mod>` 由 `flow` 分派独立 Build 和 Test，复用合格测试，等待写入结束再串行 Gate。`/gate-mod <mod>` 单独验证。PASS 才算通过，SKIP 只说明未验证。根据脱敏报告区分实现、测试、需求和环境问题。契约不清退回 Plan，不改断言迎合实现。连续无进展就停，默认最多修复三轮。
- 验证通过后可按需用 `/learn-mod <mod> 源码 <函数>` 复盘。只给只读 Git 摘要，手动提交。

### 命令行

```bash
python3 scripts/harness.py run <mod> --stages plan
# 人工核对后由开发者本人运行 approve
python3 scripts/harness.py run <mod> --stages build,test,verify
python3 scripts/harness.py run <mod> --stages build,verify  # 复用现有测试
```

含 plan 的调用只规划。后续 CLI 按 Build、Test、Verify 顺序在独立会话执行所选阶段。测试静态错误交 Test，实现偏差由 Build 对照契约判断，无法确定时留给人核对。

## 编码约定

- C11，4 空格缩进，命名与静态检查遵循根目录 `.clang-format` 与 `.clang-tidy`。
- zmalloc 接口对齐 Redis 5.0：zmalloc/zfree/zrealloc/zcalloc、
  zmalloc_used_memory 统计、OOM 时 abort 的 zmalloc_default_oom_handler。
  两份后端实现各自完整自包含，公共逻辑（统计/OOM）允许重复，不设中间 backend 抽象层。
- 新增模块时：源码放对应目录，`src/Makefile` 的 `MODULES` 已覆盖现有目录，无需改动编译扫描逻辑即可参与编译。
