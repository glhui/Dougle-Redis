# TODO

## ds/dict

- [x] 定稿 `src/ds/dict.h` 接口
- [ ] 实现 `src/ds/dict.c`：增删改查、双表渐进式 rehash、迭代器、`dict_scan`、随机键
- [ ] 用 SipHash-1-2 替换 `dict.c` 中的临时简单哈希，并落实 `dict_set_hash_function_seed` / `dict_get_hash_function_seed` 的语义
- [ ] 接口实现完成后交由 test 子代理补充 `tests/unit/test_dict.py`
