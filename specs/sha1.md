# Module Spec: `sha1` (`util/sha1`)

## 1. 模块定位与契约头文件
- 头文件：`src/util/sha1.h`
- 实现文件：`src/util/sha1.c`
- 职责：按 SHA-1 算法把任意长度字节序列增量计算为 20 字节摘要；支持 `sha1_init` / `sha1_update` / `sha1_final` 流式调用。
- 公开常量：`SHA1_DIGEST_LEN = 20`、`SHA1_BLOCK_LEN = 64`。
- 公开类型：`Sha1Context`，由调用方分配，函数通过指针修改其中状态。

## 2. 公开接口行为
- MOD-01 `Sha1Context` 与输出缓冲区由调用方提供并持有；模块不接管所有权，`sha1_update` 返回后不保留 `data` 指针。
- MOD-02 模块所有接口不分配、不释放堆内存；运行内存占用不随输入长度增长。
- MOD-03 调用 `sha1_init(ctx)` 后，上下文处于 SHA-1 初始状态，消息长度为 0。
- MOD-04 对同一上下文再次调用 `sha1_init(ctx)` 会丢弃此前未完成的输入，结果等同于对新上下文初始化。
- MOD-05 `sha1_update(ctx, data, len)` 按调用顺序追加 `data[0..len-1]` 的 `len` 个字节；任意次调用、任意字节切分得到的最终摘要，与把各段按同样顺序拼接后一次计算相同。
- MOD-06 `sha1_update` 二进制安全：输入中的 `0x00` 和任意字节值都参与计算，不按 C 字符串终止。
- MOD-07 `sha1_update(ctx, data, 0)` 在 `data != NULL` 时视为无操作，不改变上下文中的消息状态。
- MOD-08 `sha1_update(ctx, NULL, 0)` 的行为：允许并视为无操作。
- MOD-09 `sha1_update` 的单次长度参数 `len` 是 `uint32_t` 字节数；模块累计的 bit 长度保存为 64 位，超过 2^64 bit 时对 2^64 取模，与 SHA-1 末尾 64 位长度字段一致。
- MOD-10 `sha1_final(ctx, digest)` 向 `digest` 恰好写入 20 字节摘要，按 SHA-1 标准大端字节序排列（`digest[0]` 为最高位字节，`digest[19]` 为最低位字节），不写 `digest[20]` 及之后的内存。
- MOD-11 `sha1_final` 内部完成 SHA-1 padding（追加 `0x80`、补零、写入 64 位大端 bit 长度），调用方不需要预先补齐消息。
- MOD-12 `sha1_final` 返回后整个 `Sha1Context` 被清零，`state`、`count`、`buffer` 均为 0。
- MOD-13 在 `sha1_final` 之后、重新调用 `sha1_init` 之前，再调用 `sha1_update` 或 `sha1_final` 属于调用方违反前置条件（未定义行为），接口不返回错误码。
- MOD-14 非法空指针（`ctx == NULL`、`digest == NULL`，或 `len > 0` 时 `data == NULL`）的处理：作为前置条件，模块不做运行时检查，违反为未定义行为；
- MOD-15 对空消息（0 字节）执行 `sha1_init` 后直接 `sha1_final`，摘要必须是 `da39a3ee5e6b4b0d3255bfef95601890afd80709`。
- MOD-16 对字节串 `"abc"` 计算摘要，结果必须是 `a9993e364706816aba3e25717850c26c9cd0d89d`。
- MOD-17 对 56 字节消息 `"abcdbcdecdefdefgefghfghighijhijkijkljklmklmnlmnomnopnopq"` 计算摘要，结果必须是 `84983e441c3bd26ebaae4aa1f95129e5e54670f1`。
- MOD-18 对 1,000,000 个连续 `'a'` 字节计算摘要，结果必须是 `34aa973cd4c4daa4f61eeb2bdbad27316534016f`。
- MOD-19 依次以 `"ab"`、`"c"` 两段调用 `sha1_update` 后 `sha1_final`，摘要必须与 MOD-16 的单段结果相同。
- MOD-20 处理总长为 N 字节的输入时，`sha1_update` 的总耗时随 N 线性增长；`sha1_init` 与 `sha1_final` 耗时为常数级。

## 3. 约束与边界
- 统一遵守 C11；本模块不包含分配逻辑，不依赖 `memory/zmalloc.h`。
- 不公开内部单块变换函数；调用方只通过 `sha1_init`、`sha1_update`、`sha1_final` 使用本模块。
