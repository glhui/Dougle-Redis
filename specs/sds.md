# Module Spec: `sds` (`ds/sds`)

## 1. 模块定位与契约头文件
- 头文件：`src/ds/sds.h`、`src/ds/sdsalloc.h`
- 实现文件：`src/ds/sds.c`
- 职责：二进制安全的动态字符串（Simple Dynamic String），采用变长头部（`SDS_TYPE_5/8/16/32/64`）与末尾隐式 `\0` 结尾，兼容 C 字符串读取。

## 2. 公开接口语义
- 构造与销毁：
  - `sds_new_len(initial_data, initial_len)`：按给定长度创建 `Sds`；`initial_data == NULL` 时零初始化内容；末尾写入 `\0`。
  - `sds_new_uninitialized(initial_len)`：分配至少容纳 `initial_len` 的 `Sds`，设置长度为 `initial_len` 并在末尾写 `\0`，不初始化负载字节。
  - `sds_new(initial_data)`：`initial_data == NULL` 时等价空串，否则按 `strlen` 创建。
  - `sds_empty(void)`：创建长度为 0 的空 `Sds`。
  - `sds_duplicate(s)`：深拷贝 `s`。
  - `sds_free(s)`：`s == NULL` 安全无操作；否则释放底层完整块（含 header）。
- 容量与长度管理：
  - 内联查询/更新：`sds_len`、`sds_allocated`、`sds_available`、`sds_set_len`、`sds_add_len`、`sds_set_allocated`。
  - `sds_clear(s)`：将逻辑长度置 0 并置 `s[0] = '\0'`，保留已分配容量不释放。
  - `sds_make_room_for(s, additional_len)`：确保可用空间 `>= additional_len`；不足时低于 `SDS_MAX_PREALLOCATION`（1 MiB）翻倍扩容，否则额外加 1 MiB，并在跨越类型上限（或 `SDS_TYPE_5` 扩容）时升级 header 类型。
  - `sds_increment_len(s, increment)`：在直接向尾部缓冲区读写后调整长度（支持正负偏移）并维护末尾 `\0`。
- 拼接与覆盖：
  - `sds_concatenate_len(s, text, text_len)` / `sds_concatenate(s, text)`：二进制安全 / C 字符串追加，可能返回新地址。
  - `sds_copy_len(s, text, text_len)` / `sds_copy(s, text)`：覆盖原有内容并在空间不足时扩容。

## 3. 约束与边界
- 所有内存分配经由 `src/ds/sdsalloc.h`（底层映射到 `zmalloc`/`zrealloc`/`zfree`）。
- 变长 header 字段采用小端序无符号读写（`sds_load_unsigned` / `sds_store_unsigned`），避免非对齐访问与未定义行为，零 ASan/UBSan 告警。
