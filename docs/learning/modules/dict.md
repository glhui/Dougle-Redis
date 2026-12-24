# dict · 按键找值

## 一眼看懂

字典让你用一个键找到对应的值。给用户 `alice` 记下分数 10，之后只要知道用户名就能查分。

再用 `dict_add` 给同一个人记 12 分，字典会拒绝重复添加。想改分数应当用 `dict_replace`。更新成功时它返回 `0`，这里的 `0` 表示覆盖了旧值。新增时返回 `1`。

**审核重点**　删除一个键时，要分清是否连同它占用的资源一起释放。`dict_unlink` 只把条目移出字典，之后还需要有人负责释放它。

哈希来源：`dict_gen_hash_function` / `dict_gen_case_hash_function` 原来用的是嵌在 `src/ds/dict.c` 里的私有 SipHash（`dict_siphash`、`dict_sipround` 等 static 函数）；本轮契约更新（`MOD-HASH-01` 起）已确认改用我们自己的 `util/siphash` 模块（`siphash` / `siphash_nocase`），16 字节种子仍由 dict 保管。Build 阶段落地前，代码里暂时还是内嵌实现；两份算法语义一致，切换前后同一输入的哈希值不变。

[契约](../../../specs/dict.md) · [头文件](../../../src/ds/dict.h)

## 选读

可以继续展开的话题：

- `/learn-mod dict 为什么 Rehash 分多次完成`
- `/learn-mod dict dict_delete 和 dict_unlink 的区别`
- `/learn-mod dict dict_gen_hash_function 的哈希从哪来，种子怎么参与`

### 主题速查

| 主题 | 一句话结论 |
| --- | --- |
| 写入：`dict_add` 重复添加、各写入接口区别 | `dict_add` 撞键返回 `DICT_ERR` 不改旧值；覆盖用 `dict_replace`；`dict_add_raw` / `dict_add_or_find` 只管条目，值由调用方填 |
| 写入：`dict_add_raw` 不填 `val` | 不填本身不是 UB；被读取或交给 `val_destructor` 时才变成 UB |
| 删除：`dict_unlink` / `dict_free_unlinked_entry` | 把“摘出条目”和“释放资源”拆成两步 |
| Rehash：触发与扩容 | 扩容、缩容都可能走 Rehash；契约未登记自动阈值，实现观察里插入路径会自动扩容 |
| Rehash：双 HT、预算、迁移过程 | 分批迁移控制延迟；不省内存峰值；跳空桶、桶内链表逐节点头插迁移 |
| 迭代：三种遍历方式 | 非安全迭代器、安全迭代器、游标扫描 `dict_scan` |
| 迭代：`fingerprint` 与 `dict_scan` | `fingerprint` 校验表结构有没有变；`dict_scan` 分片扫描、扩缩容不漏扫 |
| 哈希：来源与种子 | 原来内嵌在 `dict.c`，契约已改为委托 `util/siphash`（`MOD-HASH-01` 起），种子归 dict 保管 |

### 写入与更新

<details><summary>dict_add 重复添加同一个键会怎样？</summary>

先看一个例子。字典里已经有 `alice -> 10`：

- 调用 `dict_add(d, "alice", 12)`：返回 `DICT_ERR`，字典里仍然是 `alice -> 10`，不会自动改成 `12`。
- 如果你就是想更新，调用 `dict_replace(d, "alice", 12)`：返回 `0`，表示这次覆盖了旧值（契约规定覆盖时会释放旧值）；如果原来没有这个键，则新增并返回 `1`。

原因是 `dict_add` 的语义是“只做新增”。当键已经存在时，它用 `DICT_ERR` 告诉调用方“这次没插进去”，而不是静默覆盖旧值。这样调用方能明确区分“新建成功”和“键冲突”，避免无意中丢掉原来的值。

边界：`dict_add` 不负责更新。需要“有则更新、无则新增”时用 `dict_replace`；需要拿到已有条目或新建条目时可看 `dict_add_or_find`（以 `specs/dict.md` 与 `src/ds/dict.h` 为准）。

</details>

<details><summary>DictAdd、DictAddRaw、DictAddOrFind、Dict、DictReplace 之间有什么区别？</summary>

先对齐名字。按 `src/ds/dict.h`，接口实际叫 `dict_add`、`dict_add_raw`、`dict_add_or_find`、`dict_replace`；你写的 `DictAddRow` 对应 `dict_add_raw`，`Dict` 是字典结构类型本身，不是写入接口。

用同一个例子看四种调用。假设字典里已有 `alice -> 10`，现在处理 `alice` 和 `bob`：

- `dict_add(d, "bob", 20)`：新键插入成功，返回 `DICT_OK`（`0`）。
- `dict_add(d, "alice", 12)`：键已存在，返回 `DICT_ERR`（`1`），旧值 `10` 不变。
- `dict_replace(d, "bob", 20)`：新键插入，返回 `1`；`dict_replace(d, "alice", 12)`：覆盖旧值并释放旧值，返回 `0`。
- `dict_add_raw(d, "alice", &existing)`：不传 `val`，也不覆盖；键已存在时把已有条目交给 `existing`，不新建槽位。若传 `"bob"`，则在底层插入槽位并返回这个新 `DictEntry *`。
- `dict_add_or_find(d, "alice")`：找到已有条目就直接返回它；若传 `"bob"`，则新建条目再返回。`DictEntry *` 拿到手后，调用方自己决定怎么填值（头文件提供了 `dict_set_val`、`dict_set_u64`、`dict_set_s64`、`dict_set_double`）。

原因：这几个接口分层不同。`dict_add` 和 `dict_replace` 是“连键带值一起写”的便捷入口，区别在于遇到重复键时前者报错、后者覆盖；`dict_add_raw` 和 `dict_add_or_find` 只管键和条目，把赋值的时机留给调用方，适合先占住条目、再计算或写入复杂的值。

边界：注意两者返回值含义正好相反。`dict_add` 用 `DICT_ERR`（`1`）表示键冲突，成功是 `0`；`dict_replace` 用 `1` 表示新增、`0` 表示覆盖，两个 `0` 都不是“失败”。另外覆盖旧值时释放旧值由 `dict_replace` 负责；通过 `dict_add_raw` / `dict_add_or_find` 自己改值时，旧值的释放也要调用方按 `DictType` 的 `val_destructor` 契约处理。接口语义以 `specs/dict.md` 和 `src/ds/dict.h` 为准。

</details>

<details><summary>dict_add_raw 返回后不填 val 会怎样？</summary>

先看一个例子。新键 `"bob"` 走一遍：

```c
DictEntry *de = dict_add_raw(d, "bob", &existing);
// 不写 de->v.val，随后调用 dict_delete(d, "bob") 或 dict_release(d)
```

`de` 已经挂在字典的槽位上，`dict_find(d, "bob")` 能查到它，但 `v` 里的 `val` / `u64` / `s64` / `d` 还是未写入的状态。

原因：契约和 `src/ds/dict.h` 都没有承诺 `v` 会被初始化为零，所以不能假设它等于 `NULL`。严格地说，不填 `val` 这个动作本身还不是 Undefined Behavior（未定义行为，即 C 标准不再约束结果的动作）；一旦读取这个不确定的值、把它当指针解引用，或者在删除、覆盖、释放时由 `val_destructor` 收到它，就会变成 Undefined Behavior，常见后果是乱码或崩溃。

边界：正确顺序是拿到 `DictEntry *` 后立刻填 `v`（例如 `dict_set_val`、`dict_set_u64`），再让其他可能遍历或释放字典的操作发生。若键原本已存在，`dict_add_raw` 交回的是 `existing` 里的旧条目，不涉及新建条目，也就没有新槽位的值需要填。实现观察（`src/ds/dict.c` 第 470–475 行）：`dict_add_raw` 用 `zmalloc` 分配条目，没有把 `v` 清零，确认了不能靠“碰巧是 `NULL`”兜底。

</details>

### 删除与释放

<details><summary>dict_unlink dict_free_unlinked_entry 这两个函数是在干嘛？</summary>

它们把“删除一个键”拆成两步：先摘出条目，再释放资源。假设字典里有 `alice -> "Alice"`，key 和 value 都是独立分配的内存。

一步到位用 `dict_delete(d, "alice")`：从字典摘掉条目，同时释放 key、value 和条目本身，找不到键返回 `DICT_ERR`。

拆成两步则是：

```c
DictEntry *he = dict_unlink(d, "alice");  // 只把条目移出字典
// 这时 dict_find(d, "alice") 已找不到，但 he->key 与 he->v.val 仍然有效
dict_free_unlinked_entry(d, he);          // 再释放这个条目的资源
```

前后对照的是 Ownership（谁负责让资源保持有效、最后又由谁释放）：

```text
unlink 前：字典持有条目 → key / value
unlink 后：字典不再持有 → 调用方通过 he 持有 → 仍需调用 dict_free_unlinked_entry 释放
```

原因：有些场景不希望在“从字典移除”的同一刻就销毁值。比如调用方想先把 value 指针交给别的结构保存，或先完成回调、解锁，再释放。`dict_unlink` 只切断索引关系，把释放的时机和方式交给调用方；`dict_free_unlinked_entry` 则是配套的第二半，按 `DictType` 的 destructor 收尾（头文件提供了 `dict_free_key`、`dict_free_val`）。

边界：拆开之后，调用方必须负责最后释放，忘了就会 Memory Leak（分配的内存不再使用也没有被释放）；同样不能把 `he` 仍挂在字典里时就去释放它，否则字典会留下悬空指针。`specs/dict.md` 对 `dict_unlink` 只登记了“解链不释放”，对 `dict_free_unlinked_entry` 只列了函数名；实现观察（`src/ds/dict.c` 第 508–515 行）：`dict_free_unlinked_entry` 依次调用 `dict_free_key`、`dict_free_val`、`zfree(he)`；未找到时 `dict_unlink` 返回 `NULL`（第 502–506 行经由 `dict_generic_delete`）。契约仍未逐条写明这些细节，可用 `/plan-mod dict` 补契约。

</details>

### Rehash 与扩容

<details><summary>什么时候会触发 Rehash？Rehash 是不是必定伴随着扩容？</summary>

Rehash 指表的容量规则变化时，为新表重新计算位置并逐个迁移旧条目。先看两个例子：

- 调用 `dict_expand(d, 16)`：为 `ht[1]` 准备 16 个槽位（容量按 2 的幂向上取），然后分批把 `ht[0]` 的条目迁过去。这是扩容型 Rehash。
- 调用 `dict_resize(d)`：按当前条目数重新决定 `ht[1]` 的大小，容量可以比原来小，同样要分批迁移。这是缩容或重整型 Rehash，不是扩容。

所以 Rehash 不必定伴随扩容。它只是“从 `ht[0]` 迁到 `ht[1]`”这套机制；表变大还是变小由发起者决定。

原因：键的位置由哈希函数对表大小取模得到，表大小一变，键就必须重新安放。无论变大还是变小，都没法一次搬完而不卡住调用者，因此契约登记的是渐进式 Rehash：`dict_rehash(d, n)` 最多推进 `n` 个非空桶（允许最多跳过 `n * 10` 个空桶），仍有数据待迁移时返回 `1`，完成返回 `0`；`dict_rehash_milliseconds` 按时间预算推进。

边界与契约范围：

- `dict_is_rehashing(d)` 用 `rehashidx != -1` 判断是否在迁移中；期间 `dict_slots` 为 `ht[0].size + ht[1].size`，`dict_size` 为两个表已用条目之和。
- 存在活跃安全迭代器（`d->iterators > 0`）时，契约登记暂停单步自动迁移；契约未把显式 `dict_rehash` 列入暂停规则（实现观察：`dict_rehash` 也不检查 `d->iterators`）。
- 契约只登记了 `dict_expand`（最小初始容量 `DICT_HT_INITIAL_SIZE = 4`）和 `dict_resize` 的行为，没有登记插入新键时自动扩容或删除后自动缩容的触发阈值。实现观察（`src/ds/dict.c` 第 98–119 行）：插入路径 `dict_add_raw` → `dict_key_index` → `dict_expand_if_needed`，空表按 4 建表，`used >= size` 且（`s_can_resize != 0` 或 `used / size > 5`）时按 `used * 2` 扩容；`dict_resize`（第 384–393 行）显式调用且 `s_can_resize == 0` 时会拒绝，本文件内未见自动缩容调用。契约未登记这些阈值。

</details>

<details><summary>通过两个 HT 来实现扩容的好处有哪些？为什么不在原地分配一块新的内存一次性扩容？</summary>

先看一个例子：字典里有 100 万个键，现在要扩容。

两个 HT（`ht[0]` / `ht[1]`）的前后对照：

```text
开始：ht[0] = 旧表（4 桶，100 万条目）   ht[1] = 空        rehashidx = 0
中途：ht[0] = 尚未搬走的桶               ht[1] = 已搬入的桶  查询看两个表，新键只进 ht[1]
结束：释放 ht[0]，ht[1] 成为新的 ht[0]                      rehashidx = -1
```

迁移按桶分批推进。`dict_rehash(d, n)` 一次最多处理 `n` 个非空桶（可跳过最多 `n * 10` 个空桶），`dict_rehash_milliseconds` 按时间预算推进；没搬完返回 `1`，搬完返回 `0`。

换成“分配一块新内存，一次性把 100 万个键搬过去”会带来这些后果：

- 一次调用要完成全部重算和搬迁，这期间字典不能服务查询。在单线程事件循环里，所有其他请求都要等它结束，产生明显的延迟尖峰（Stop-the-world，暂停其他操作）。
- 耗时无法切分，也就不存在 `dict_rehash_milliseconds` 这种按毫秒控制进度的做法。
- 旧的 `DictEntry *` 和遍历位置会随旧表释放而失效。双 HT 配合安全迭代器可以避开这一点：契约登记了存在活跃安全迭代器（`d->iterators > 0`）时暂停单步自动迁移，还有 `dict_scan` 的反向二进制游标保证扩缩容期间已存在键不漏扫。
- 只做 `realloc` 也不够：容量变了，`sizemask` 就变了，每个键的桶位置必须按新表重算，不是把内存字节原样搬过去就能用；而 `realloc` 本身也可能触发整块内存复制，同样是一次长暂停。

原因：双 HT 把“容量变化”从一次全量操作拆成了可增量、可按预算推进、可与查询和迭代共存的过程。

边界：双 HT 不省内存峰值。迁移期间 `ht[0]` 与 `ht[1]` 同时存在，`dict_slots` 就是两个表槽位之和；一次性换表同样需要旧表和新表短暂共存。它换来的是可控的延迟和稳定的引用/游标，而不是更少的内存。实现观察（`src/ds/dict.c` 第 743–754 行、第 98–111 行）：迁移时条目是原地复用节点，插入路径的自动扩容规则见上一段；这些在契约中仍未登记，契约层面以 `specs/dict.md` 与 `src/ds/dict.h` 为准。

</details>

<details><summary>dict_rehash 为什么按 n 个非空桶和 n * 10 个空桶计预算？返回 1 和 0 是什么意思？</summary>

先看一步步跑的例子。假设 `ht[0]` 有 16 个桶，游标 `rehashidx` 从 0 开始，调用 `dict_rehash(d, 1)`，所以非空桶预算是 `1`，空桶上限是 `1 * 10 = 10`：

```text
桶 0   空   → 跳过（已跳过 1 个，上限 10）
桶 1   有 3 个条目 → 迁移它们（非空桶用了 1 个，预算用完）
                   → 停下来，游标停在这次扫描结束的位置
```

下次再调用时，从游标停下的地方继续。如果换成一段稀疏区域：

```text
桶 2~11  连续 10 个空桶 → 跳过 10 个就用完空桶上限，必须停下
                        → 哪怕一个非空桶都没遇到，也不能继续扫
```

原因：迁移要同时控制两种成本。真正费时的是非空桶——里面的条目要重算哈希、挂到 `ht[1]` 的新桶，所以预算按“最多 `n` 个非空桶”算，让每次调用的实际搬运动作可预期。但空桶也不是零成本：如果允许一路无限扫下去，稀疏表（很多空桶、少量条目）里一次调用会扫描很久；反过来，若遇到空桶就立刻停，又要调用极多次才能往前挪。于是再加一条“最多跳过 `n * 10` 个空桶”，给空转也封了顶。

再看返回值，它表示“迁移是否结束”，不是“调用是否成功”：

- 返回 `1`：`ht[0]` 还有没搬完的数据，需要继续调用。
- 返回 `0`：全部迁移完成，双表阶段结束。

所以它可以当循环条件用，例如反复调用直到返回 `0`；`dict_rehash_milliseconds` 也是按时间预算做同样的事。这里容易和别处混淆：`DICT_ERR`（`1`）在 `dict_add` 里是报错，而 `dict_rehash` 的 `1` 只是“还有活没干完”，不是失败。

边界：契约登记了这两条预算和返回语义，但没有登记系数 `10` 的由来，也没有登记 `n <= 0` 或每次调用后 `rehashidx` 的精确落点；不要把这些当成契约承诺。存在活跃安全迭代器（`d->iterators > 0`）时，暂停的是单步自动迁移，显式调用 `dict_rehash` 不在契约的暂停规则内。实现观察（`src/ds/dict.c` 第 729–764 行）：`int empty_visits = n * 10;`，外层 `while (n > 0 && d->ht[0].used != 0)` 开头先 `n--`，再进入跳空桶的内层循环；空桶额度减到 0 即 `return 1`；全部迁完后释放旧表、`rehashidx = -1` 并 `return 0`。系数 `10` 的取值缘由契约与代码注释都没有说明；需要补写契约可用 `/plan-mod dict`。

</details>

<details><summary>我对 dict_rehash 的理解对吗？ht[0] 和 ht[1] 底层是数组还是链表？</summary>

先按 `src/ds/dict.h` 看底层结构，是「指针数组 + 桶内链表」：

```text
DictHT
  table : DictEntry *[size]        // 数组，size 为 2 的幂，sizemask = size - 1
    [0] NULL                       // 空桶
    [1] entryA -> entryB -> NULL   // 桶内用 DictEntry.next 串成单向链表
    [2] NULL
DictEntry { void *key; union { val / u64 / s64 / d } v; DictEntry *next; }
```

数组负责按 `hash_function(key) & sizemask` 直接定位桶，链表负责把落到同一桶的多个条目挂在一起（解决哈希冲突）。

再用 `dict_rehash(d, 1)` 对照你的理解：

- “从 `ht[0]` 往 `ht[1]` 搬，每次调用决定推进多少”——对。编号按头文件是 `ht[0]` → `ht[1]`。
- “空桶要跳过”——对，但要说清空桶是什么：它是 `table[i] == NULL`，即没有任何条目落在这个下标，不是“没有哈希值”。每个键都有哈希值，只是计算出的下标没落到那里。
- “跳过 `n * 10` 个是为了防止一直查不到有数据的地方”——方向接近，但更准确的说法是给空扫封顶：一次调用最多扫 `10n` 个空桶就停，控制单次耗时。即使后面仍是大片空区，它也会停下并保留游标，下次接着扫，整个 `ht[0]` 最终会被走完，不会“卡住找不到”。
- “决定迁移几个”——单位是非空桶的个数，不是条目个数。一个非空桶里可能挂着好几个 `DictEntry`，处理这个桶时它们会按 `ht[1]` 的 `sizemask` 重新分桶。

原因：把这两种预算分开，是为了分别限制“真正搬运动作”和“寻找下一个非空桶的空扫”，让每次调用都有可控的上限。

边界：以上结构来自公开头文件 `src/ds/dict.h` 与 `specs/dict.md`。实现观察（`src/ds/dict.c` 第 743–754 行）：迁移时 `DictEntry` 节点原地复用，只改 `next` 指针，不重新分配；系数 `10` 的由来契约未登记。

</details>

<details><summary>有活跃迭代器时 Rehash 还能开始吗？_dict_rehash_step、dict_rehash、dict_rehash_milliseconds 是什么关系？</summary>

先看一个具体场景，观察 `d->iterators` 的前后变化：

```text
dict_get_safe_iterator(d)   → iter->safe = 1，d->iterators 仍为 0
首次 dict_next(it)          → d->iterators: 0 → 1   （单步自动迁移暂停）
dict_release_iterator(it)   → d->iterators: 1 → 0   （单步自动迁移恢复）
```

契约登记的规则是：存在活跃安全迭代器（`d->iterators > 0`）时，暂停单步自动迁移 `_dict_rehash_step`。注意这里有两个限定词——「安全迭代器」和「自动单步」。

三个名字的关系：

- `_dict_rehash_step`：契约里的名字，指内部的单步自动迁移；实现中对应 `dict_rehash_step`（无前导下划线），没有出现在公开头文件 `src/ds/dict.h` 里。它每步只推进一点点，由字典内部的常规操作顺带触发。
- `dict_rehash(d, n)`：公开的显式推进接口，一次最多迁移 `n` 个非空桶、最多跳过 `n * 10` 个空桶；还有数据未迁返回 `1`，迁完返回 `0`。
- `dict_rehash_milliseconds(d, ms)`：公开的按时间预算推进接口，参数 `ms` 是毫秒数，和 `dict_rehash` 按桶数 `n` 控制形成对照，适合在不允许长时间阻塞的场景里按时间片分批迁移。

原因：安全迭代器遍历时依赖条目还留在 `ht[0]` 的原位置上；如果遍历途中自动把条目搬到 `ht[1]`，就可能漏扫或重复扫。所以契约把自动单步停下来，等迭代器释放再继续。

直接回答你的两个问题：

- 「操作过程中发现有活跃安全迭代器怎么办」：契约登记的处置是暂停单步自动迁移 `_dict_rehash_step`，不是报错，也不是拒绝这次操作。查找、插入、删除照常进行，只是自动搬桶先不发生；等 `dict_release_iterator` 让 `d->iterators` 回到 `0`，自动单步恢复。
- 「有活跃安全迭代器时能不能开始 `dict_rehash`」：契约没把这件事写清，要分两种情形。「新开一轮 Rehash」（例如调 `dict_expand` 分配 `ht[1]`、让 `rehashidx != -1`）与 `iterators` 的关系契约完全没有登记，所以不能从契约断言「能」或「不能」。「显式调用 `dict_rehash(d, n)` 推进已经在进行的迁移」不在自动单步的暂停规则内，但契约也没有登记 `iterators > 0` 时它的具体行为。按安全迭代器存在的原因，在这个窗口主动搬桶会破坏遍历依赖的稳定性，因此应等迭代结束再推进。

实现观察（`src/ds/dict.c`，当前 `dict` 的 `verify=PASS`）：

- 调用方向和你猜的相反：`dict_rehash_step`（第 35–39 行）只在 `d->iterators == 0` 时调用 `dict_rehash(d, 1)`；`dict_rehash`（第 729–764 行）不调用 `dict_rehash_step`，也不检查 `d->iterators`。所以 `dict_rehash` 内部并没有“发现活跃迭代器再决定怎么办”的判断。
- 自动单步由常规操作顺带触发：`dict_find`（第 400 行）、`dict_add_raw`（第 463 行）、`dict_generic_delete`（第 148 行）、`dict_get_random_key`（第 584 行）、`dict_get_some_keys`（第 626 行）都在 `dict_is_rehashing(d)` 为真时调 `dict_rehash_step(d)`。
- `dict_rehash_milliseconds`（第 766–776 行）循环调用 `dict_rehash(d, 100)`，每次累加 `rehashes += 100`，当 `dict_mstime() - start > ms` 时跳出；它返回的是累计尝试的桶预算数（100 的倍数），不是 `dict_rehash` 那种 `1` / `0` 完成标志。
- `dict_expand`（第 362–382 行）和 `dict_resize`（第 384–393 行）也都不检查 `d->iterators`。实现里拦截只发生在 `dict_rehash_step` 这一层，显式开启或推进 Rehash 并不会因 `iterators > 0` 被自动挡住。
- `dict_get_safe_iterator`（第 529–533 行）只把 `iter->safe = 1`；真正递增 `d->iterators` 是 `dict_next`（第 539–545 行）第一次遍历 `ht[0]` 时，`dict_release_iterator`（第 568–577 行）负责递减。`dict_get_iterator` 不递增 `d->iterators`，而是记录 `fingerprint` 并在释放时断言。

边界：契约写作 `_dict_rehash_step`，实现函数名为 `dict_rehash_step`，属于命名差异；上面关于“有活跃迭代器时能否开启或显式推进”的空白，实现给出了上述行为，但契约仍未登记。要让契约与实现对齐，请用 `/plan-mod dict`，本次不改契约或状态。

</details>

<details><summary>dict_rehash 里空桶和链表的迁移过程是怎么走的？（配示意图）</summary>

以下为实现观察，位置 `src/ds/dict.c` 第 729–764 行（`dict_rehash`）。

先看一个小例子。`ht[0]` 有 4 个桶（`sizemask = 3`），`ht[1]` 有 8 个桶（`sizemask = 7`），`rehashidx = 0`：

```text
初始：
ht[0].table: [0]=NULL   [1]=A -> B -> C   [2]=NULL   [3]=D
ht[1].table: 全部 NULL
ht[0].used = 4, ht[1].used = 0
```

调用 `dict_rehash(d, 1)`，`empty_visits = 1 * 10 = 10`：

```text
① 桶 0 是 NULL → 空桶，只做 rehashidx++（0 → 1）、empty_visits--；used 不变

② 桶 1 非空：de = A，进入内层 while（一次搬完整条链表）
   - A：先存 next_de = B；h = hash(A) & 7，假设 h=5
        A->next = ht[1][5]（NULL）; ht[1][5] = A
   - B：先存 next_de = C；假设 h=2
        B->next = ht[1][2]（NULL）; ht[1][2] = B
   - C：先存 next_de = NULL；假设 h=5
        C->next = ht[1][5]（现在是 A）; ht[1][5] = C   → 新桶 5 变成 C -> A
   每搬一个节点：ht[0].used--、ht[1].used++

③ 内层结束：ht[0].table[1] = NULL；rehashidx 1 → 2

结果：
ht[0].table: [0]=NULL   [1]=NULL   [2]=NULL   [3]=D
ht[1].table: [2]=B      [5]=C -> A
ht[0].used = 1, ht[1].used = 3 → 还有数据，返回 1
```

空桶怎么处理：

- 空桶就是 `ht[0].table[rehashidx] == NULL`，里面没有条目。跳过时只移动游标 `rehashidx`，并把 `empty_visits` 减一，不碰任何链表和 `used`。
- `empty_visits` 初值是 `n * 10`。如果连续空桶把额度耗尽，函数直接返回 `1`，游标停在当前位置，下次调用从这里接着找。
- 当 `ht[0].used == 0` 时，收尾：`zfree(ht[0].table)`、`ht[0] = ht[1]`、重置 `ht[1]`、`rehashidx = -1`，返回 `0`。

链表怎么处理：

- 每个节点按 `hash(de->key) & ht[1].sizemask` 重新算新桶下标。原来在同一个旧桶里的 `A`、`B`、`C`，因为新表的 `sizemask` 变了，可能分散进 `ht[1]` 的不同桶（上例里 B 去了桶 2，A、C 去了桶 5）。
- 插入方式是头插：`de->next = ht[1].table[h]; ht[1].table[h] = de;`。所以先搬的 A 在后，后搬的 C 变成桶 5 的新头。同一个新桶里节点的相对顺序可能和旧链表相反。
- 必须先保存 `next_de = de->next`，再改写 `de->next`；因为改写会把旧链断开，不提前存就拿不到下一个节点了。

为什么这么写：头插是 O(1)，不用遍历 `ht[1]` 的桶；内层 while 一次性把整条旧链表搬完，所以不会出现“同一个旧桶一半还在 `ht[0]`、一半已在 `ht[1]`”的中间状态，最后直接把旧槽位置 `NULL` 即可。节点本身是原地复用的，只改 `next` 指针，不重新分配 `DictEntry`。

边界：内层跳空桶的循环没有显式检查 `rehashidx` 是否越过 `ht[0].size`，它依赖外层条件 `ht[0].used != 0`（保证后面还有非空桶）以及 `empty_visits` 的截断；`dict_rehash` 本身不检查 `d->iterators`（见上一段实现观察）。

</details>

### 遍历与扫描

<details><summary>非安全迭代器、安全迭代器、游标扫描这三种遍历方式有什么区别？</summary>

假设字典里有 `alice -> 10`、`bob -> 20`、`carol -> 30`，看三种遍历的调用形态：

```c
// 1) 非安全迭代器
DictIterator *it = dict_get_iterator(d);
DictEntry *he;
while ((he = dict_next(it)) != NULL) { /* 用 he */ }
dict_release_iterator(it);              // 释放时校验 fingerprint

// 2) 安全迭代器：接口形态相同，入口换成下面的
DictIterator *it2 = dict_get_safe_iterator(d);   // 活跃期间 d->iterators 递增
... dict_next(it2) ... dict_release_iterator(it2);

// 3) 游标扫描：没有迭代器对象，游标由调用方自己保存
unsigned long cursor = 0;
do {
    cursor = dict_scan(d, cursor, fn, bucketfn, privdata);
} while (cursor != 0);
```

三种方式的区别：

- 非安全迭代器 `dict_get_iterator`：拿一个 `DictIterator`，用 `dict_next` 逐条目返回，最后 `dict_release_iterator` 释放。它不递增 `d->iterators`，因此不阻止单步自动 Rehash；契约登记的保障是释放时校验 `fingerprint`（`DictIterator` 里记录的表结构摘要），用来发现迭代期间表结构被改坏。
- 安全迭代器 `dict_get_safe_iterator`：同样用 `dict_next` / `dict_release_iterator`。契约登记它会递增 `d->iterators`，而存在活跃安全迭代器时单步自动迁移暂停，因此遍历期间 `ht[0]` 不会被自动搬家，适合遍历窗口较长、期间还可能有字典操作的场景。
- 游标扫描 `dict_scan`：函数式接口，调用方保存 `cursor` 并反复传入，每次返回下一次的游标；字典调用回调 `fn(privdata, de)` 处理条目、`bucketfn(privdata, &bucketref)` 处理桶引用。契约登记它采用 Redis 反向二进制位游标遍历，保证扩缩容期间已存在键不漏扫，所以可以在 Rehash 进行中持续扫描。

差异对照：

| 方式 | 入口 | 游标/位置状态 | 对自动 Rehash | 契约要点 |
| --- | --- | --- | --- | --- |
| 非安全迭代器 | `dict_get_iterator` | `DictIterator` 对象 | 不阻止 | 释放时校验 `fingerprint` |
| 安全迭代器 | `dict_get_safe_iterator` | `DictIterator` 对象 | 活跃期间暂停单步自动迁移 | 递增 `d->iterators` |
| 游标扫描 | `dict_scan` | 调用方保存的 `cursor` | 可共存，扩缩容不漏扫 | 反向二进制位游标 |

原因：前两者是“停在原地逐条目取”的对象式迭代，区别在于是否用 `d->iterators` 换取 Rehash 暂停；`dict_scan` 是“每次从游标出发取一批就返回”的分片式扫描，靠游标算法容忍扩缩容，适合长时间、不能阻塞的场景。`dict_get_random_key` 和 `dict_get_some_keys` 是按契约列在迭代与扫描下的随机取样接口，不是遍历。

边界：契约没有登记 `dict_get_safe_iterator` 递增 `d->iterators` 的精确时机、`fingerprint` 校验失败时的处理方式，以及 `dict_scan` 游标起止（例如 `0` 开始、回到 `0` 结束）的逐条约定；实现观察的细节见下一段；契约层面以 `specs/dict.md` 和 `src/ds/dict.h` 的公开声明为准。

</details>

<details><summary>fingerprint 指什么、校验的是什么？dict_scan 游标扫描有什么作用（举例）？</summary>

先看 fingerprint 的例子。用非安全迭代器 `dict_get_iterator` 遍历 `alice -> 10`、`bob -> 20` 时，走到一半字典发生了扩容（`ht[0]` 换成新表、`size` 和 `used` 都变了）：

```text
开始迭代           dict_next 第一次调用：记录 fingerprint = F1
遍历期间扩容       表结构变了 → 现在算出的 fingerprint = F2 ≠ F1
dict_release_iterator → 校验发现不一致 → 断言失败（assert）
```

fingerprint 是什么：它是字典表结构的一个摘要值。实现在 `src/ds/dict.c` 第 49–66 行（`dict_fingerprint`）：把 `ht[0]` 和 `ht[1]` 各取 3 个字段——`table` 指针、`size`、`used`，共 6 个数做混合运算，得到一个 `long long`。它校验的不是每个键值对的内容，而是「迭代期间表结构有没有被改动」。

具体挂在哪个时机（实现观察，`src/ds/dict.c` 第 539–545 行、568–577 行）：

- 非安全迭代器在 `dict_next` 第一次真正遍历时把当时的摘要写进 `iter->fingerprint`。
- `dict_release_iterator` 时如果迭代器确实走过（不是从未调过 `dict_next`），就重新算一次并与记录值比较；不相等说明迭代期间结构变了。安全迭代器不做 fingerprint 校验，它是靠 `d->iterators` 计数换取自动迁移暂停。

契约原文只写「释放时校验 `fingerprint`」，上面的摘要内容与时机是实现观察；当前 `dict` 的 `verify=PASS`，契约未变。

再看游标扫描的例子。字典 4 个桶（`sizemask = 3`）里有 `alice`、`bob`、`carol`。游标按反向二进制位递增，顺序是：

```text
cursor: 0 → 2 → 1 → 3 → 0
每次调用 dict_scan(d, cursor, fn, NULL, privdata)：
  扫桶 cursor & 3（例如 0 就扫桶 0），对该桶链表每个条目调用 fn(privdata, de)
  返回下一个 cursor
返回 0 表示这一轮扫完了
```

作用有两个：

- 分片遍历：不用一次把整个字典走完，调用方每次拿一个小桶、返回一个 cursor 后可以去做别的（例如处理客户端请求），之后再拿着 cursor 继续。适合大字典、不能长时间阻塞的场景。
- 容忍扩缩容：遍历中途发生 Rehash（比如 4 桶扩到 8 桶，或缩回去），游标的位反转变换保证原本已经存在的键仍然会被扫到，契约登记的正是「扩缩容期间已存在键不漏扫」。实现上双表阶段会同时扫较小表和较大表对应的桶直到两者游标对齐（`src/ds/dict.c` 第 671–727 行）。

边界：契约承诺的是「不漏扫」，没有写同一键在扩缩容期间会不会被重复扫到；游标是按位反转编码的进度，不能拿它算「扫了百分之几」；`0` 起止是常见调用约定，契约未逐条写明。刚才的 fingerprint 摘要字段与 assert 行为同理，属于实现观察而非契约逐条约定。

</details>
