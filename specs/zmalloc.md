# Module Spec: `zmalloc` (`memory/zmalloc`)

## 1. 模块定位与契约头文件
- 头文件：`src/memory/zmalloc.h`
- 实现文件：`src/memory/zmalloc_libc.c`（`MALLOC=libc`）、`src/memory/zmalloc_jemalloc.c`（`MALLOC=jemalloc`）
- 职责：提供对齐 Redis 5.0 语义的内存分配抽象、已用内存原子统计及 OOM 处理器机制。

## 2. 公开接口语义
- `void *zmalloc(size_t size)`：分配至少 `size` 字节内存并计入 `zmalloc_used_memory()`；分配失败时触发 OOM handler。
- `void *zcalloc(size_t size)`：分配并清零 `size` 字节内存，计入内存统计；失败时触发 OOM handler。
- `void *zrealloc(void *ptr, size_t size)`：调整已分配块大小并精确更新已用内存差值；`ptr == NULL` 等价于 `zmalloc(size)`；`size == 0` 且 `ptr != NULL` 时释放并返回 `NULL`（或按实现契约保持统计一致）。
- `void zfree(void *ptr)`：`ptr == NULL` 安全无操作；非空时扣减该块统计字节并释放。
- `size_t zmalloc_size(void *ptr)`：返回 `ptr` 对应块的实际统计大小（含对齐/前缀开销契约）。
- `char *zstrdup(const char *s)`：通过 `zmalloc` 复制以 `\0` 结尾的字符串。
- `size_t zmalloc_used_memory(void)`：线程安全地读取当前累计已分配字节数。
- `void zmalloc_set_oom_handler(void (*oom_handler)(size_t))`：设置自定义 OOM 处理函数；传入 `NULL` 时恢复默认 `abort` 处理器。

## 3. 约束与边界
- 遵守项目编码规范：C11、禁用宏（include guard 除外）、4 空格缩进、通过 `clang-tidy` 零告警。
- 两份后端实现各自完整自包含，不引入中间分配器宏或额外后端抽象层。
