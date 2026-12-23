# Redis 5.0.14.1（Windows 原生移植版）产品技术分析

> 面向产品经理的"产品能力盘点"。目标读者后续将用低能力模型（如 Qwen2.5-4B）参照本分析自研一个 Redis-like 系统，因此本文刻意把"产品对外承诺了什么能力"与"内部用什么技术实现"分层呈现，并对每条结论标注可复核的证据（源码 `文件:行号` 或实测命令输出）。
>
> **目的界定（重要）**：本项目**不是为了创新或超越 Redis**，而是为了**说明一件事——在合理的设计下，一个更小的模型也能写出相当不错的代码**。因此本文的落脚点是"忠实复刻 + 良好工程设计"，而非"差异化/增强"。凡涉及自研建议，均以"对齐参考实现的能力、用更清晰的结构降低小模型的实现难度"为准绳；超出 5.0 对标范围的特性（如 6.0+ 的 ACL/TLS/RESP3）默认不在复刻目标内。

---

## 0. 文档信息与方法论

| 项 | 内容 |
|---|---|
| 分析对象 | Redis 5.0.14.1，Windows 原生移植版（tporadowski/redis，`win-5.0` 分支） |
| 源码位置 | `E:\dog-make-code\Dougle-Redis\redis-5.0.14.1\` |
| 二进制位置 | `E:\dog-make-code\Dougle-Redis\redis-5.0.14.1-bin\` |
| 源码 commit | `ec77f72dce220609b67adfed67f7a58946747b56`（tag `v5.0.14.1`，`src/release.h`） |
| 版本号证据 | `src/version.h`：`#define REDIS_VERSION "5.0.14.1"` |
| 许可 | BSD-3-Clause（`COPYING`、`license.txt`） |
| 实测环境 | Windows 10/11 x64，`redis-server.exe` 实际启动并通过 `redis-cli` 验证 |

**取证原则（按用户要求）**

1. **以源码为准**：结论尽量定位到 `文件:行号`。注释仅作旁证，不作为唯一依据（假定注释可能有误）。
2. **以运行时为准**：能用命令实测的（命令数、默认配置、事件模型名称等）一律实测，与源码交叉验证。
3. **不依赖博客**：全文不引用外部博客/教程；平台与版本判断来自构建脚本、条件编译宏和实际二进制行为。
4. **区分"事实/推断"**：直接证据标 `[源码]`/`[实测]`；由证据合理推导的标 `[推断]`。

**版本边界提醒**：本对象是 **5.0** 系列。它**没有** ACL 用户体系、**没有** TLS 原生加密、**没有** RESP3/`HELLO` 协议（这些是 6.0+ 才引入）。源码 grep `ACL`/`tls`/`HELLO` 在命令表与协议层均无对应实现，下文会明确标注，避免把高版本特性误记到本产品上。

---

## 1. 产品定位与运行形态

**一句话定位**：一个基于内存、单线程事件驱动、支持多种数据结构与持久化的键值数据库/缓存/消息中间件，对外以 TCP + RESP 文本协议提供命令式接口。

**交付形态（一个源码树产出多个可执行体）** `[源码] src/Makefile:175,218-231`：

| 可执行体 | 角色 | 生成方式 |
|---|---|---|
| `redis-server` | 数据库服务端（也兼作 Sentinel/Cluster 节点） | 主程序，唯一真正编译出的服务端二进制 |
| `redis-sentinel` | 高可用监控/故障转移 | **复制**自 `redis-server`（`Makefile:222-223`），运行时按名字或 `--sentinel` 进入哨兵模式 |
| `redis-cli` | 命令行客户端 + 运维工具 | 独立编译 |
| `redis-benchmark` | 压测工具 | 独立编译 |
| `redis-check-rdb` | RDB 快照文件校验 | **复制**自 `redis-server`（`Makefile:226-227`），运行时按名字进入校验模式 |
| `redis-check-aof` | AOF 日志文件校验/修复 | **复制**自 `redis-server`（`Makefile:230-231`），运行时按名字进入校验模式 |

**澄清：这里没有任何"编译参数"，全部是运行时切换。** `redis-sentinel`、`redis-check-rdb`、`redis-check-aof` 与 `redis-server` 是**同一个二进制**——Makefile 只是把已编译好的 `redis-server` 用 `install`/`cp` 复制成别的名字（安装时哨兵甚至用符号链接 `ln -sf`，`Makefile:312`），并未为它们单独编译。模式在 `main()` 里靠**启动时的程序名或参数**判定：

- 哨兵：`checkForSentinelMode()`——程序名 `argv[0]` 含 `"redis-sentinel"`，**或**命令行带 `--sentinel`，二者任一即进入哨兵模式 `[源码] src/server.c:4160-4166,4387`。因此 `redis-server sentinel.conf --sentinel` 与 `redis-sentinel sentinel.conf` 完全等价。
- 校验工具：`argv[0]` 含 `"redis-check-rdb"`/`"redis-check-aof"` 时，分别转去执行 `redis_check_rdb_main`/`redis_check_aof_main` `[源码] src/server.c:4409-4418`。

> 既然 `--sentinel` 就能切换，为什么还要一个单独的 `redis-sentinel` 名字？纯粹是**便利与约定**：名字自解释、命令更短、便于脚本/服务按名调用，并非技术必需。你的直觉对——完全可以只用 `redis-server --sentinel`，不需要那个单独的可执行体。

**各工具的用途与"为什么需要"**：

| 工具 | 做什么 | 为什么需要 |
|---|---|---|
| `redis-cli` | 交互式客户端 + 运维工具（`KEYS`/`SCAN` 查键、`--bigkeys`/`--latency` 等） | 人/脚本访问与巡检数据库的入口 |
| `redis-benchmark` | 模拟**大量并发客户端**（`-c` 默认 50）持续发请求（`-n` 默认 100000，可 `-P` 管道），测吞吐与延迟 | 量化性能；不是"一次访问"，而是并发压测 `[源码] src/redis-benchmark.c:650-690` |
| `redis-check-rdb` | 以校验模式逐键读取 RDB 快照（`dump.rdb`），检查结构/校验和，统计键数/过期数并报错 | RDB 是二进制文件，可能因写盘中断/磁盘错误/传输损坏；恢复或复制前先确认它完整可读。服务端加载出错时也复用这段校验代码 `[源码] src/redis-check-rdb.c`（`rdbCheckMode`）；`src/server.c:4406-4408` |
| `redis-check-aof` | 逐条解析 AOF 日志（`appendonly.aof`），定位最后一个有效位置；`--fix` 用 `ftruncate` 截掉损坏尾部 | AOF 持续追加，崩溃/断电/磁盘满可能在尾部留下半条命令导致无法加载；`--fix` 截断坏尾、保留之前所有有效命令，把数据损失降到最低 `[源码] src/redis-check-aof.c:167,222,234,246` |

> 一句话区分两个校验工具：**RDB 校验只"诊断报告"（不修复）；AOF 校验可"诊断 + `--fix` 修复"（截断坏尾）。** 两者都是同一 `redis-server` 二进制按名字切换出的工具模式。

**Windows 版额外形态**：可注册为 **Windows 服务**（SCM 托管），见 §4.3。

---

## 2. 开发语言（不是开发工具）

| 维度 | 结论 | 证据 |
|---|---|---|
| 主体语言 | **C（C99）** | `[源码] src/Makefile:23` `STD=-std=c99 -pedantic -DREDIS_STATIC=''` |
| Windows 移植层 | **C + C++ 混编** | `src/Win32_Interop/` 含 10 个 `.cpp` + 12 个 `.c`（如 `Win32_QFork.cpp`、`Win32_service.cpp`、`Win32_PThread.c`） |
| 内嵌脚本语言 | **Lua 5.1**（服务端内嵌解释器，供用户写脚本） | `deps/lua/`；`src/scripting.c` |
| 测试语言 | **Tcl**（测试套件）+ 少量 C（测试模块） | `tests/` 103 个 `.tcl`（约 2.1 万行）；`tests/modules/*.c` |
| 构建描述 | GNU Make（POSIX）；MSBuild/`.vcxproj`（Windows） | `src/Makefile`；`msvs/*.vcxproj` |

**代码规模（实测统计）** `[实测]`：

- `src/` 顶层：77 个 `.c` + 47 个 `.h`，约 **9.5 万行** C/H。
- `src/Win32_Interop/`：约 **1.1 万行**（C/C++ 混编）。
- `deps/`：约 **9.3 万行**（含 jemalloc/Lua/hiredis 等第三方）。

> 产品视角：核心是纯 C 项目，无 C++ 主体、无托管运行时（不依赖 JVM/.NET/Python）。Windows 移植层是唯一的 C++ 区域，用于调用 Win32 API。这意味着自研复刻时，主语言选 C（或任何能直接操作内存与 socket 的语言）即可对齐其能力模型；Lua 是"产品对外暴露的扩展能力"，不是实现语言。

---

## 3. 技术栈

### 3.1 第三方依赖（`deps/`，随源码内置 vendoring）

| 依赖 | 版本 | 作用 | 证据 |
|---|---|---|---|
| jemalloc | 5.2.1 | 内存分配器（Linux 默认；Windows 为定制移植） | `deps/jemalloc-5.2.1/`；`src/Makefile` MALLOC 逻辑 |
| Lua | 5.1 | 内嵌脚本引擎 | `deps/lua/`；`src/scripting.c` |
| hiredis | 0.13.3 | C 客户端协议库（被 cli/benchmark 复用） | `deps/hiredis/` |
| linenoise | — | 交互式命令行编辑（cli REPL） | `deps/linenoise/` |
| geohash-int | — | GEO 命令的地理哈希编码 | `deps/geohash-int/` |

**分配器选择规则** `[源码] src/Makefile`：默认 `MALLOC=libc`；Linux 上自动选 jemalloc（armv6l/armv7l 除外）；可 `make MALLOC=libc/jemalloc/tcmalloc` 覆盖。Windows 走 msvs 工程内的定制 jemalloc。

> 产品视角：依赖极少且全部内置源码，无外部运行时/服务依赖，部署即"一个 exe + 一个 conf"。这是其"易分发"产品特性的技术根因。

> **本项目决定（依赖策略）**：自研复刻时**直接复用这些现有依赖，不重新实现**。即 jemalloc/Lua/hiredis/linenoise/geohash-int 原样拿来用（它们已在 `deps/` 内置源码），把精力集中在 Redis 自身的核心逻辑上。这符合"验证小模型能写好代码"的目的——不把难度浪费在重造成熟轮子上。

### 3.2 内部核心数据结构与算法（自研，非第三方）

这些是产品"支持哪些数据类型/能力"的底层支撑，全部在 `src/` 内实现：

| 结构/算法 | 文件 | 支撑的产品能力 |
|---|---|---|
| SDS 动态字符串 | `sds.c/.h` | 所有字符串/键的安全存储（二进制安全、O(1) 长度） |
| dict 双哈希表 + 渐进式 rehash | `dict.c/.h` | 键空间、Hash、Set 的主存储 |
| adlist 双向链表 | `adlist.c/.h` | 早期 List、客户端链表等 |
| ziplist 压缩列表 | `ziplist.c/.h` | 小 Hash/Zset/List 的紧凑编码 |
| zipmap | `zipmap.c/.h` | 旧版小 Hash 编码（兼容） |
| quicklist | `quicklist.c/.h` | List 的主实现（ziplist 节点链表） |
| intset 整数集合 | `intset.c/.h` | 纯整数小 Set 的紧凑编码 |
| skiplist 跳表（最大 64 层） | `t_zset.c`；`server.h:365` `ZSKIPLIST_MAXLEVEL 64` | Zset 范围查询/排名 |
| rax 基数树 | `rax.c/.h` | Stream 消费者组、Cluster 槽映射等 |
| listpack | `listpack.c/.h` | 紧凑编码（Stream 等） |
| HyperLogLog | `hyperloglog.c` | 基数估算（PFADD/PFCOUNT/PFMERGE） |
| GeoHash | `geo.c` + `deps/geohash-int` | GEO 系列命令 |
| LZF 压缩 | `lzf_c.c/lzf_d.c` | RDB 字符串压缩 |

**编码转换阈值（产品"小对象省内存"策略）** `[源码] src/server.h:375-388`：Hash ziplist 512 项/64 字节；Set intset 512 项；Zset ziplist 128 项/64 字节；Stream 节点 4096 项/100 字节；List ziplist size `-2`（按大小）；HLL sparse 3000 字节。

**过期与淘汰** `[源码]`：LRU 24 位时钟（`server.h:625` `LRU_BITS 24`）、LFU（`LFU_INIT_VAL 5`）、主动过期每轮采样 20 键（`ACTIVE_EXPIRE_CYCLE_LOOKUPS_PER_LOOP 20`）；默认淘汰策略 `noeviction`（`server.h:413`）。

### 3.3 并发与事件模型（产品性能特征的核心）

> 本节从零讲起，配类比与真实代码例子。核心要回答：一个程序怎么同时伺候上万个客户端？"ae 抽象""后端"到底指什么？

**第一步：先理解要解决的问题。** 一台 Redis 要同时服务成千上万个客户端连接。最朴素的做法是"每来一个连接就开一个线程去伺候"，但线程一多，CPU 忙着在线程间切换、共享数据还得加锁，反而慢。Redis 选了另一条路：**单线程 + 事件驱动**。

**第二步：什么叫"事件驱动 / 事件循环"？** 想象**只有一个服务员**（这就是"单线程"），却要照看很多张桌子。关键不是"多雇几个服务员"，而是**这一个服务员用什么方法照看多桌**：他不傻站在一张桌旁等客人点菜（那叫"阻塞"），而是不停巡视——**哪桌举手了（=发生了一个"事件"）就去处理哪桌，处理完立刻看下一桌**。这个"巡视 → 处理举手的桌子 → 再巡视"的无限循环，就是"事件循环"。在 Redis 里，"桌子"=一个客户端连接（socket），"举手"=这个 socket 上"有数据可读了"或"可以写数据了"。**"复用"指的是"一个服务员高效照看多桌的方法"，不是多个服务员并行。**

**澄清一个关键疑问：Redis 只监听一个 6379 端口，怎么会有成千上万个 socket？** 这里要区分两种 socket：

- **监听 socket（listening socket）：只有 1 个**，绑定在 6379 上，专职"在门口迎宾"，等待新连接敲门，本身不处理具体命令。
- **已连接 socket（connected socket）：每来一个客户端就新增 1 个**。客户端 connect 到 6379 时，监听 socket 变"可读"，Redis 调 `accept()` **从监听 socket 上"接生"出一个全新的已连接 socket（新的 fd）**，专门伺候这个客户端；监听 socket 自己仍留在 6379 继续迎宾。
- 这么多已连接 socket 不都"连着 6379"吗，怎么区分？靠 **TCP 四元组** `{客户端IP, 客户端端口, 服务端IP, 服务端端口=6379}`。服务端端口都是 6379，但每个客户端的 IP+端口不同，所以每条连接唯一、各对应一个独立的已连接 socket。
- 所以**不是"把多个 socket 绑到同一端口"那种复用**，而是标准 TCP 模型：**1 个监听 socket 不断 accept 出 N 个已连接 socket**。"多路复用"复用的是**一个线程对这 N 个 socket 的监听**（靠 epoll 一次看住所有 fd），而非端口绑定。
- 源码：`acceptTcpHandler`（`networking.c:752`）→ `anetTcpAccept`（`networking.c:760`、`anet.c:650`）返回新 fd → `acceptCommonHandler`（`networking.c:676`）→ `createClient(fd)`（`networking.c:98`）为这个新 fd 建一个客户端。

> 类比修正：门口只有**一个迎宾台**（监听 socket，6379），客人来了被引到**各自的餐桌**（已连接 socket，每人一张）；**一个服务员**（单线程）靠**呼叫铃**（epoll）照看所有餐桌。桌子可以有很多张，迎宾台和服务员都只有一个。

**第三步：什么叫"I/O 多路复用"？为什么需要它？** 服务员怎么知道哪桌举手了？难道一桌桌挨个问（轮询）？太慢。**多路复用就是一套"呼叫铃系统"**：把所有桌子一次性登记进去，哪桌有事铃就响，一次能高效监听成百上千个 socket，而不必逐个询问。这套"高效监听大量 socket"的机制，由操作系统提供，名字就是 epoll / kqueue / select / IOCP。

**第四步："事件层抽象为 ae，按平台选最优后端"——"后端"是什么？**

- 不同操作系统的"呼叫铃系统"不一样：Linux 用 **epoll**，macOS/BSD 用 **kqueue**，Solaris 用 **evport**，Windows 用 **IOCP**，还有一个哪都能用但效率一般的保底 **select**。
- **"后端"（backend）= 真正在底层干"监听"活的那套操作系统机制**。
- **"ae 抽象层" = Redis 自己封装的一套统一接口**（`ae.h`），把各家不同的"铃系统"包成同一组按钮。上层代码只按 ae 的统一接口写，完全不用管底下到底是 epoll 还是 IOCP。
- 类比：**ae 是"万能遥控器"，后端是不同品牌电视的接收器**；你按同一个"音量+"键，遥控器负责翻译成各品牌电视懂的信号。
- **设计知识**：这是典型的"外观 + 策略"设计——把**会变的部分**（各 OS 的机制）隔离进可替换的实现文件，把**稳定的部分**（上层事件处理逻辑）保持不变。换平台只需换后端实现，核心代码一行不动。
- 源码：`ae.c:59-71` 用条件编译按平台挑选后端，对应 5 个实现文件 `ae_epoll.c / ae_kqueue.c / ae_evport.c / ae_select.c / ae_wsiocp.c`；Windows 后端 `aeApiName()` 返回 `"WinSock_IOCP"`（`ae_wsiocp.c:316-317`）。

**第五步：ae 的统一接口长什么样（真实编码例子）。** 核心 API 就几个（`ae.h`）：

```c
// 1) 创建一个事件循环（最多监听 10240 个 fd）
aeEventLoop *loop = aeCreateEventLoop(10240);

// 2) 把"监听 socket"登记进呼叫铃系统：
//    一旦它"可读"(AE_READABLE=1，意味着有新连接进来)，就调用 acceptTcpHandler
aeCreateFileEvent(loop, listenfd, AE_READABLE, acceptTcpHandler, NULL);

// 3) 进入"巡视→处理→再巡视"的无限循环
aeMain(loop);
```

这不是杜撰——Redis 真就是这么写的：`server.c:2232-2233` 用 `aeCreateFileEvent(server.el, server.ipfd[j], AE_READABLE, acceptTcpHandler, NULL)` 注册监听 socket；`server.c:4564` 用 `aeMain(server.el)` 启动循环。一次连接的完整旅程：

```
新客户端 connect → listenfd 变"可读" → ae 触发 acceptTcpHandler
  → accept() 拿到 clientfd → 再 aeCreateFileEvent(clientfd, AE_READABLE, readQueryFromClient)（真实代码 networking.c:1273）
  → 客户端发来 SET 命令 → clientfd 变"可读" → readQueryFromClient 读取并执行命令 → 写回 +OK
```

`AE_READABLE=1`（可读）、`AE_WRITABLE=2`（可写）定义在 `ae.h:42-43`。所谓"注册一个文件事件"，就是"给这张桌子装个铃，并约定铃响时叫哪个回调函数来处理"——**事件真的发生时，回调才被触发**。两者区别（这正是你问的"是不是我们要给别人发信息"）：

- **AE_READABLE（可读）= "有东西进来，可以收"**。对已连接 socket：客户端发来了命令，接收缓冲里有数据可读 → 触发 `readQueryFromClient` 读取并执行；对监听 socket：有新连接敲门 → 触发 `acceptTcpHandler` 去 accept。**这是"别人发给我们"。**
- **AE_WRITABLE（可写）= "可以往外发了"**。socket 发送缓冲有空位，能把回复写出去 → 触发 `sendReplyToClient` 把积压的回复发给客户端。**这才是"我们发给别人"。**
- **关键细节：READABLE 几乎总是注册着**（要随时收命令，`networking.c:1273`）；**WRITABLE 不是常态注册**——socket 发送缓冲通常都有空位，Redis 平时直接写回复即可；只有当回复太多/太大、一次写不完（缓冲满了、再写会阻塞）时，才**临时**注册 WRITABLE 事件（`networking.c:1158-1159,1216-1217`），等缓冲腾出空位、ae 通知"可写了"再继续发；发完就删掉 WRITABLE 事件（`networking.c:1266`）。
- 一句话：**READABLE 管"收命令"，WRITABLE 管"发回复"；前者常开，后者只在"回复发不动"时才临时开启。**

**补充：这两个标志描述的就是"那个客户连接 fd 的状态"，而且会"既可读又可写"。**

- 是的，READABLE/WRITABLE 是**针对某一个 fd（代表那条客户端连接的 socket）的就绪状态标志**，不是全局的、也不指别的。它有双重身份：注册时 mask 表示"我关心这个 fd 的哪些事件"（`fe->mask |= mask`）；触发时 mask 表示"OS 报告这个 fd 现在哪些事件就绪了"（`aeFiredEvent {fd, mask}`）。
- **会同时成立。** 二者是**位掩码**（READABLE=1、WRITABLE=2），彼此独立：可读看"接收缓冲有没有数据"，可写看"发送缓冲有没有空位"。一个连接完全可以同时"有客户端命令待读 + 有缓冲空位可写回复"，于是 mask = READABLE|WRITABLE = **3**。
- ae 为每个 fd 存了**两个独立回调指针** `rfileProc`（读）与 `wfileProc`（写）（`ae.h:70-76`）；注册 READABLE 设读回调、注册 WRITABLE 设写回调，互不覆盖（`ae.c:161-163`）。所以同一 fd 能同时挂 `readQueryFromClient` 和 `sendReplyToClient`。
- 触发时（`ae.c:471-490`）：epoll 一次就能对同一 fd 报"可读+可写"，ae **默认先调读回调、再调写回调**——意图是"先执行刚读到的命令，紧接着就能写回复，省一轮循环"（`ae.c:452-456`）。另有 `AE_BARRIER=4` 标志可反转成"先写后读"，用于"先 fsync 落盘再回复客户端"的场景（`ae.c:463`）。
- 严谨细节：ae 用 `fe->mask & mask & AE_READABLE` 判断——**只有"你注册了"且"OS 报告就绪"的事件才会被处理**，二者缺一不可。
- 落到 Redis 实际：READABLE 常驻、WRITABLE 仅在回复积压时临时注册；当某客户端既有积压回复又发来新命令，两事件同时就绪，ae 就先 `readQueryFromClient` 再 `sendReplyToClient`。

**第六步：为什么"单线程"反而快？（设计权衡）**

- Redis 的命令都在**内存**里操作，极快（纳秒~微秒级），真正的瓶颈是网络 I/O 而非 CPU 计算。
- 单线程串行执行 → **不需要锁** → 没有锁竞争、死锁、线程上下文切换的开销。
- 每条命令**天然原子**（执行期间不会被别的命令打断），这是 Redis 语义的基石。
- 代价：一条慢命令（如 `KEYS *` 扫全库）会**阻塞所有客户端**。所以生产环境慎用慢命令——这也是"单线程"必须正视的天花板。

**第七步：那"多线程"在哪？——bio 后台线程。** "单线程"特指**执行命令**的那个线程。另有 **3 个后台线程（bio）只干"可能耗时的慢活"、绝不执行命令**（`bio.h:39-42`）。逐个说清它们干什么、为什么不能放主线程：

- **① BIO_CLOSE_FILE（后台关文件）**：关闭某些"`close()` 可能阻塞"的文件描述符。本版本的典型调用点是 **AOF 重写完成后，关闭被替换下来的旧 AOF 文件**（`aof.c:1936`）。为什么放后台：关闭一个大文件、或某些带特殊标志的 fd 时，`close()` 可能触发磁盘 I/O 而阻塞几十毫秒；丢给后台线程，主线程不被卡。
- **② BIO_AOF_FSYNC（AOF 刷盘）**：先补一个细节——Redis 把写命令 `write()` 进 AOF 文件时，数据其实只到了**操作系统的页缓存（内存）**，还没真正落盘；`fsync()` 才是"强制把缓存刷到物理磁盘"的动作，保证断电不丢。`appendfsync everysec`（默认）就是**每秒由后台线程做一次 fsync**（`aof.c:228-229` `aof_background_fsync` → bio 任务）。为什么放后台：fsync 是实打实的磁盘 I/O，可能耗时几十毫秒，若在主线程做会卡住所有客户端；后台刷盘，主线程继续服务。（另两档：`always`=每条命令都 fsync，最安全但最慢；`no`=交给 OS 决定何时刷，最快但可能丢数据。）
- **③ BIO_LAZY_FREE（惰性释放大对象）**：删除一个**巨大**的键（比如含几百万元素的 Set/Zset）时，释放它占的内存可能要几百毫秒，若在主线程序同步释放，所有客户端都得等。Redis 的做法：主线程只把这个键从键空间"摘掉"（O(1)，瞬间完成），把"真正释放内存"的重活丢给后台线程慢慢做。用户侧对应命令 **`UNLINK`**（异步版 `DEL`，`server.c:148`）、**`FLUSHALL/FLUSHDB ASYNC`**（`db.c:432-447`）；还有配置 `lazyfree-lazy-expire/eviction/server-del`（`config.c:492-500`）让过期/淘汰/内部删除也走异步释放。是否值得异步，由 `lazyfreeGetFreeEffort()` 估算释放成本决定（`lazyfree.c:35,105,126`）。

**设计知识**：把"快路径"（命令执行，必须串行、低延迟）与"慢路径"（关文件/刷盘/释放大内存，可能阻塞）分离——主线程只做快路径，慢路径外包给 bio 后台线程。这样既保住"命令串行原子"的语义，又不让慢活拖累全局。注意 bio 线程**不执行任何命令、不碰键空间逻辑**，只做"释放/刷盘/关文件"这类纯体力活，所以不必和主线程抢锁，也不破坏单线程语义。

**实测验证** `[实测]`：`INFO server` 输出 `multiplexing_api:WinSock_IOCP`（Windows 选中的后端）、`atomicvar_api:pthread-mutex`，与源码一致。

> 产品视角 / 自研启示：对外承诺的"高吞吐低延迟"来自单线程 + 多路复用 + 内存操作；"命令原子性"来自串行执行。复刻时**必须保留"命令串行执行"这一约束**，而不是简单多线程化。事件循环可直接借鉴 ae 的抽象（一个统一接口 + 可替换后端）；第一阶段在 Linux 上用 epoll 或 select 即可，不必一上来就碰 Windows 的 IOCP。

### 3.4 持久化与复制（产品可靠性能力）

| 能力 | 一句话 | 证据 |
|---|---|---|
| RDB 快照 | 定时把全库数据"拍快照"存成二进制文件 | `src/rdb.c`；`rdb.h:41` `RDB_VERSION 9` |
| AOF 日志 | 把每条写命令"记账"追加到日志文件 | `src/aof.c`；`server.h:372` 默认 `appendfsync everysec` |
| 主从复制 | 让从库实时拷贝主库数据（冗余 + 读扩展） | `src/replication.c`；PSYNC2 |
| Cluster 分片 | 把数据摊到多台机器（写容量/吞吐水平扩展） | `src/cluster.c`；`cluster.h:8` `CLUSTER_SLOTS 16384` |
| Sentinel 高可用 | 主库挂了自动把从库扶正为新主 | `src/sentinel.c` |

**RDB / AOF 何时触发**（这两者§1 已讲过原理，这里补触发条件）`[源码] src/server.c:1715-1717`：默认 `save 3600 1 / 300 100 / 60 10000`，意思是"3600 秒内至少 1 个键被改 / 300 秒内至少 100 个 / 60 秒内至少 10000 个"就自动拍一次 RDB 快照。AOF 则默认每秒刷盘一次（everysec）。

下面把三个"看不懂术语"的能力逐个讲明白：**什么场景需要它、它具体做什么**。

#### 主从复制与 PSYNC2

**什么场景需要？** 一台 Redis 有两个软肋：① 它挂了，服务就停、数据可能丢；② 读请求太多时一台扛不住。**主从复制**就是让一台"从库（replica）"实时拷贝"主库（master）"的数据，于是：主库挂了从库手里还有数据（冗余兜底），读请求还能分流到从库（读扩展）。

**怎么拷贝？两种方式：**

- **全量同步**：主库把整个数据打成 RDB 快照发给从库，从库清空自己再加载。第一次建立复制时用。代价：数据量大时很慢、很耗带宽。
- **部分重同步（partial resync）**：从库只是短暂断线（网络抖了几秒），重连后**不必重新全量**，只补"断线期间错过的那几条写命令"即可。

**"复制积压缓冲（repl backlog）"是什么？** 它是主库内存里一个**环形缓冲区**（默认 1MB，`server.h:125`），滚动保存"最近发出去的写命令"。从库重连时报告"我上次同步到了偏移量 offset=X"，主库一看 backlog 里还留着 X 之后的命令，就直接补发那一段 → 部分重同步成功。若断线太久、X 之后的命令已被环形缓冲覆盖冲掉，就只能退回全量同步。

> 类比看视频：**全量同步**=重新下载整部电影；**部分重同步**=从上次进度条接着看；**backlog**=播放器缓存的"最近几分钟"——进度条还在缓存范围内就能续播，超出缓存就只能重新加载。

**"PSYNC2"是什么？** 它就是实现上述"部分重同步"的**协议/命令的名字**（PSYNC = partial sync，2 是第二版）。相比第一版，PSYNC2 还能在"从库重启"或"主库故障切换、某从库被提升为新主"之后，仍尽量做部分重同步——靠两个标识（replication ID + offset）记住"我是谁、同步到哪了"，从而减少不必要的全量同步（`src/replication.c`）。一句话：**PSYNC2 = "尽量续传、少做全量"的复制协议。**

#### Cluster 分片

**什么场景需要？** 数据量大到**一台机器内存装不下**，或**写入吞吐**一台扛不住。注意：主从复制只能扩展"读"，不能扩展"写容量/写吞吐"——因为每个从库都存着全量数据。要扩展写，就得把数据"切开分给多台"。

**它做什么？** Cluster 把整个键空间切成 **16384 个槽（slot）**（`cluster.h:8`），分散到多台节点，每台只负责一部分槽 → 数据量和写压力被"摊"到多台机器（这就是"分片 sharding"）。某个 key 归哪台？对 key 算 CRC16 再 mod 16384 得到槽号，槽号再映射到节点；客户端找错节点时会被重定向（MOVED/ASK）到正确节点。

> 类比：图书馆总馆藏太大，于是开多个分馆，每个分馆只放某些类别的书；查书时先按类别算出"该去哪个分馆"。代价：跨分馆（跨槽）的多键操作受限，运维更复杂。

#### Gossip 协议（Cluster 内部怎么协调）

**什么问题？** Cluster 有几十台节点，"谁活着谁死了、谁负责哪些槽"需要一个机制让大家都知道了——但 Cluster 是**去中心化**的，没有一台"中央管理员"来登记。

**Gossip（流言协议）怎么做？** 每个节点**周期性地随机挑几个节点交换"小纸条"**，纸条上写着"我认识谁、谁还活着、谁负责哪些槽、我怀疑谁挂了"。信息像流言/病毒一样一传十、十传百，很快所有节点都对全局达成一致认知。用途有三：① 成员发现（新节点加入很快被大家知道）；② 故障检测（某节点长时间不回应，被多数节点标记下线，触发它的从库顶上）；③ 槽归属传播。

> 类比办公室八卦：没有 HR 逐个发通知，但靠互相传话，很快全公司都知道"某人离职了"。这些"小纸条"走的就是 **Cluster 总线端口（port+10000）**，与客户端数据流量分开（见 §5.2）。

#### Sentinel 高可用

**什么场景需要？** 你用的是"主从复制"架构（不是 Cluster），主库挂了，需要**自动**把某个从库提升为新主，而不必半夜叫醒运维手工切换。

**Sentinel（哨兵）做什么？** 它是一组**专门做监控的进程**（默认端口 26379），干三件事：① **监控**——不断 PING 主库和从库，看谁活着；② **判定 + 协商**——多个哨兵互相确认"主库是不是真挂了"（要够数/quorum 同意，避免单个哨兵误判）；③ **故障转移（failover）**——确认主库挂了后，哨兵们选出一个领头哨兵，由它挑一个最合适的从库提升为新主，让其他从库改跟新主，再通知客户端"新主地址变了"。

> 类比：一个监督小组盯着老板（主库）；老板长时间没露面，小组成员凑够人数确认"老板确实不在"，就按预案扶一位副手（从库）上位，并告诉大家"以后找这位"。

**Sentinel vs Cluster 一句话区分**：Sentinel 解决"主从架构下主库挂了**自动换主**"（高可用，**不分片**）；Cluster 解决"数据太大要**分片到多台** + 自带故障转移"（水平扩展 + 高可用）。两者场景不同，不是同一件事。

> 产品视角 / 自研启示：这些是"可靠性与扩展性"能力，**复刻第一阶段都可不做**——先做单机 RDB/AOF 持久化即可。理解它们的价值在于认清产品边界：自研 demo 不必实现复制 / Cluster / Sentinel，把精力放在单机核心功能上。

### 3.5 扩展机制（产品可扩展性）

> 本节回答"到底能扩展些什么"，配具体例子，而非罗列名词。Redis 核心命令是固定的，但用户常有定制需求；两条扩展路线解决**不同层次**的问题。

#### 路线一：Lua 脚本——把"多条命令的组合逻辑"搬到服务端原子执行

**解决什么问题？** 客户端常需要"先读、再判断、再写"这种组合操作。如果在客户端分多次发命令：① 多次网络往返，慢；② 多条命令之间可能被别的客户端插队，破坏原子性。Lua 脚本让你把这段逻辑写成一个脚本，用 `EVAL` 一次性发给服务端，服务端在单线程里**原子地**跑完（期间不被打断），只往返一次。

**具体能扩展什么？三个真实例子：**

- **例 1：原子限流器**（某 IP 每秒最多 100 次）。脚本逻辑：对计数键 `INCR`，若是第一次就 `EXPIRE` 设 1 秒，超过阈值返回拒绝。整段原子执行，并发下计数不会错乱：

  ```
  EVAL "local c = redis.call('INCR', KEYS[1]) if c == 1 then redis.call('EXPIRE', KEYS[1], 1) end if c > tonumber(ARGV[1]) then return 0 else return 1 end" 1 rate:ip:1.2.3.4 100
  ```

- **例 2：原子转账**——从键 A 扣减、给键 B 增加，中间不被插队，保证总额不变（用 MULTI 事务也能做，但 Lua 能在脚本里写 if 判断，更灵活）。
- **例 3：CAS（比较并设置）**——只有当当前值等于预期值时才更新，否则不动；用于分布式锁的安全释放等。

**边界与沙箱**：Lua 只能**组合已有命令**，不能发明新数据类型。脚本里可调 `redis.call/pcall`、用 `cjson` 处理 JSON 等（`scripting.c:1052`）。为防脚本搞破坏或产生不确定结果，做了沙箱化：加载 base/table/string/math/debug/cjson/struct/cmsgpack/bit 库，**不加载 os/package/io**，移除 `loadfile/dofile`，`math.random` 确定性化（`scripting.c:870-893,1058-1062`）。默认脚本超时 5000ms（`server.h:416`）。相关命令：`EVAL`（直接发脚本）/`EVALSHA`（发脚本 SHA1 复用缓存）/`SCRIPT LOAD/EXISTS/FLUSH`。

#### 路线二：Module 模块——用 C 写动态库，发明"新命令 + 新数据类型"

**解决什么问题？** Lua 只能组合现有命令。如果你想要一个 Redis **根本没有**的能力——比如"存 JSON 文档并按路径查询""全文搜索""布隆过滤器""时间序列"——Lua 做不到，需要原生扩展。

**它做什么？** Module 让你用 C 写代码、编译成动态库（Linux `.so` / Windows `.dll`），用 `MODULE LOAD` 加载，就能给 Redis **注册全新命令、甚至全新数据类型**，性能接近内置命令。

**具体能扩展什么？真实社区模块例子：**

| 模块 | 新增的能力 | 新命令举例 |
|---|---|---|
| RedisJSON | JSON 数据类型，按路径读写 | `JSON.SET` / `JSON.GET` |
| RediSearch | 全文搜索索引 | `FT.CREATE` / `FT.SEARCH` |
| RedisBloom | 布隆过滤器等概率结构 | `BF.ADD` / `BF.EXISTS` |
| RedisTimeSeries | 时间序列类型 | `TS.ADD` / `TS.RANGE` |

**机制**：`redismodule.h` 定义 API 版本 `REDISMODULE_APIVER_1`，导出 **163 个 API 函数**（如 `RedisModule_CreateCommand` 注册命令、`RedisModule_OpenKey` 操作键、`RedisModule_ReplyWith*` 回响应），模块通过这些函数与 Redis 交互（`redismodule.h:15,214`，`REDISMODULE_API_FUNC(` 计数=163）。命令侧 `MODULE LOAD/UNLOAD/LIST`（+HELP）。

**边界**：模块是原生 C，能力最强但开发门槛高，且**同进程加载**——模块崩溃会拖垮整个 Redis 进程。适合"造新能力"，不适合"临时组合逻辑"。

#### 两条路线对比（一句话选型）

| | Lua 脚本 | Module 模块 |
|---|---|---|
| 能做什么 | 组合已有命令，原子执行定制逻辑 | 发明新命令 + 新数据类型 |
| 语言/形态 | Lua，无需编译，`EVAL` 即发即用 | C，编译成 `.so/.dll`，`MODULE LOAD` |
| 典型场景 | 限流、原子转账、CAS | JSON、全文搜索、布隆过滤器 |
| 门槛/风险 | 低；沙箱隔离 | 高；同进程，崩溃影响全局 |

> 产品视角 / 自研启示：复刻第一阶段两者都可不做。若要做，**先做 Lua 等价能力**（成本低、用户价值高、能原子组合命令），Module 属远期重活。这正体现"合理设计降低小模型难度"——先易后难。

### 3.6 构建 / 测试 / CI / 许可

| 维度 | 结论 | 证据 |
|---|---|---|
| POSIX 构建 | GNU Make + C99，`make`/`make install` | `src/Makefile` |
| Windows 构建 | Visual Studio 2019（v142 工具集，WindowsTargetPlatformVersion 10.0），`msvs/RedisServer.sln` | `msvs/RedisServer.vcxproj` `PlatformToolset v142` |
| VS 工程数 | 8 个：RedisServer / hiredis / RedisBenchmark / RedisCli / lua / Win32_Interop / geohash / jemalloc | `msvs/RedisServer.sln` |
| VS 平台配置 | 声明 **Win32 与 x64** 两种；官方发布二进制为 x64 | `RedisServer.vcxproj` `<Platform>Win32/x64`；发布包名 `Redis-x64-5.0.14.1` |
| 测试 | Tcl 套件（需 tclsh 8.5/8.6），103 个 `.tcl`，含 unit/integration/cluster/sentinel/windows | `tests/`、`runtest` |
| CI | AppVeyor（遗留，版本号仍写 3.2.100，分支 3.2/appveyor） | `appveyor.yml` |
| 许可 | BSD-3-Clause；署名 Salvatore Sanfilippo + Microsoft Open Technologies + Tomasz Poradowski | `COPYING`、`license.txt` |

> 产品视角：Windows 版是"社区移植"而非 Redis 官方主线（官方主线长期不支持 Windows 原生）。CI 配置陈旧（停留在 3.2 字样）说明该移植分支维护活跃度有限——这是选型/自研时需要权衡的"维护风险"信号 `[推断]`。

---

## 4. 平台支持

### 4.1 POSIX 平台（官方主线能力，源码条件编译直接证明）

`src/config.h` 按宏开启各平台特性 `[源码]`：

| 平台 | 事件后端 | 关键特性宏 |
|---|---|---|
| Linux | epoll | `HAVE_EPOLL`、`HAVE_PROC_STAT`、`MSG_NOSIGNAL`、`fdatasync`、`sync_file_range` |
| macOS ≥10.6 | kqueue | `HAVE_KQUEUE`、`HAVE_TASKINFO` |
| FreeBSD/OpenBSD/NetBSD/DragonFly | kqueue | `HAVE_KQUEUE` |
| Solaris（含 DTrace） | evport | `HAVE_EVPORT` |
| AIX 等 | select 兜底 | Makefile 平台分支 |

`src/Makefile` 显式处理 SunOS/Darwin/AIX/OpenBSD/FreeBSD/DragonFly 及"other"兜底；并提供 `32bit` 目标（`Makefile:284`）`[源码]`。

### 4.2 Windows 原生移植（本对象的核心差异点）

Windows 不是"官方支持"，而是通过 `src/Win32_Interop/` 移植层 + `ae_wsiocp.c` 实现。关键替换：

| POSIX 机制 | Windows 替代实现 | 证据 |
|---|---|---|
| epoll/kqueue 事件循环 | **IOCP**（`CreateIoCompletionPort` + `GetQueuedCompletionStatusEx`） | `src/ae_wsiocp.c` |
| `fork()` 写时复制（RDB/AOF 重写） | **QFork**：内存映射文件 + `CreateProcessA` 模拟 fork | `Win32_QFork.cpp`（`CreateFileMappingW:368,847`、`MapViewOfFile:376`、`CreateProcessA:583`、`QForkStartup:465`） |
| POSIX fd 语义 | **FDAPI**：fd↔HANDLE 映射层 | `Win32_FDAPI.c/.h`；`config.h` `_WIN32` 分支 `fdapi_fstat64` |
| pthread | **`_beginthreadex` 模拟** | `Win32_PThread.c:37-45`；MSVC 原子操作回退为 mutex（`atomicvar.h`） |
| daemonize | **Windows 服务（SCM）** | `Win32_service.cpp` |

**Windows 服务命令** `[源码] src/Win32_service.cpp`：`--service-install`（`ServiceInstall:279`）、`--service-uninstall`（`:427`）、`--service-start`（`:353`）、`--service-stop`（`:394`）、`--service-run`、`--service-name`；安装期通过命名管道 `\\.\pipe\redis-service-install`（`:90`）通信。配套配置 `redis.windows-service.conf`（二进制目录）。

### 4.3 Windows 上的功能受限项（先讲"这功能是干嘛的"，再讲"Windows 为何受限"）

> 本节先解释每个功能本身是什么、有什么用，再说 Windows 上的限制。源码直接证明，非博客。

**① Unix domain socket（Unix 域套接字）——同一台机器内进程通信的"快捷通道"**

- **是什么 / 有什么用**：通常客户端连 Redis 走 TCP（`host:port`，如 `127.0.0.1:6379`），要经过完整网络协议栈。Unix socket 是**同一台机器内**进程间通信（IPC）的另一条路：它用一个**文件路径**当地址（如 `/tmp/redis.sock`），不走网络协议栈，更快、开销更小，还能用文件权限控制谁能连。
- **例子**：`redis-cli -s /tmp/redis.sock`（对比 TCP 的 `redis-cli -h 127.0.0.1 -p 6379`）；服务端配置 `unixsocket /tmp/redis.sock`。
- **Windows 限制**：**不支持**。`anetUnixServer`/`anetUnixAccept` 在 `_WIN32` 下直接 `return ANET_ERR`（`anet.c:608,669`）。Windows 上只能走 TCP。（Windows 有自己的"命名管道"机制，但此移植版未用它做数据通道。）

**② 原生 fork——"分身出一个子进程去干重活，且不卡住主进程"**

- **是什么 / 有什么用**：`fork()` 是 Unix 系统调用，**复制当前进程出一个子进程**。关键特性是"写时复制（COW）"：子进程刚出生时与父进程共享同一份内存（并不真复制），只有当某页内存被改写时才真复制那页。Redis 用它做**非阻塞持久化**：`BGSAVE` 时 fork 一个子进程去把内存数据写成 RDB 快照，主进程继续服务客户端；因为 COW，fork 瞬间完成、几乎不占额外内存，子进程看到的是 fork 那一刻的数据快照。
- **为什么重要**：没有 fork，要在不停服的情况下做全量快照就很难——要么阻塞主线程慢慢写，要么自己造一套快照机制。
- **Windows 限制**：Windows **没有 `fork()`**。移植版用 **QFork** 模拟——靠内存映射文件 + `CreateProcess` 重新拉起一个进程来近似 COW 语义（`Win32_QFork.cpp`），实现复杂、语义近似但非真 fork。这正是 §6.4 建议"复刻时设计掉 fork（用同步 SAVE）"以绕开的最难部分。

**③ daemonize（守护进程化）——"脱离终端，在后台默默长期运行"**

- **是什么 / 有什么用**：在 Unix 上，前台程序关掉终端就死了。daemonize 让进程**脱离控制终端、在后台长期运行**（成为"守护进程 daemon"）。做法：fork 子进程、父进程退出，子进程 `setsid()` 新建会话脱离终端，再把标准输入/输出/错误重定向到 `/dev/null`（`server.c:4002-4017`：`fork()!=0` 父退出 → `setsid()` → `open /dev/null` + `dup2`）。配置项 `daemonize yes`。
- **Windows 限制**：Windows 没有这套 Unix 守护进程概念，**daemonize 无意义**；要在后台长期运行，改用 **Windows 服务（SCM 托管）**（`Win32_service.cpp`，见 §4.2）。

**④ TLS / ACL / RESP3——这三个是 5.0 全系列都没有（与 Windows 无关）**

- **TLS（传输层加密）**：给网络通信加密，相当于"Redis 版的 HTTPS"。没有它，客户端与 Redis 之间的命令和数据是**明文**传输，同网段可被嗅探。5.0 无原生 TLS（6.0+ 才内置；5.0 时代通常用 stunnel 等外部工具代理加密）。
- **ACL（访问控制列表）**：**按用户细分权限**。5.0 只有一个共享密码（`requirepass`），谁连上都是全权限。ACL（6.0+）能建多个用户，规定"用户 alice 只能对某些键做 GET、用户 bob 是管理员"，还能禁用危险命令。5.0 无 ACL，只能用 `requirepass` + `rename-command` 粗略防护。
- **RESP3（新版通信协议）**：RESP 是客户端与 Redis 之间的"语言"。5.0 用 RESP2，只有 5 种基本响应类型。RESP3（6.0+，靠 `HELLO` 命令握手切换）增加了 map/set/double/布尔/推送消息等更丰富的类型，让客户端能更高效地解析复杂回复。5.0 无 RESP3、无 `HELLO`。
- 证据：命令表/协议层 grep 无 ACL/TLS/HELLO 实现。

**⑤ 官方发布位数**：x64（VS 工程虽声明 Win32 配置，发布包仅 x64）。此项无功能含义，仅说明官方二进制是 64 位。

> 小结：Windows 真正"缺"的是 **Unix socket / 原生 fork / daemonize** 这三样 Unix 特有机制（分别用 TCP / QFork / Windows 服务替代）；**TLS/ACL/RESP3** 则是整个 5.0 版本都没有，与平台无关。复刻第一阶段在 Linux/WSL 上，这些限制都不存在。

### 4.4 实测运行验证（当前 Windows 环境）

`[实测]` 已实际启动 `redis-server.exe` 并用 `redis-cli` 验证：

- 服务正常启动、`PING`→`PONG`、读写命令正常；
- `COMMAND COUNT` = **200**（与命令表条目数一致）；
- `INFO server`：`redis_version:5.0.14.1`、`multiplexing_api:WinSock_IOCP`、`atomicvar_api:pthread-mutex`、`os:Windows ...`；
- `CONFIG GET` 默认值与源码一致：`port 6379`、`databases 16`、`maxclients 10000`、`maxmemory-policy noeviction`。

> 注：测试期间发现环境内曾有一个第三方 `redisautolives` 服务占用 6379，已由用户自行清理；后续测试改用空闲端口（如 6390）完成，不影响上述结论。

---

## 5. 对外接口（产品对外承诺的能力清单）

这是产品经理最关心的部分：**用户/客户端/运维到底能调用什么**。按"协议→端点→命令→配置→客户端工具→扩展→可观测→数据交换→安全"分层。

### 5.1 网络协议接口：RESP2

- **协议**：RESP2（REdis Serialization Protocol v2）。5.0 **无 RESP3、无 `HELLO`** `[源码]`（命令表无 hello；协议层无 RESP3 类型）。
- **请求格式**：支持 inline 与 multibulk 两种 `[源码] src/server.h:288-289` `PROTO_REQ_INLINE 1 / PROTO_REQ_MULTIBULK 2`。
- **响应类型**（共享对象直接证明）`[源码] src/server.c:1490-1537`：
  - 简单字符串 `+OK\r\n`、`+PONG\r\n`、`+QUEUED\r\n`
  - 错误 `-ERR\r\n`
  - 整数 `:`
  - 批量字符串 `$`（空 `$-1\r\n`）
  - 数组 `*`（空 `*0\r\n`、空数组 `*-1\r\n`）
- **协议容量上限** `[源码] src/server.h:184,200-204`：单 bulk 512MB；查询缓冲 1GB；inline 64KB；I/O 缓冲 16KB；回复块 16KB。

> 产品视角：对外协议是"人类可读的文本协议"，任何语言只要能发 TCP + 拼 RESP 就能接入，无需专用 SDK。这是其生态广泛的技术根因。自研复刻只要实现 RESP2 五种响应类型 + multibulk 解析，即可兼容现有海量客户端。

### 5.2 网络端点（端口）——每个端口/参数是干嘛的

> 本节逐个解释每个端点和连接参数的用途，配类比。

**① 数据服务端口 6379——客户端发命令的"正门"**
客户端（redis-cli、各语言 SDK）连这个端口发 `SET`/`GET` 等命令。默认 6379（`server.h:101`），可用 `port` 配置改。

**② Cluster 总线端口 port+10000（默认 16379）——节点之间"说悄悄话"的专用通道**
- **干嘛用**：Cluster 模式下，节点之间要交换 gossip 小纸条（谁活着、谁负责哪些槽）、做故障检测、协调槽迁移。这些"管理流量"走一个**独立端口**（数据端口 +10000，`cluster.h:12`），与客户端数据流量分开。
- **为什么分开**：避免客户端的大量数据请求挤占/干扰节点间的协调通信，保证集群管理消息及时可靠。
- **例子**：数据端口 6379 → 总线 16379；数据端口 7000 → 总线 17000。防火墙需同时放行这两个端口。

**③ Sentinel 端口 26379——哨兵监控与"问路"的入口**
- **干嘛用**：哨兵进程监听此端口（`sentinel.c:59`）。两类访问者：① 其他哨兵连上来互相协商（判定主库是否下线、选领头哨兵）；② 客户端连上来"问路"——用 `SENTINEL get-master-addr-by-name` 问"当前主库是谁、地址多少"，主库故障转移后客户端靠它发现新主。
- **与 6379 的区别**：6379 是"存数据、发命令"；26379 是"监控、问主库地址"，本身不存业务数据。

**④ TCP backlog 511——"门口等候区"的椅子数**
- **干嘛用**：操作系统为监听 socket 维护一个**待接受连接队列**。客户端发起 connect 后、服务端 accept 之前，连接先在这个队列里排队；backlog 就是队列长度上限（默认 511，`server.h:102`；`anet.c:528` `listen(s, backlog)`）。
- **为什么需要**：瞬时大量客户端同时连接（如服务重启后的重连风暴），若队列太小排不下，多出的连接会被拒绝/超时。511 是个够用的缓冲。
- **类比**：餐厅门口等候区的椅子数——客人来了先坐等候区，服务员（accept）一个个叫号入座；椅子太少，高峰期来的客人就被拒之门外。

**⑤ keepalive 300s——定期问一句"你还在吗？"**
- **干嘛用**：TCP 连接保活探测。服务端每隔 300 秒（默认，`server.h:138`；`anet.c:109` `anetKeepAlive`）对空闲连接发探测包，确认对端是否还活着。
- **为什么需要**：客户端可能崩溃/断网却没正常关闭连接（"半开连接"），服务端若不探测就会一直留着这些僵尸连接占资源。keepalive 能及时发现并清理死连接。
- **类比**：长时间没动静的电话，定期"喂，还在听吗？"确认对方没挂断。

**⑥ Unix socket（本地 IPC）——同机快捷通道**
同一台机器内的客户端用文件路径（如 `/tmp/redis.sock`）直连，绕过 TCP 协议栈，更快。详见 §4.3①。平台：POSIX 可选；Windows 不支持。

**速查表**：

| 端点/参数 | 默认值 | 一句话用途 | 证据 |
|---|---|---|---|
| 数据端口 | 6379 | 客户端发命令的正门 | `server.h:101` |
| Cluster 总线 | port+10000（16379） | 节点间管理通信专用通道 | `cluster.h:12` |
| Sentinel 端口 | 26379 | 哨兵监控 + 客户端问主库地址 | `sentinel.c:59` |
| TCP backlog | 511 | 待接受连接的排队上限 | `server.h:102` |
| keepalive | 300s | 探测并清理死连接 | `server.h:138` |
| Unix socket | 可选（POSIX） | 同机 IPC 快捷通道 | `anet.c`（§4.3） |

### 5.3 命令接口（核心 API 面）

**命令表共 200 条** `[源码] src/server.c:138` `redisCommandTable[]`；`[实测] COMMAND COUNT = 200`。构成：

- **15 个容器命令**（带子命令）：`CLIENT / CLUSTER / CONFIG / COMMAND / DEBUG / MEMORY / MODULE / OBJECT / PUBSUB / SCRIPT / SENTINEL / SLOWLOG / XGROUP / XINFO / LATENCY`。
- **2 个安全伪命令**：`post`、`host:`（用于拦截 HTTP 误访问，非真实功能）`[源码]`。
- 其余为普通命令（含 `LOLWUT` 等）。

**容器命令的子命令合计约 127 个**（按各 dispatch 源码 `argv[1]` 统计，含 help 及 slaves/replicas 别名）`[源码]`：

| 容器 | 子命令数 | 容器 | 子命令数 |
|---|---|---|---|
| CLIENT | 9 | SCRIPT | 6 |
| CLUSTER | 23 | SENTINEL | 17 |
| CONFIG | 5（GET/SET/RESETSTAT/REWRITE/HELP） | SLOWLOG | 4 |
| COMMAND | 4（COUNT/GETKEYS/INFO/HELP） | XGROUP | 5 |
| DEBUG | 25 | XINFO | 4 |
| MEMORY | 6 | LATENCY | 6 |
| MODULE | 4（LOAD/UNLOAD/LIST/HELP） | OBJECT | 5 |
| PUBSUB | 4 | | |

**按数据类型/能力域的命令分组**（产品能力地图）：

| 能力域 | 代表命令 | 底层结构 |
|---|---|---|
| String/位/计数 | GET/SET/APPEND/INCR/DECR/GETRANGE/SETBIT/BITCOUNT/BITOP/SETEX/MGET/MSET | SDS |
| Hash | HSET/HGET/HGETALL/HDEL/HINCRBY/HSCAN | dict/ziplist |
| List | LPUSH/RPUSH/LPOP/RPOP/LRANGE/LINSERT/BLPOP/BRPOP/LREM | quicklist |
| Set | SADD/SREM/SMEMBERS/SINTER/SUNION/SDIFF/SPOP/SRANDMEMBER/SSCAN | dict/intset |
| Sorted Set | ZADD/ZRANGE/ZRANGEBYSCORE/ZRANK/ZREM/ZINCRBY/ZSCAN/BZPOPMIN | skiplist+dict |
| Stream（5.0 新增） | XADD/XREAD/XRANGE/XGROUP/XACK/XCLAIM/XINFO/XLEN | rax+listpack |
| HyperLogLog | PFADD/PFCOUNT/PFMERGE | HLL |
| GEO | GEOADD/GEODIST/GEOHASH/GEOPOS/GEORADIUS | geohash+zset |
| Key 通用 | DEL/EXISTS/EXPIRE/TTL/TYPE/RENAME/SCAN/KEYS/SORT/OBJECT/DUMP/RESTORE | dict |
| 事务 | MULTI/EXEC/DISCARD/WATCH/UNWATCH | 命令队列 |
| Pub/Sub | SUBSCRIBE/UNSUBSCRIBE/PUBLISH/PSUBSCRIBE/PUBSUB | 频道字典 |
| 脚本 | EVAL/EVALSHA/SCRIPT | Lua |
| 模块 | MODULE | 动态库 |
| 复制/集群 | REPLICAOF(SLAVEOF)/CLUSTER/READONLY/READWRITE | — |
| 运维 | INFO/CONFIG/CLIENT/SLOWLOG/LATENCY/MEMORY/DEBUG/COMMAND/SHUTDOWN/LASTSAVE/BGSAVE/BGREWRITEAOF/FLUSHALL/FLUSHDB/SWAPDB/SELECT/MONITOR/ROLE/TIME | — |

**命令标志位（产品语义约定）** `[源码] src/server.h:221-236`：`w`写/`r`只读/`m`可能增内存/`a`管理/`p`发布订阅/`s`脚本/`R`随机/`S`排序输出/`l`阻塞/`t`事务/`M`跳过监控/`k`键空间通知/`F`快速 + MODULE 位。这些标志决定了命令在集群/脚本/只读副本中的行为，是对外语义的一部分。

> 产品视角：200 条命令 + ~127 子命令构成完整 API 面。自研复刻不必一次实现全部，可按"String/Key/过期 → Hash/List/Set/Zset → 事务/PubSub → 持久化 → Stream/集群"分阶段对齐。命令标志位是必须保留的元数据，否则集群路由与脚本兼容性会出错。

### 5.4 配置接口

- **配置文件**：启动时 `redis-server [path/to.conf]`，并支持 `--<directive> <value>` 命令行覆盖任意配置项 `[源码] src/server.c:4332` 起 `main()`。
- **运行时配置**：`CONFIG GET <pattern>` / `CONFIG SET <param> <value>` / `CONFIG REWRITE` / `CONFIG RESETSTAT` `[源码] src/config.c:1016,1442`。
- **配置项总数：121 个唯一指令** `[源码] src/config.c:184-940` `loadServerConfigFromString` 内 `strcasecmp(argv[0],...)` 去重计数=121。
- **`supervised` 模式枚举**：upstart/systemd/auto/no `[源码] src/config.c:88-94`（Windows 上无意义）。

**关键默认值（实测与源码一致）**：

| 配置 | 默认值 | 证据 |
|---|---|---|
| port | 6379 | `server.h:101` |
| databases | 16 | `server.h:104` |
| maxclients | 10000 | `server.h:118` |
| timeout（客户端空闲） | 0（不断开） | `server.h:103` |
| tcp-keepalive | 300 | `server.h:138` |
| protected-mode | yes(1) | `server.h:139` |
| hz / dynamic-hz | 10 / 1 | `server.h:97,96` |
| maxmemory | 0（不限） | `server.h:154` |
| maxmemory-policy | noeviction | `server.h:413` |
| maxmemory-samples | 5 | `server.h:155` |
| appendonly | no | AOF 默认关闭 |
| appendfsync | everysec | `server.h:372` |
| save | 3600 1 / 300 100 / 60 10000 | `server.c:1715-1717` |
| rdbfilename / appendfilename | dump.rdb / appendonly.aof | `server.h:145`、`aof.c` |
| slowlog-log-slower-than / max-len | 10000µs / 128 | `server.h:116,117` |
| repl-backlog-size / time-limit | 1MB / 3600s | `server.h:125,126` |
| repl-timeout | 60 | `server.h:121` |
| lua-time-limit | 5000ms | `server.h:416` |
| latency-monitor-threshold | 0（关闭） | `server.h:171` |
| active-defrag | 0（关闭） | `server.h:177` |
| notify-keyspace-events | 0（关闭） | `server.c:1670` |

**客户端输出缓冲限制（按客户端类别）** `[源码] src/config.c:104-108`：normal `{0,0,0}`（不限）；slave `{256MB,64MB,60}`；pubsub `{32MB,8MB,60}`。

**已废弃/别名配置**：`list-max-ziplist-entries/value` 为 DEAD OPTIONS，真实项为 `list-max-ziplist-size` `[源码] src/config.c:652-656`。

> 产品视角：121 个配置项 = 产品的"可调节旋钮"全集。自研复刻初期只需实现核心子集（port/databases/maxmemory/appendonly/save/requirepass/maxclients/timeout），其余可后置。`CONFIG GET/SET` 运行时热更新是重要运维体验，建议优先保留。

### 5.5 客户端工具接口（CLI 参数面）

**redis-cli**（既是客户端也是运维瑞士军刀）`[源码] src/redis-cli.c:1520-1610` usage：

- 连接：`-h host` / `-p port` / `-s socket` / `-a password`（或 `REDIS_CLI_AUTH` 环境变量）/ `-u uri` / `-n db`
- 交互/批量：`-r repeat` / `-i interval` / `-x`（从 stdin 读末参）/ `-d`（分隔符）/ `-c`（集群模式）
- 输出：`--raw` / `--no-raw` / `--csv`
- 运维诊断：`--stat` / `--latency` / `--latency-history` / `--latency-dist` / `--intrinsic-latency` / `--lru-test`
- 数据巡检：`--bigkeys` / `--memkeys` / `--memkeys-samples` / `--hotkeys` / `--scan` / `--pattern`
- 复制/导出：`--replica` / `--rdb`
- 管道压测：`--pipe` / `--pipe-timeout`
- 脚本调试：`--eval` / `--ldb` / `--ldb-sync-mode`
- 集群管理：`--cluster`（create/check/fix/reshard/rebalance 等子操作）
- 其它：`--verbose` / `--no-auth-warning` / `--help` / `--version`

**redis-benchmark** `[源码] src/redis-benchmark.c:650-690` usage：`-h/-p/-s/-a`、`-c`（并发客户端，默认 50）、`-n`（请求数，默认 100000）、`-d`（数据大小，默认 3）、`--dbnum`、`-k`（keepalive，默认 1）、`-r`（随机键 `__rand_int__`）、`-P`（pipeline，默认 1）、`-e`（出错退出）、`-q`（静默）、`--csv`、`-l`（循环）、`-t`（指定测试集）、`-I`（idle）。

> 产品视角：CLI 不仅是"发命令的终端"，还内置了延迟测量、大键扫描、内存分析、集群运维、RDB 导出、管道压测等一整套运维能力。这些是产品"开箱即用运维体验"的组成部分，复刻时可分阶段对齐——先保证核心命令可用，再逐步补齐这些运维工具（属于"忠实还原参考实现体验"，而非差异化创新）。

### 5.6 扩展接口

- **Lua 脚本 API**（用户脚本内可调用）`[源码] src/scripting.c:1052`：`redis.call/pcall/log/sha1hex/error_reply/status_reply/replicate_commands/set_repl/breakpoint/debug`；常量 `LOG_DEBUG/VERBOSE/NOTICE/WARNING`、`REPL_NONE/AOF/SLAVE/REPLICA/ALL`。可用库：base/table/string/math/debug/cjson/struct/cmsgpack/bit（**无 os/package/io**，沙箱化）。
- **Module C API**：163 个导出函数，API 版本 1，允许第三方 `.so/.dll` 注册新命令与新数据类型 `[源码] src/redismodule.h`。命令侧 `MODULE LOAD/UNLOAD/LIST`（+HELP）。

> 产品视角：两条扩展路线——Lua（轻量、内嵌、无需编译、适合原子组合逻辑）与 Module（重量、原生、可加新数据类型）。自研复刻建议先做 Lua 等价能力（成本低、用户价值高），Module 可远期再议。

### 5.7 运维与可观测接口

| 接口 | 能力 | 证据 |
|---|---|---|
| `INFO [section]` | 全量运行时指标（server/clients/memory/persistence/stats/replication/cpu/commandstats/cluster/keyspace） | `server.c` infoCommand |
| `MONITOR` | 实时命令流回显 | 命令表 |
| `SLOWLOG GET/LEN/RESET/HELP` | 慢查询日志（默认 >10ms，留 128 条） | `slowlog.c`；`server.h:116,117` |
| `LATENCY ...`（6 子命令） | 延迟尖峰监控（默认阈值 0=关闭） | `latency.c`；`server.h:171` |
| `MEMORY ...`（6 子命令） | 内存用量/医生/统计 | `memory.c` |
| `CLIENT LIST/GETNAME/SETNAME/...` | 连接明细 | `networking.c` |
| `COMMAND COUNT/INFO/GETKEYS` | 命令元数据自省 | `server.c` |
| `DEBUG ...`（25 子命令） | 内部诊断（含 JMAP/SEGFAULT 等危险项） | `debug.c` |
| `ROLE` / `TIME` / `LASTSAVE` | 角色/服务器时间/上次快照时间 | 命令表 |
| 键空间通知 | `notify-keyspace-events`（默认关闭）+ Pub/Sub 推送 | `server.c:1670`、`notify.c` |

### 5.8 持久化与数据交换接口（文件级）

| 接口 | 说明 | 证据 |
|---|---|---|
| RDB 文件 | `dump.rdb`，格式版本 9；`BGSAVE`/`SAVE` 生成；`redis-check-rdb` 校验；`--rdb`（cli）可远程导出 | `rdb.h:41`、`rdb.c` |
| AOF 文件 | `appendonly.aof`；`BGREWRITEAOF` 重写；`redis-check-aof` 校验/修复 | `aof.c` |
| `DUMP`/`RESTORE` | 单键序列化迁移（RDB 编码 + 校验和） | 命令表 |
| 复制流 | PSYNC2 全量 RDB + 增量命令流 | `replication.c` |
| `MIGRATE` | 跨实例原子迁键 | 命令表 |

> 产品视角：RDB/AOF 既是持久化机制，也是"数据导入导出/迁移"的事实标准接口。自研复刻若要兼容 Redis 生态数据，RDB v9 格式与 DUMP/RESTORE 编码是关键兼容点。

### 5.9 安全接口（5.0 的能力边界）

| 能力 | 5.0 状态 | 证据 |
|---|---|---|
| 密码认证 | `requirepass` + `AUTH <password>`（单密码，无用户名） | `config.c`、命令表 |
| 保护模式 | `protected-mode yes`（无密码且无 bind 时拒绝外网） | `server.h:139` |
| 命令重命名/禁用 | `rename-command`（配置项） | `config.c` |
| 客户端缓冲限制 | 按类别限制输出缓冲，防慢客户端拖垮 | `config.c:104-108` |
| **ACL 用户/权限** | **无**（6.0+ 才有） | 命令表无 ACL；grep 无实现 |
| **TLS 加密** | **无**（6.0+ 才有） | grep tls 无实现 |
| **RESP3/HELLO** | **无** | 协议层无 |

> 产品视角：5.0 的安全模型是"单密码 + 保护模式 + 命令改名"，相对薄弱。复刻以**对齐 5.0 既有能力**为准（requirepass + protected-mode + rename-command 即可）；ACL/TLS 属 6.0+ 特性，**不在本次复刻目标内**，无需为"超越对标版本"而提前引入——本项目的目的是证明小模型能写好代码，不是做安全增强。

---

## 6. 产品视角评估与自研启示

### 6.1 产品优势（由技术栈直接支撑）

1. **极简部署**：单二进制 + 单配置，无外部运行时依赖（vendored deps）→ 易分发、易嵌入。
2. **生态兼容性强**：RESP2 文本协议 + 200 命令 → 任意语言客户端可接入，海量现成 SDK。
3. **性能模型清晰**：单线程串行 + IOCP/epoll + 内存操作 → 命令天然原子、低延迟、可预测。
4. **数据结构丰富**：String/Hash/List/Set/Zset/Stream/HLL/GEO 八大数据类型 + 紧凑编码省内存。
5. **可靠性与扩展性兼备**：RDB+AOF+复制+Cluster+Sentinel；Lua+Module 双扩展。
6. **运维开箱即用**：CLI 内置延迟/大键/内存/集群运维全套工具。

### 6.2 产品局限（选型/复刻需正视）

1. **Windows 为社区移植**：非官方主线，维护活跃度有限（CI 仍停留在 3.2 字样）；Unix socket 不支持、fork 用 QFork 模拟，存在语义/稳定性差异 `[推断]`。
2. **5.0 安全薄弱**：无 ACL、无 TLS、单密码。
3. **单线程的天花板**：命令串行 → 单实例无法利用多核做命令并行（多线程 I/O 是 6.0+ 才引入）；大键/慢命令会阻塞全局。
4. **内存成本**：全内存数据集，maxmemory 默认不限，需自行规划淘汰策略（默认 noeviction 写满即报错）。

### 6.3 对"用低能力模型自研复刻"的启示

- **协议先行**：先实现 RESP2（5 种响应 + multibulk 解析）+ TCP 监听，即可让现有 redis-cli/SDK 直接连上，获得即时可验证的里程碑。
- **命令分阶段**：按 §5.3 能力域顺序逐步实现，每阶段都用 `COMMAND`/`INFO` 自检；保留命令标志位元数据。
- **配置最小集**：先做 port/databases/maxmemory/appendonly/save/requirepass/maxclients/timeout + `CONFIG GET/SET`，其余 121 项后置。
- **数据结构对齐编码阈值**：小对象紧凑编码（ziplist/intset）是内存效率关键，但可先用通用 dict/list 跑通语义，再优化编码。
- **并发约束不可丢**：保持"命令串行执行"以对齐原子性语义；后台线程只做 fsync/释放等慢 I/O。
- **持久化兼容点**：若要互通数据，对齐 RDB v9 与 DUMP/RESTORE 编码；否则可自定义格式但需明确标注不兼容。
- **平台策略**：自研若主打 Windows，可直接用 IOCP（对齐本移植版）或 select 兜底；fork 用进程+快照替代即可，不必复刻 QFork 复杂度。
- **可观测性早做**：INFO/PING/COMMAND/SLOWLOG 成本低、价值高，建议第一阶段就提供。

### 6.4 推荐构建流程：两大阶段（先 WSL/Linux 纯 AI 跑通，再重构优化）

**采纳的方案**：不必第一天就划清平台抽象层（对不手写代码、靠 AI 的人既不现实也不必要）。保持简单，分两大阶段：

- **第一阶段——体验 AI 编程**：只在 WSL（Linux）上跑，**纯用 AI 生成代码、人不手写任何一行**，实现 Redis 基本功能。不追求 Windows、不追求抽象层、不追求性能与完整命令集。
- **第二阶段——优化重构**：在已能运行的代码上做优化，例如把平台适配层抽得更轻薄，并在此基础上接入 Windows。

> 工程原则：**先让它跑起来，再让它变好**（make it work, then make it right）。避免过早抽象——看着第一阶段的真实代码去抽接口，远比凭空设计 PAL 容易，也更适合小模型分步完成。

#### 第一阶段：WSL/Linux，纯 AI，基本功能

**为什么"先在 WSL 上跑"就足够、且最简单**：

- 参考实现的核心本来就是 POSIX。Linux 原生具备 `epoll`、`fork`、`pthread`，第一阶段**完全不会遇到** Windows 的那些难题（IOCP、QFork、FDAPI、MSVC 工程）。
- 连"要不要设计掉 fork"都不必纠结：Linux 上 `fork()` 直接可用（`rdb.c:1373` 的 `#else` 分支就是普通 `fork()`），第一阶段用同步 SAVE 或 fork 都行，**怎么简单怎么来**。最难的 QFork 问题被整体推迟到第二阶段。
- 构建就是参考实现的 Linux 路径：`make` + gcc（`src/Makefile`，C99），产物在 WSL 内直接运行。

**"纯 AI、不手写代码"时人的角色**：人不写代码，但负责**定范围、写提示词/规格、跑测试、验收、决定下一步**。本文档（尤其 §5 接口清单与默认值）就是喂给 AI 的"规格参考"。所谓"合理的设计"，是通过**清晰的规格 + 小步可验证的任务**体现的，而不是靠人手写架构代码。给小模型的任务越小、越明确、越能即时验证，产出质量越高。

**第一阶段范围建议（小步、每步可验证）**：

| 小步 | 内容 | 验证 |
|---|---|---|
| 1 | TCP 监听 + RESP2 解析/响应 + 单线程事件循环（`epoll` 或 `select`）+ `PING` | 现成 `redis-cli` 连上发 PING 得 PONG |
| 2 | `SET/GET/DEL/EXISTS/EXPIRE/TTL` + 键空间（dict+sds）+ 过期 | `redis-cli` 读写、过期生效 |
| 3 | `INFO/COMMAND/CONFIG GET/CONFIG SET` + 核心配置（port/databases/maxmemory/requirepass） | `redis-cli` 自省、`COMMAND COUNT` 自检 |
| 4 | Hash/List/Set/Zset 基本命令 | `redis-cli` 各类型读写 |
| 5（可选） | 简单持久化（同步 RDB SAVE）+ `DBSIZE/FLUSHDB/SELECT` | 重启后数据可恢复 |

**第一阶段刻意不做**：Windows 适配、PAL 抽象、Cluster/Sentinel/复制、Lua/Module、性能优化、紧凑编码（ziplist/intset 可后置）。

#### 第二阶段：重构优化 + 接入 Windows

**为什么这时才抽 PAL 更合理**：已有可运行代码，平台相关调用都"看得见摸得着"，把它们收敛到接口背后是**有据可依的重构**，而非空想。

**反面教材（参考实现的真实结构，源码证据）**——说明第二阶段为什么要"抽干净"而不是照搬：

- 参考实现的 Windows 支持**并非**薄层：`#ifdef _WIN32` / `IF_WIN32(a,b)` 渗透到 **48 个核心 `.c/.h` 文件**（`sds.h`、`dict.c`、`networking.c`、`rdb.c`、`zmalloc.c` 等）`[实测统计]`。
- fork 是**显式双路径**而非宏替换：`rdb.c:1370-1373` `#ifdef _WIN32 BeginForkOperation_Rdb(...) #else fork()`；`rdb.c:45`、`aof.c:49` 直接 include QFork 头；大量 `IF_WIN32(...)` 内联替换（`rdb.c:1304,1306,1909,2201`）。
- 含义：照搬这套，"接 Windows"会变成回头改几十个核心文件，对小模型极不友好。第二阶段的目标正是**避免重蹈覆辙**——把核心抽到零 `#ifdef _WIN32`。

**第二阶段 PAL 目标接口（重构方向）**：

| PAL 接口 | Linux 实现 | Windows 实现 | 参考实现对应 |
|---|---|---|---|
| 事件循环 `ae.h` | `ae_epoll.c` | `ae_select.c` 起步 / `ae_wsiocp.c` 进阶 | `ae.c:59-71` 已是此模式，可借鉴 |
| 线程/原子 `thread.h` | pthread | `_beginthreadex` / Win32 线程 | `Win32_PThread.c` |
| 套接字/fd `net.h` | BSD socket | WinSock（统一 SOCKET 句柄，避开 FDAPI） | `anet.c` + `Win32_FDAPI` |
| 持久化快照 `snapshot.h` | fork 或同步 SAVE | 建议同步 SAVE，**省去 QFork** | `rdb.c`/`aof.c` fork 双路径 |

**第二阶段关键简化**：Windows 事件循环先用跨平台、极简的 `ae_select`（演示级吞吐足够），IOCP 作可选进阶；持久化用同步 SAVE 即可彻底不需要 QFork；FDAPI/Windows 服务不必复刻。这些都是合理简化，不是创新。

**必须澄清的一点**：在 WSL 上 `make` 产出的是 **Linux ELF，运行于 WSL 之内**，不是原生 Windows exe。原生 Windows 可执行体需要 PAL 的 Windows 实现 + MSVC（参考实现走 `msvs/RedisServer.sln`，v142 工具集）或 mingw 交叉编译。因此第一阶段"WSL 跑通"与第二阶段"原生 Windows"是两个独立里程碑——先 WSL、后 Windows 适配层，完全成立。

### 6.5 代码实现优先级（按依赖分层，目标：最少重写 + 质量不低于 Redis）

> 本节回答"先写什么、后写什么"。约束：**不要求每个阶段都可运行**（允许中间阶段完全跑不起来）；目标是**尽可能少推倒/重构/重写**，不用丑陋代码强行兼容，且**代码质量不低于 Redis**。

#### 先纠正一个排序直觉

"先做 ae 抽象、接上 epoll 让它 work"——**对**。ae 是所有网络逻辑的地基，应早做。

"下一步就做主从复制 / PSYNC2，把它当基础设施"——**不对，而且会制造更多重写**。复制是**高层特性，不是地基**：它依赖①核心数据引擎（命令能执行）、②RDB 序列化（全量同步就是发 RDB）、③命令传播钩子（增量同步靠它）、④复制积压缓冲、⑤网络客户端层。把复制放第二步，等于在数据引擎还没跑通时被迫先造 RDB/传播/backlog，**顺序倒置**，日后核心一变就要回头改复制——恰恰违背"最少重写"。复制应排在持久化之后（见 L6）。

#### 指导原则：为什么这样排能"最少重写 + 高质量"

1. **按依赖自底向上**：先做被一切依赖的叶子库，再做横切地基，最后做高层特性。下层稳了上层才不返工。
2. **不发明抽象，直接采用 Redis 的模块分解与接口当蓝本**。Redis 的架构本身就是"合理设计"与质量基准——小模型的任务是**逐模块忠实实现**，而非即兴设计。这一条同时化解了"小模型设计能力弱"与"要高质量、少重写"的矛盾：好设计是现成的，照着做即可。
3. **横切抽象最先定稳**（哪怕实现先是 stub）：那些"一旦后改就牵动一大片"的接口——ae/anet、命令框架 `call()`、对象层 `robj`、键空间 `db`、传播钩子 `propagate`——必须最早照 Redis 定好。这是减少重写的核心。
4. **允许中间不可运行**：L0–L2 可以是纯库 + stub，整体跑不起来没关系；地基正确比早跑更重要。

#### 分层优先级（L0 最先，L7 最后）

| 层 | 内容（对照 Redis 模块） | 为什么排这里 / 重写风险 |
|---|---|---|
| **L0 基础工具库** | `zmalloc`（包 jemalloc/libc）、`sds`、`adlist`、`dict`、`sha1/crc16/crc64/siphash`、`util/endianconv/pqsort/rand` | 叶子，被上层一切依赖；接口极稳定，几乎不返工。直接对照 Redis 同名文件实现 |
| **L1 平台抽象 + 事件/网络地基** | `ae`（+`ae_epoll`/`ae_select` 后端）、`anet`（listen/accept/keepalive）、`atomicvar`、`bio`、pthread 封装 | 所有网络/服务器逻辑挂在 ae/anet 上。**横切，重写风险高**——先把 `ae.h`/`anet.h` 接口照 Redis 定稳。你说的"先 ae 再接 epoll"正是此层 |
| **L2 对象层 + 数据结构 + 键空间** | `object.c`（`robj`：type/encoding/refcount/lru）、紧凑编码 `ziplist/zipmap/intset/quicklist/listpack/rax`、`t_string/t_list/t_set/t_zset/t_hash`、`db.c`（键空间+过期+`signalModifiedKey`）、`expire/evict/lazyfree` | 数据引擎核心。**横切，重写风险高**——若先存裸值、后加 robj/编码/LRU，会重写整个数据层。`robj` 结构与 `db` 接口照 Redis 定稳 |
| **L3 协议 + 命令框架 + 网络客户端** | `networking.c`（client、`acceptTcpHandler`、`readQueryFromClient`、`addReply*`、RESP 解析）、`server.c` 命令框架（`redisCommandTable`+`lookupCommand`+`processCommand`+`call()`，含 flags/arity/getkeys/**propagate 钩子**） | **重中之重，重写风险最高**。每条命令都插进框架；`call()` 内置 `propagate()`（`server.c:2530→2622`）→ AOF/复制日后"插入"即可，不必回头改每条写命令。若先硬编码命令后补框架＝重写所有命令 |
| **L4 服务器运行时骨架** | `main/initServer/initServerConfig`、`config.c`、日志、客户端生命周期、`serverCron` 时间事件、`beforeSleep/afterSleep`；管理命令 PING/INFO/COMMAND/CONFIG/SELECT/DBSIZE/FLUSHDB/DEL/EXISTS/EXPIRE/TTL/KEYS/SCAN | 到这里单机基本功能可用（Phase 1"基本功能"主体） |
| **L5 持久化** | `rio.c`（I/O 抽象）、`rdb.c`（save/load，格式 v9）、`aof.c`（写/重写/加载，挂 propagate）、`childinfo.c`（Linux 用真 fork） | 依赖 L2 数据层 + L3 传播钩子。**必须在复制之前**：复制的全量同步就是发 RDB |
| **L6 复制 / PSYNC2** | `replication.c`（主从、PSYNC2 部分重同步、backlog 环形缓冲、replication ID/offset） | 依赖 L5 RDB（全量）+ L3 propagate（增量）+ L1 网络。**这才是复制的正确位置，不是第二步** |
| **L7 高级特性（可选/远期）** | `multi`（事务）、`pubsub`、`notify`、`scripting`（Lua）、`module`、`cluster`、`sentinel`；高级命令 sort/bitops/geo/hyperloglog/t_stream；可观测 slowlog/latency/memory/debug | 依赖前面所有层，彼此独立，按需挑选；demo 可不做 |

#### 最小化重写的四条铁律（横切抽象早定稳，源码佐证）

1. **命令框架 + `call()` 内的 propagate 钩子最先定稳**（哪怕初期是空操作 stub）。否则后加 AOF/复制要回头改每一条写命令。证据：`call()`（`server.c:2530`）内部按 dirty 标志调 `propagate(... PROPAGATE_AOF|PROPAGATE_REPL)`（`server.c:2622`）——AOF 与复制共用这一个钩子。
2. **`robj` 对象层 + `db` 键空间 + `signalModifiedKey` 早定稳**。否则后加编码转换/LRU/WATCH/键空间通知要重写数据层。证据：`robj` 结构（`server.h`，type/encoding/lru/refcount/ptr）；`signalModifiedKey`（`db.c:398`）是键修改的统一挂钩点。
3. **`ae`/`anet` 接口照 Redis 定稳**。否则 networking/复制/cluster 全要跟着动。
4. **不发明抽象，采用 Redis 的模块分解与接口当蓝本**。它本身就是"合理设计"与质量基准；逐模块忠实实现，天然满足"质量不低于 Redis"且最少重写。

#### 回应顾虑：复制放后面，会不会被迫大改原代码？

这是"把复制提前到第二步"的唯一合理动机，值得正面回答。结论：**只要早期把"传播钩子 + 结构体字段"按 Redis 蓝本留好，晚加复制是"增量插入"，不是"侵入重写"。** 源码给出三点硬证据：

1. **所有写命令统一走 `call()→propagate()`，命令本身不知道复制存在。** `propagate()` 全身只有两个分支（`server.c:2434-2437`）：AOF 走 `feedAppendOnlyFile`，复制走 `replicationFeedSlaves`。加复制＝实现这个函数的复制分支 + 新增 `replication.c` 模块，**不碰任何命令的核心逻辑**。
2. **没有任何命令文件直接调用复制函数。** 全部 `t_*.c` 中检索 `replicationFeedSlaves` 为零；少数特殊命令（阻塞 pop 改写、`SPOP→SREM` 确定性传播、stream `XCLAIM/XGROUP`）也只调同一个 `propagate()/alsoPropagate()` API（`t_list.c:662/684/694`、`t_set.c:493/536`、`t_stream.c:882/914`）。它们本是为 AOF 确定性而存在，复制分支一旦实现即自动受益。其余直接调 `replicationFeedSlaves` 的几处都是系统级旁路（`server.c:1445` REPLCONF GETACK、`db.c:1118` 过期键 DEL 传播、`replication.c:2782` 链式复制），并非用户命令逻辑。
3. **结构体本就为复制预留字段。** `client` 含 `replstate`/`repl_ack_time`（`server.h:766/775`）。照蓝本早期留好这些字段，加复制是"填字段"，属增量改动而非重写。

**反过来说**：这个担忧作为一般原则是对的——若命令绕过集中钩子、直接改库，晚加复制确实会侵入。Redis 的解法正是"集中钩子 + 预留字段"。而**把复制放第二步反而更糟**：此时 L2 对象层 / L3 命令框架尚未稳定，复制会被迫先造 RDB、并随核心演进而反复返工。所以正确做法不是"提前做复制"，而是"提前留好钩子与字段（初期 stub），复制仍按 L6 实现"——既消除侵入，又避免过早返工。

#### 与两阶段 / 小模型的衔接

- 这套分层是 **Phase 1（Linux/WSL）内部的实现顺序**；Phase 2 再做 Windows PAL 与优化（§6.4）。
- "合理设计"由 Redis 现成架构提供，小模型不必凭空设计——**逐层照 Redis 实现**即可。
- 允许中间阶段不可运行（如 L0–L2 纯库 + stub）。但**建议在 L3 末设一个最小"行走骨架"**（ae+anet+RESP+命令框架+最小 dict，支持 PING/SET/GET 让 redis-cli 连上）：它不违背"非每阶段可运行"的约束，却能给小模型一个**早期反馈回路**，尽早暴露地基错误，降低后期返工。先验证地基，再按 L4→L7 逐层加深。

---

## 7. 证据索引（关键结论 → 出处速查）

| 结论 | 出处 |
|---|---|
| 版本 5.0.14.1 | `src/version.h`；`src/release.h`（commit ec77f72d） |
| C99 主体语言 | `src/Makefile:23` |
| Windows C++ 移植层 | `src/Win32_Interop/*.cpp`（10 个） |
| 事件后端选择 | `src/ae.c:59-71`；`src/config.h` |
| Windows IOCP | `src/ae_wsiocp.c:316-317`；实测 `INFO multiplexing_api` |
| QFork 模拟 fork | `src/Win32_Interop/Win32_QFork.cpp:368,376,465,583,847` |
| fork 双路径（非薄层） | `src/rdb.c:1370-1373`（`BeginForkOperation_Rdb` vs `fork()`）；`rdb.c:45`、`aof.c:49` include QFork |
| Windows 条件编译足迹 | 48 个核心 `.c/.h` 含 `#ifdef _WIN32`；`IF_WIN32()` 宏（`rdb.c:1304,1306,1909,2201`）`[实测统计]` |
| fork 核心调用点 | `rdb.c:1373,2408`、`aof.c:1623`、`scripting.c:1697`、`sentinel.c:878` |
| pthread 模拟 | `src/Win32_Interop/Win32_PThread.c:37-45` |
| Windows 服务 | `src/Win32_Interop/Win32_service.cpp:90,279,353,394,427` |
| Unix socket 不支持 | `src/anet.c:608,669` |
| bio 3 后台线程 | `src/bio.h:39-42` |
| 命令表 200 条 | `src/server.c:138`；实测 `COMMAND COUNT=200` |
| RESP2 响应对象 | `src/server.c:1490-1537` |
| 协议上限 | `src/server.h:184,200-204,288-289` |
| 命令标志位 | `src/server.h:221-236` |
| 配置 121 项 | `src/config.c:184-940`（strcasecmp 去重） |
| 配置默认值 | `src/server.h`（各宏）；`src/server.c:1670,1715-1717,1756`；`src/config.c:88-108` |
| CONFIG GET/SET | `src/config.c:1016,1442` |
| 端口 6379/16379/26379 | `server.h:101`；`cluster.h:12`；`sentinel.c:59` |
| Cluster 16384 槽 | `src/cluster.h:8` |
| RDB v9 | `src/rdb.h:41` |
| AOF everysec | `src/server.h:372` |
| Lua 沙箱 | `src/scripting.c:870-893,1052,1058-1062` |
| Module API 163 函数 | `src/redismodule.h:15,214`（计数=163） |
| 跳表 64 层 / LRU 24 位 | `src/server.h:365,625` |
| 编码阈值 | `src/server.h:375-388` |
| CLI 参数 | `src/redis-cli.c:1520-1610` |
| benchmark 参数 | `src/redis-benchmark.c:650-690` |
| VS2019 v142 / 8 工程 / Win32+x64 | `msvs/RedisServer.vcxproj`、`msvs/RedisServer.sln` |
| Tcl 测试 103 文件 | `tests/`（统计） |
| BSD-3-Clause | `COPYING`、`license.txt` |
| 无 ACL/TLS/RESP3 | 命令表/协议层 grep 无实现（5.0 边界） |

---

*本文所有结论均可通过上表出处在源码或实测命令中复核；未引用任何外部博客。注释仅作旁证。标注 `[推断]` 处为基于证据的合理推导，非直接事实。*