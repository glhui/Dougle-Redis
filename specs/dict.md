# Module Spec: `dict` (`ds/dict`)

## 1. 模块定位与契约头文件
- 头文件：`src/ds/dict.h`
- 实现文件：`src/ds/dict.c`
- 职责：支持双哈希表（`ht[0]` / `ht[1]`）渐进式 rehash、安全/非安全迭代器、反向二进制游标 `dict_scan` 的键值字典；默认哈希入口 `dict_gen_hash_function` / `dict_gen_case_hash_function` 委托 `util/siphash` 模块（SipHash-1-2）完成。

## 2. 公开接口语义
- 生命周期与容量：`dict_create`、`dict_empty`、`dict_release`、`dict_expand`（初始容量最小 `DICT_HT_INITIAL_SIZE = 4`，向上取 2 的幂）、`dict_resize`、`dict_enable_resize`、`dict_disable_resize`。
- 写入与更新：`dict_add`（键已存在返回 `DICT_ERR`）、`dict_add_raw`（底层插入槽位或返回 `existing`）、`dict_add_or_find`、`dict_replace`（新增返回 1，覆盖旧值并释放旧值返回 0）。
- 查询与删除：`dict_find`、`dict_fetch_value`、`dict_get_hash`、`dict_find_entry_ref_by_ptr_and_hash`、`dict_delete`（删除并释放键值，未找到返回 `DICT_ERR`）、`dict_unlink`（解链不释放）、`dict_free_unlinked_entry`。
- 渐进式 rehash：`dict_rehash(d, n)`（推进最多 `n` 个非空桶，允许最多跳过 `n * 10` 个空桶；仍有待迁移数据返回 1，完成返回 0）；存在活跃安全迭代器（`d->iterators > 0`）时暂停单步自动 `_dict_rehash_step`；`dict_rehash_milliseconds`。
- 迭代与扫描：`dict_get_iterator`（非安全迭代器，释放时校验 `fingerprint`）、`dict_get_safe_iterator`（递增 `d->iterators`）、`dict_next`、`dict_release_iterator`；`dict_scan`（采用 Redis 反向二进制位游标遍历，保证扩缩容期间已存在键不漏扫）；`dict_get_random_key`、`dict_get_some_keys`。
- 哈希与种子：`dict_set_hash_function_seed` / `dict_get_hash_function_seed`（16 字节种子）、`dict_gen_hash_function` / `dict_gen_case_hash_function`（SipHash-1-2，来源与种子行为见下方增补条目 MOD-HASH-01 至 MOD-HASH-09）、`dict_get_stats`。

增补条目（哈希来源与种子，稳定编号 MOD-HASH-01 起）：

- MOD-HASH-01 `dict_gen_hash_function(key, len)` 的返回值等于以当前 16 字节种子作为 `k` 调用 `util/siphash` 模块 `siphash((const uint8_t *)key, (size_t)len, dict_get_hash_function_seed())` 的结果；哈希算法只此一份，dict 不再内嵌第二份实现。
- MOD-HASH-02 `dict_gen_case_hash_function(buf, len)` 的返回值等于以当前种子调用 `util/siphash` 模块 `siphash_nocase(buf, (size_t)len, dict_get_hash_function_seed())` 的结果。
- MOD-HASH-03 `dict_set_hash_function_seed(seed)` 把 `seed` 指向的 16 个字节复制为模块级种子；`dict_get_hash_function_seed()` 返回指向这 16 字节内部存储的指针，种子的修改只应通过 `dict_set_hash_function_seed` 进行；首次设置之前种子为全零字节。
- MOD-HASH-04 两个哈希入口是确定函数：种子、输入字节与 `len` 完全相同的两次调用返回相同结果；输入按 `len` 定界二进制安全（`0x00` 与任意字节都参与），`len` 参与结果。
- MOD-HASH-05 记 `KB` 为 ASCII `"1234567812345678"` 的 16 字节、`KA` 为依次 `0x00..0x0f` 的 16 字节：`dict_set_hash_function_seed(KB)` 后 `dict_gen_hash_function("hello world", 11)` 必须返回 `0x89cb5e38dae0f000`；换 `KA` 后同一调用必须返回 `0xb91b8e97a1658e27`。
- MOD-HASH-06 种子 `KB` 下 `dict_gen_case_hash_function("HELLO world", 11)` 必须返回 `0x89cb5e38dae0f000`（与 MOD-HASH-05 的 `KB` 结果相同）；`dict_gen_hash_function("HELLO world", 11)` 必须返回 `0x43ef12f6e85055dc`，两者不相等。
- MOD-HASH-07 `len == 0` 时两个哈希入口不解引用输入指针，允许传 `NULL`，返回空输入在当前种子下的确定值。
- MOD-HASH-08 非法输入（`len < 0`；`len > 0` 时输入指针为 `NULL`；`dict_set_hash_function_seed(NULL)`）作为前置条件处理：模块不做运行时检查，违反为未定义行为。
- MOD-HASH-09 处理 `len` 个字节的耗时随 `len` 线性增长；种子的复制与查询为常数级操作。

## 3. 约束与边界
- 统一使用 `memory/zmalloc.h`；遵守 C11、无宏与 `.clang-tidy` 零告警要求。
- 哈希算法以 `util/siphash` 模块为唯一来源：`src/ds/dict.c` 通过 `util/siphash.h` 调用 `siphash` / `siphash_nocase`，不再保留内嵌的算法副本（原 `dict_siphash`、`dict_sipround`、`dict_load_le64`、`dict_lower_byte`、`dict_rotl64` 等 static 函数随本版契约移除）。
- `dict_gen_*` 只是 dict 提供的默认哈希入口；通过 `DictType.hash_function` 自定义哈希的字典不受增补条目约束，其哈希行为由调用方决定。
