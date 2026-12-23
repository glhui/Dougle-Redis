# Dougle-Redis — 代理工作指南

本项目是从零复刻 Redis 5.0.14 的学习型工程，由开发者主导、AI 辅助逐步实现。
参考源码在 `../redis-5.0.14.1-reference/`（只读，禁止修改），产品分析在 `docs/`。

## 硬性规则

1. **第三方依赖直接复用 `deps/`**（jemalloc-5.2.1、lua、hiredis、linenoise、geohash-int），
   一律不重新实现、不替换版本、不改 deps 内源码。`deps/jemalloc` 是指向 `jemalloc-5.2.1` 的软链接，勿删。
2. 自研代码只放在 `src/` 对应模块目录；测试只放在 `tests/`。
3. 不主动创建 README/文档类文件。
4. 每次改动后必须运行 `make` 验证编译；有单元测试时运行 `make test`。
5. 当前阶段从内存抽象开始：先 `memory/zmalloc`（libc 版），之后才接 jemalloc。
   未经开发者要求，不要提前实现后续模块。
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
  memory/       内存抽象：zmalloc.h + zmalloc_libc.c / zmalloc_jemalloc.c（当前阶段）
  ds/           底层数据结构：sds、adlist、dict、intset、ziplist、quicklist、skiplist
  types/        对象系统与类型命令：object、t_string、t_list、t_hash、t_set、t_zset
  net/          网络：anet、networking、客户端连接
  persistence/  持久化：rdb、aof
  replication/  复制/哨兵/集群（后期）
  util/         通用工具：crc64、sha1、lzf、随机数、字符串工具
tests/
  unit/         基础/单元测试（PyTest），命名 test_<模块>.py
  smoke/        核心冒烟测试（CTest/CMake），仅覆盖关键端到端路径
  integration/  集成测试（协议级/脚本）
deps/           复用 Redis 的第三方依赖（只读）
bin/            构建产物（dougle-server、test_*）
conf/           配置文件
docs/           设计笔记与技术分析
docker/         开发镜像 Dockerfile
```

## 构建与测试

```bash
make                  # 默认 MALLOC=libc，产物 bin/dougle-server（无 main 时构建测试共享库）
make MALLOC=jemalloc  # 自动构建 deps/jemalloc 并定义 USE_JEMALLOC
make check-src        # src/ 质量门禁：编译 + clang-format + clang-tidy 零告警 + 格式复验
make check-test       # tests/ 质量门禁：clang-format + clang-tidy + ruff 检查与格式复验
make test             # 运行基础/单元测试（PyTest，tests/unit，脱敏单行报错输出）
make smoke            # 运行核心冒烟测试（CTest/CMake，tests/smoke）
make clean            # 清理本项目；make distclean 连 deps 一起清
```

- 编译选项：gcc，`-std=c11 -Wall -W -O2 -g`，include 根为 `src/`。
- 头文件引用带模块前缀：`#include "memory/zmalloc.h"`、`#include "ds/sds.h"`。
- 分配器用源文件选型：`memory/zmalloc_libc.c` 与 `memory/zmalloc_jemalloc.c` 是同一接口的
  两份自包含实现（分别直调 malloc / je_malloc），Makefile 按 MALLOC 只编译其一，
  不注入任何分配器宏。两个后端文件须从 wildcard 中排除，再显式加入选中的那个。
- 切换 MALLOC 会自动清理旧 .o，不要手动混用两种分配器的目标文件。

### 测试策略与双盲自动闭环工作流

- **基础/单元测试：PyTest**（`tests/unit/`，`test_<模块>.py`）。用于模块级行为验证，
  可通过 `subprocess`/C 扩展/ffi 等方式调用 C 实现；Python 代码由 `ruff` 做 lint 与格式化。
- **核心冒烟测试：CTest/CMake**（`tests/smoke/`，`test_*.c`）。仅覆盖最小端到端关键路径，
  C 测试代码同样受 `.clang-format` 与 `.clang-tidy` 门禁约束。
- **双盲隔离原则**：
  - `.h` 头文件与本文件是 `build`（编码代理）与 `test`（测试子代理）唯一共享的接口契约。
  - `build` 严禁读取或修改 `tests/`；`test` 严禁读取 `src/*.c` 及外部参考实现 `.c`，且汇报时严禁粘贴测试源码。
- **自动编排闭环（`build` 代理默认强制执行，无需开发者手动切换或催促）**：
  1. **编码与源码门禁**：每次完成或修改 `src/` 代码后，`build` 必须运行 `make check-src`；若 `clang-tidy` 或编译报错，立即修复并重跑 `make check-src` 直至返回 `0`。
  2. **自动调起 `test` 子代理**：新实现模块、修改接口或需补充测试时，`build` 必须主动调用 `subagent` 工具（`agent: "test"`），传入目标 `.h` 头文件路径与契约要求，交给 `test` 在后台编写/更新测试、跑通 `make check-test`、执行 `make test` 与 `make smoke` 并回传脱敏报告。调用后结束当前轮次等待 `<background-result>` 自动唤醒。
  3. **失败自动迭代**：收到 `test` 回传的失败报告后，`build` 根据失败场景与期望行为修改 `src/`（若是测试对 `.h` 契约理解有误，则携带原 `sessionID` 继续调用 `test` 子代理修正测试）；每次修改 `src/` 后**必须再次跑通 `make check-src`**，再运行 `make test` / `make smoke`（或唤醒 `test` 子代理复验），循环直至 `check-src`、`check-test`、`test`、`smoke` 全部通过后才向开发者交付。

## 编码约定

- C11，4 空格缩进，命名与静态检查遵循根目录 `.clang-format` 与 `.clang-tidy`。
- zmalloc 接口对齐 Redis 5.0：zmalloc/zfree/zrealloc/zcalloc、
  zmalloc_used_memory 统计、OOM 时 abort 的 zmalloc_default_oom_handler。
  两份后端实现各自完整自包含，公共逻辑（统计/OOM）允许重复，不设中间 backend 抽象层。
- 新增模块时：源码放对应目录，`src/Makefile` 的 `MODULES` 已覆盖现有目录，无需改动即可参与编译。