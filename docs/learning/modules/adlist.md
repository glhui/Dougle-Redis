# adlist · 双向链表

## 一眼看懂

可以把它想成一队人。你能从两端加入、离开，也能拿着某个人的位置，找到前后的人。节点记住前后两个地址和一个值的地址。

例如队列是 `A ↔ B ↔ C`。从头数，位置 `0` 是 A。从尾数，位置 `-1` 是 C。把 C 移到队首后，队列变成 `C ↔ A ↔ B`。

**审核时请留意**　现有契约写了复制节点，也说有 `duplicate` 时要调用它。没有这个函数时，值是否共享、谁负责释放、两张表如何避免重复释放，还需要确认。下方示例不替你决定这些行为。

[查看契约](../../../specs/adlist.md) · [查看头文件](../../../src/ds/adlist.h) · [术语表](../GLOSSARY.md)

## 选读

<details>
<summary>list_index</summary>

给定 `A ↔ B ↔ C`，从头数和从尾数两套编号指向同一批节点。

| 调用 | 走法 | 结果 |
| --- | --- | --- |
| `list_index(list, 0)` | 从 `head` 走 0 步 | A 所在的 `ListNode *` |
| `list_index(list, 2)` | 从 `head` 沿 `next` 走 2 步 | C 所在的 `ListNode *` |
| `list_index(list, -1)` | 从 `tail` 走 0 步 | C 所在的 `ListNode *` |
| `list_index(list, -2)` | 从 `tail` 沿 `previous` 走 1 步 | B 所在的 `ListNode *` |

返回的是 `ListNode *`，不是节点里的值；取值要再用 `list_get_node_value`。

之所以能从两端数，是因为 `List` 同时记着 `head` 和 `tail`，每个 `ListNode` 又同时有 `next` 和 `previous`：正数从 `head` 往 `next` 走，负数从 `tail` 往 `previous` 走，两个方向都是沿链直线前进，不需要额外索引，代价都是 O(n)。

边界：参数 `index` 是带符号 `long`，正向合法范围是 `0..len-1`，反向是 `-1..-len`。`list_index(list, 3)`、`list_index(list, -4)` 以及空链表上的任何调用都返回 `NULL`。两端起点不对称：`0` 是头节点，而 `-len` 才回到头节点；`len` 为 3 时 `-3` 指向 A。

</details>

<details>
<summary>两个字符串都是 Alice，为什么 list_search_key 可能找不到？</summary>

假设节点里的字符串和你拿来查找的字符串分别放在两个地址。它们都写着 Alice，但地址不同。

没有设置 `match` 时，链表比较的是地址，所以这次找不到。若你提供一个按字符串内容比较的 Callback，也就是让链表在比较时调用你给的函数，这次就可以匹配。

</details>

<details>
<summary>复制到第三个节点失败，list_duplicate 要清理什么？</summary>

假设你提供的 `duplicate` 为每个字符串申请独立内存。复制 A、B 成功，复制 C 时返回 `NULL`。

```text
原链表    A  ↔  B  ↔  C     保留
新链表    A′ ↔  B′    ×     此次复制失败
```

如果直接返回，调用者拿不到新链表，也就无法释放那两个节点。Rollback 指失败时撤销这次操作。这里要清理本次创建的节点、表和归副本所有的值，再返回 `NULL`。原来的 A、B、C 仍然有效。

要判断能不能释放值，先看 Ownership。谁拥有这块内存，谁就承担释放责任。只复制节点并不能证明节点指向的值也被复制了。

</details>

继续追问可以输入 `/learn-mod adlist 遍历时为什么可以删除当前节点`。
