# Module Spec: `endianconv` (`util/endianconv`)

## 1. 模块定位与契约头文件
- 头文件：`src/util/endianconv.h`
- 实现文件：`src/util/endianconv.c`
- 职责：提供 16/32/64 位整数的字节反转原语（`memrev*` 就地反转、`intrev*` 按值反转）；LE/BE 编解码原语（`le16_load`、`le32_load`、`le64_load`、`be64_load`、`be64_store`）；以及主机字节序与 little-endian / network byte order（big-endian）之间的转换变体（`memrev*ifbe`、`intrev*ifbe`、`htonu64`、`ntohu64`）。供 ziplist、intset、RDB 等消费方把整数在内存与磁盘中统一编码为 little-endian（个别向后兼容字段为 big-endian）。
- 接口提供方式：`memrev16/32/64`、`intrev16/32/64` 在头文件声明、由 `endianconv.c` 实现；其余接口全部以 `static inline` 函数定义在头文件中。头文件除 include guard 外不含任何预处理指令，不引用 `<endian.h>`。
- 公开常量：无。
- 公开类型：无。

## 2. 公开接口行为

无条件反转（`memrev*`、`intrev*`）：
- MOD-01 `memrev16(p)` 调用结束后，`p` 处第 0、1 两个字节互换，其余字节不变。
- MOD-02 `memrev32(p)` 调用结束后，`p` 处字节按 `0↔3`、`1↔2` 互换，其余字节不变。
- MOD-03 `memrev64(p)` 调用结束后，`p` 处字节按 `0↔7`、`1↔6`、`2↔5`、`3↔4` 互换，其余字节不变。
- MOD-04 `memrev16`、`memrev32`、`memrev64` 读写的内存严格限于 `p` 起始的 2、4、8 字节，不触碰任何其他内存。
- MOD-05 对同一地址连续调用两次同一个 `memrev*`，第二次结束后字节内容与第一次调用之前完全相同。
- MOD-06 `intrev16(0x1234)` 必须返回 `0x3412`。
- MOD-07 `intrev32(0x12345678)` 必须返回 `0x78563412`。
- MOD-08 `intrev64(0x0123456789abcdef)` 必须返回 `0xefcdab8967452301`。
- MOD-09 `intrev16`、`intrev32`、`intrev64` 是纯函数：入参相同返回相同结果，不改动调用方变量，模块没有跨调用状态。
- MOD-10 对任意 `v`，`intrev16(intrev16(v))`、`intrev32(intrev32(v))`、`intrev64(intrev64(v))` 均等于 `v`。
- MOD-11 任意字节取值（含 `0x00`）都按位模式参与反转，模块不解释字节内容的数值含义。
- MOD-12 `memrev*` 的 `p` 只需指向可写的 N 字节，无对齐要求。
- MOD-13 接口没有失败路径：合法输入下不返回错误码，`memrev*` 无返回值，`intrev*` 总是返回确定结果。
- MOD-14 模块不分配、不释放堆内存，不持有跨调用状态；`p` 指向的内存归调用方所有，函数返回后不保留 `p`。
- MOD-15 对给定接口，单次调用的内存访问次数是固定常数，与字节内容、调用历史无关。
- MOD-16 非法空指针（`p == NULL`）作为前置条件处理：模块不做运行时检查，违反为未定义行为。

LE/BE 编解码原语（`le16_load`、`le32_load`、`le64_load`、`be64_load`、`be64_store`）：
- MOD-17 `le16_load`、`le32_load`、`le64_load` 把输入字节序列按 little-endian 解释为无符号整数（首字节是最低有效字节）；`be64_load` 把 8 字节按 big-endian 解释（首字节是最高有效字节）。
- MOD-18 LE/BE 原语的结果只由输入字节序列与传入值决定，与主机字节序无关：同一输入在任何主机上得到同一结果。
- MOD-19 `le16_load` 对字节 `34 12` 必须返回 `0x1234`。
- MOD-20 `le32_load` 对字节 `78 56 34 12` 必须返回 `0x12345678`。
- MOD-21 `le64_load` 对字节 `ef cd ab 89 67 45 23 01` 必须返回 `0x0123456789abcdef`。
- MOD-22 `be64_load` 对字节 `01 23 45 67 89 ab cd ef` 必须返回 `0x0123456789abcdef`。
- MOD-23 `be64_store(b, 0x0123456789abcdef)` 调用后，`b` 处 8 字节必须为 `01 23 45 67 89 ab cd ef`。
- MOD-24 `be64_store` 只写 `b` 起始的 8 字节，不触碰任何其他内存。

主机字节序转换（`memrev*ifbe`、`intrev*ifbe`、`htonu64`、`ntohu64`）：
- MOD-25 主机为 little-endian 时，`intrev16ifbe(v)`、`intrev32ifbe(v)`、`intrev64ifbe(v)` 返回 `v` 本身。
- MOD-26 主机为 little-endian 时，`memrev16ifbe(p)`、`memrev32ifbe(p)`、`memrev64ifbe(p)` 不改变 `p` 处任何字节。
- MOD-27 主机为 big-endian 时，`memrev*ifbe` 与 `intrev*ifbe` 分别与对应的 `memrev*`、`intrev*` 行为完全一致。
- MOD-28 `intrev16ifbe(v)`、`intrev32ifbe(v)`、`intrev64ifbe(v)` 的返回值等于先把 `v` 按主机字节序拷入 N 字节（`memcpy` 语义）、再以对应的 `le16_load`/`le32_load`/`le64_load` 读出的值。
- MOD-29 `memrev16ifbe(p)`、`memrev32ifbe(p)`、`memrev64ifbe(p)` 调用后，`p` 处 N 字节等于把 MOD-28 所述读出值按主机字节序拷回 N 字节的结果。
- MOD-30 主机为 little-endian 时，`htonu64(v)` 与 `ntohu64(v)` 均返回 `intrev64(v)`。
- MOD-31 主机为 big-endian 时，`htonu64(v)` 与 `ntohu64(v)` 均返回 `v` 本身。
- MOD-32 对任意主机字节序，`ntohu64(htonu64(v))` 等于 `v`。
- MOD-33 `htonu64(v)` 等于先把 `v` 按主机字节序拷入 8 字节、再以 `be64_load` 读出的值；`ntohu64(v)` 等于以 `be64_store` 写出 `v` 的 8 字节、再按主机字节序读回的值。

## 3. 约束与边界
- 统一遵守 C11；本模块不包含分配逻辑，不依赖 `memory/zmalloc.h`。
- 全模块不定义任何宏；头文件除 include guard 外不使用预处理指令，不引用 `<endian.h>` 或 `BYTE_ORDER`。
- `*ifbe`、`htonu64`、`ntohu64` 与 LE/BE 原语为字节序无关实现：不在编译期或运行时探测主机字节序，同一代码路径在 little-endian 与 big-endian 主机上均满足第 2 节条款。
- big-endian 环境缺失时的验证方式：MOD-27 与 MOD-31 的大端条款由 MOD-17～MOD-24 的原语行为与 MOD-28、MOD-29、MOD-33 的组合等价共同蕴含，小端测试环境通过原语 golden 值与等价断言即可覆盖，不需要大端主机执行。
- LE/BE 原语既是 `*ifbe`、`htonu64`、`ntohu64` 的实现基础，也可被其他模块独立使用。
- ziplist、intset、RDB 等消费方如何使用这些原语属于各自模块的契约，本模块只提供转换原语。
- 参考实现的 `REDIS_TEST` 测试入口不属于本模块；测试一律放在 `tests/`。
