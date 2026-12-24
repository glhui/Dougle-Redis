# Module Spec: `adlist` (`ds/adlist`)

## 1. 模块定位与契约头文件
- 头文件：`src/ds/adlist.h`
- 实现文件：`src/ds/adlist.c`
- 职责：通用双向链表与双向迭代器，支持自定义节点值复制（`duplicate`）、释放（`free`）与相等匹配（`match`）钩子。

## 2. 公开接口语义
- 生命周期：`list_create`（创建空链表）、`list_empty`（清空全部节点并调用 `free` 钩子，保留 `List` 头结构）、`list_release`（清空节点并释放 `List`）。
- 增删操作：`list_add_node_to_head`、`list_add_node_to_tail`、`list_insert_node`（按 `insert_after` 在指定节点前后插入）、`list_delete_node`（解链并按钩子释放节点值与节点）。OOM/分配失败返回 `NULL` 且不破坏原链表。
- 迭代器：`list_get_iterator`（`LIST_START_HEAD` / `LIST_START_TAIL`）、`list_iterator_next`（提前缓存下一节点，允许遍历期间删除当前节点）、`list_release_iterator`、`list_rewind`、`list_rewind_to_tail`。
- 复制与查找：`list_duplicate`（深拷贝链表；有 `duplicate` 钩子时调用钩子，钩子返回 `NULL` 则回滚释放已建副本并返回 `NULL`）、`list_search_key`（有 `match` 用 `match`，否则直接比较指针）、`list_index`（支持 `0..len-1` 正向索引与 `-1..-len` 反向索引，越界返回 `NULL`）。
- 旋转与合并：`list_rotate_tail_to_head`、`list_rotate_head_to_tail`、`list_join`（将 `other` 全部节点 O(1) 接到 `list` 尾部并将 `other` 置空）。

## 3. 约束与边界
- 统一使用 `memory/zmalloc.h` 管理内存；遵守无宏与 `.clang-tidy` 命名规则。
