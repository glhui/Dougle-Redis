# siphash · 带密钥的 64 位哈希

## 一眼看懂

`siphash` 把一段字节连同 16 字节 key 一起算成 64 位哈希：传入字节指针 `in`、长度 `inlen` 和 key 指针 `k`，返回 `uint64_t`。它是纯函数，不分配内存，没有失败路径。Redis 5 用它做 dict 的默认哈希函数：服务器启动时生成随机 16 字节种子交给 dict 模块保管，`dict_gen_hash_function` 和 `dict_gen_case_hash_function` 每次拿种子当 `k` 调用本模块。key 不公开，攻击者就无法离线构造互相碰撞的键把哈希表拖成链表（HashDoS），这是 Redis 5 弃用 MurmurHash2 改用 SipHash 的原因。参考实现选 SipHash 1-2 而不是标准的 2-4 轮：速度与安全的折中，作者注释说 2-4 会让 Redis 慢约 4%。

一个例子：`k` 为 ASCII `"1234567812345678"` 的 16 字节时，`siphash((const uint8_t *)"hello world", 11, k)` 返回 `0x89cb5e38dae0f000`；同一输入把 `k` 换成 `0x00..0x0f`，返回 `0xb91b8e97a1658e27`。换 key 结果就变。

`siphash_nocase` 是同一算法的大小写不敏感变体：装配前只把 ASCII `A`–`Z` 折成小写，所以 `"HELLO world"` 与 `"hello world"` 得到同一个值；key 本身永不折叠。

项目现状：`src/ds/dict.c` 原有一份私有 SipHash（`dict_siphash` 等 static 函数），语义与本模块一致，本模块是抽出的独立 `util` 版本；dict 已在本轮契约更新（`specs/dict.md` 的 `MOD-HASH-01` 起）中决定改调用它，待 Build 阶段落地。参考源码在大端平台有一个返回值字节序 quirk，本模块按契约 `MOD-24` 规定平台无关语义，不复制该行为。

边界：`inlen == 0` 时允许 `in == NULL`（契约 `MOD-06`）；`k == NULL` 是前置条件违反（`MOD-07`）。

**审核重点**　唯一待定项已由你确认：大小写折叠辅助函数仅模块内部使用，不导出（契约 `MOD-25`）；参考实现虽以外部链接导出 `siptlw`，但参考源码中并无其他调用者。

[契约](../../../specs/siphash.md) · [头文件](../../../src/util/siphash.h)

## 选读

可以继续展开的话题：

- `/learn-mod siphash 为什么 Redis 弃用 MurmurHash2 换成 SipHash`
- `/learn-mod siphash 1-2 轮比 2-4 轮省在哪，为什么敢用`
- `/learn-mod siphash nocase 变体解决什么问题`
- `/learn-mod siphash 会被用在什么地方，Dict 要改用它吗`

<details><summary>会被用在什么地方？Dict 要改用它，还是留作其他部分的基础设施？</summary>

先看参考仓库里真实的调用关系：

```text
服务器启动 → 生成随机 16 字节种子 → dictSetHashFunctionSeed 存进 dict.c
每次哈希   → dictGenHashFunction(key, len) → siphash(key, len, 种子)
```

参考 Redis 5 里它的调用方就是 `dict.c` 的两个哈希入口：`dictGenHashFunction` 调 `siphash`、`dictGenCaseHashFunction` 调 `siphash_nocase`，种子由 dict 侧保管。dict.c 注释也写明 "The default hashing function uses SipHash implementation in siphash.c"。也就是说它生来是 dict 的默认哈希函数，被抽成独立文件后天然成了可复用的基础设施。

再对照我们项目的现状：

| | 哈希算法 | 放在哪里 | 调用关系 |
| --- | --- | --- | --- |
| 现在 | 同一份 SipHash 1-2 | `dict.c` 内部 static 函数 | `dict_gen_hash_function` 直接用私有拷贝 |
| 切换后（如果做） | 同一份 SipHash 1-2 | `util/siphash.c` | `dict_gen_hash_function` → `siphash` |

回答你的三个问题：

- **会用到 Dict 吗**：意图上是的，本模块就是按「dict 的哈希函数」抽出来的。但契约（`specs/siphash.md` 第 3 节）写明：dict 现有的私有实现不属于本模块范围，是否让 dict 改调用本模块由后续任务决定。更新：该任务已立项——`/plan-mod dict` 已把「哈希委托 `util/siphash`」写进 dict 契约（`MOD-HASH-01` 至 `MOD-HASH-09`），Build 阶段落地后两份并存结束。
- **还是基础设施**：两个身份同时成立。参考实现里它服务的就是 dict 的哈希入口；独立成 util 后，将来任何模块需要带 key 的 64 位哈希（防 HashDoS）都可以直接调用，不必再抄一份算法。
- **「简单哈希」的记忆要更正**：规划本模块时我核对过 `src/ds/dict.c`——dict 用的不是简单哈希（不是 djb2 那种一遍移位相加），而是嵌在 `dict.c` 里的完整 SipHash 1-2（`dict_siphash`、`dict_sipround` 等 static 函数），与本模块语义一致、同一组契约向量。「简单」的印象可能来自它只是 dict.c 里几个不起眼的小函数，没有独立成模块。

边界：这一步已经发生——`/plan-mod dict` 已把「哈希委托 `util/siphash`」写进 dict 契约（`specs/dict.md` 的 `MOD-HASH-01` 起），接下来由 Build/Test/Gate 流程移除 `dict.c` 的内嵌副本并验证；落地前两份算法语义一致，同一输入的哈希值不变。

</details>
