# Module Spec: `siphash` (`util/siphash`)

## 1. 模块定位与契约头文件
- 头文件：`src/util/siphash.h`
- 实现文件：`src/util/siphash.c`
- 职责：按 Redis 5.0.14 使用的 SipHash 1-2 变体（每个 8 字节块压缩 1 轮、收尾终结 2 轮）把任意长度字节序列连同 16 字节 key 映射为确定的 64 位哈希；`siphash_nocase` 是同一算法的大小写不敏感变体。`key` 与输入均按小端装配为 64 位字。
- 公开常量：无。
- 公开类型：无。
- 记号：`KSTD` 指依次为 `0x00,0x01,...,0x0f` 的 16 字节 key；`KB` 指 ASCII 字符串 `"1234567812345678"` 对应的 16 字节。

## 2. 公开接口行为
- MOD-01 `siphash` 与 `siphash_nocase` 都是纯函数：`in[0..inlen-1]`、`inlen` 与 `k[0..15]` 完全相同的两次调用返回相同结果；模块没有跨调用的可变状态，也没有需要初始化的上下文。
- MOD-02 `in` 与 `k` 只读，调用前后内容不变；返回后不保留 `in`、`k` 指针，返回值按值传递，不产生需要调用方释放的资源。
- MOD-03 两个函数在任何调用（包括 `inlen == 0`）下都读取 `k` 指向的全部 16 个字节：前 8 字节小端装配为 `k0`、后 8 字节装配为 `k1`，两者参与初始状态。
- MOD-04 二进制安全：`in` 中的 `0x00` 和任意字节值都参与计算，按 `inlen` 定界，不按 C 字符串终止；`inlen` 参与结果计算。
- MOD-05 `siphash_nocase` 与 `siphash` 的唯一差别：装配前把字节值 `0x41`–`0x5a`（ASCII `A`–`Z`）替换为对应小写，其余字节值（含 `0x80` 以上）原样参与；`k` 的 16 字节在两个函数中都不折叠。
- MOD-06 `inlen == 0` 时允许 `in == NULL`：调用不解引用 `in`，返回空输入在给定 `k` 下的确定值。
- MOD-07 非法空指针（`inlen > 0` 时 `in == NULL`，或 `k == NULL`）作为前置条件处理：模块不做运行时检查，违反为未定义行为。
- MOD-08 `inlen == 0` 时 `siphash_nocase(in, 0, k)` 与 `siphash(in, 0, k)` 返回相同结果。
- MOD-09 `siphash(NULL, 0, KSTD)` 必须返回 `0xcea28b51565c12e2`。
- MOD-10 `siphash` 对单字节输入 `{0x00}` 以 `KSTD` 计算必须返回 `0x94aaf38c34ce7ba6`。
- MOD-11 `siphash` 对 8 字节输入 `{0x00..0x07}`（恰好一个完整块）以 `KSTD` 计算必须返回 `0x606845b4d093af74`。
- MOD-12 `siphash` 对 9 字节输入 `{0x00..0x08}`（一个完整块加 1 字节尾巴）以 `KSTD` 计算必须返回 `0xe304e78271c74a56`。
- MOD-13 `siphash` 对 15 字节输入 `{0x00..0x0e}`（一个完整块加 7 字节尾巴）以 `KSTD` 计算必须返回 `0xec8f61bc1c8966a6`。
- MOD-14 `siphash` 对 16 字节输入 `{0x00..0x0f}`（两个完整块）以 `KSTD` 计算必须返回 `0x1311f4dfe747a751`。
- MOD-15 `siphash` 对内容为 `0x61 0x00 0x62` 的 3 字节输入以 `KSTD` 计算必须返回 `0xd7437ecaec0ca996`。
- MOD-16 `siphash` 对 ASCII `"hello world"` 的 11 字节以 `KB` 计算必须返回 `0x89cb5e38dae0f000`。
- MOD-17 `siphash_nocase` 对 `"hello world"` 与对 `"HELLO world"` 的 11 字节均以 `KB` 计算，两次调用都必须返回 MOD-16 的结果。
- MOD-18 `siphash` 对 `"HELLO world"` 的 11 字节以 `KB` 计算必须返回 `0x43ef12f6e85055dc`，且不等于 MOD-16 的结果。
- MOD-19 `siphash` 对 `"hello world"` 的 11 字节以 `KSTD` 计算必须返回 `0xb91b8e97a1658e27`，且不等于 MOD-16 的结果：相同输入、不同 key 得到不同哈希。
- MOD-20 `siphash` 与 `siphash_nocase` 对 ASCII `"12345678"` 的 8 字节均以 `KB` 计算都必须返回 `0x78cc62c50b80d386`：输入不含 `A`–`Z` 时两个函数不可区分。
- MOD-21 模块不分配、不释放堆内存；单次调用的额外内存占用不随 `inlen` 增长。
- MOD-22 处理 `inlen` 个字节的耗时随 `inlen` 线性增长。
- MOD-23 接口没有失败路径：不返回错误码，合法输入下总是返回一个确定的 `uint64_t`。
- MOD-24 返回值不依赖宿主字节序：`k` 与 `in` 的小端装配由模块显式完成，返回值是内部状态的 64 位异或值本身；同一输入与 key 在任何受支持平台得到同一返回值。
- MOD-25 大小写折叠辅助函数不属于公开接口：折叠逻辑仅模块内部使用，头文件不声明；公开面只有 `siphash` 与 `siphash_nocase`。

## 3. 约束与边界
- 统一遵守 C11；本模块不包含分配逻辑，不依赖 `memory/zmalloc.h`。
- 不公开轮函数、小端装配或大小写折叠等内部细节；调用方只通过 `siphash` 与 `siphash_nocase` 使用本模块（折叠辅助函数的归属见 MOD-25）。
- 16 字节种子的生成与保管属于调用方；Redis 5 中由 dict 模块管理（`dict_set_hash_function_seed`），本模块每次调用接收完整 `k`，不提供种子存取接口。
- 项目现有 `src/ds/dict.c` 的私有 SipHash 实现不属于本模块范围；是否让 dict 改为调用本模块由后续任务决定，本模块不修改 `ds/` 下文件。
- 本模块只提供一次性整段计算接口；SipHash 收尾依赖总长度，不提供流式增量接口。
