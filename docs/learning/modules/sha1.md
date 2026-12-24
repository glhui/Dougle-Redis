# sha1 · 把任意字节变成 160 位摘要

## 一眼看懂

SHA-1 把任意长度的字节序列算成固定 20 字节的摘要。相同输入总是得到相同摘要，摘要不能还原出原文；Redis 5 用它给 Lua 脚本内容生成身份标识。

一个例子：对 `"abc"` 调用 `sha1_init`、`sha1_update(..., "abc", 3)`、`sha1_final`，得到 `a9993e364706816aba3e25717850c26c9cd0d89d`。如果把 `"abc"` 拆成 `"ab"` 和 `"c"` 两次 `sha1_update`，结果相同。

**审核重点**　需要你决定两处边界：`len == 0` 时是否允许传 `NULL` 作为 `data`，以及非法空指针是调用方前置条件还是运行时检查。

[契约](../../../specs/sha1.md) · [头文件](../../../src/util/sha1.h)

## 选读

可以继续展开的话题：

- `/learn-mod sha1 为什么 init/update/final 要拆成三步`
- `/learn-mod sha1 update 如何处理跨 64 字节块的输入`
- `/learn-mod sha1 摘要和校验和有什么区别`

<details><summary>为什么 init/update/final 要拆成三步</summary>

假设服务从网络接收一段 100 MB 数据，每次只收到 4 KB，不能先把 100 MB 全部拼进一块内存再算摘要。调用方式可以是：

```c
Sha1Context ctx;
sha1_init(&ctx);
while (收到一块) {
    sha1_update(&ctx, buf, len);
}
sha1_final(&ctx, digest);
```

三步各自负责固定的阶段：

- `sha1_init` 把上下文置为 SHA-1 的已知初始状态，消息长度归零（契约 `MOD-03`）。
- `sha1_update` 把本次收到的字节按调用顺序接在已有数据后面；内部继续处理完整块，只保留当前状态和还没凑满一块的尾部，因此内存占用固定，不随总输入增长（`MOD-02`、`MOD-05`）。
- `sha1_final` 表示消息到此结束，追加 SHA-1 规定的 padding 和总长度，输出 20 字节摘要，并把上下文清零（`MOD-10`、`MOD-11`、`MOD-12`）。

换成只提供一次性 `sha1(data, len, digest)` 会怎样：调用者必须先拿到一整段连续输入。处理网络流时要自己把全部数据缓存在内存里，内存随消息增长；也无法边读边算，收到一块就推进一块。

如果少了其中一步：没有 `init`，上下文没有确定的起点，结果不可预测；没有 `final`，就没有明确时机知道“消息结束”，而 padding 必须依赖总长度并且只能追加一次。把结束动作单独做成 `final`，也让“之后不能再追加”成为清晰边界。

边界：多次 `update` 的切分位置不影响结果，但调用顺序决定数据顺序（`MOD-05`、`MOD-19`）；`final` 之后必须重新 `init` 才能再次使用上下文（`MOD-13`）；`len == 0` 能否传 `NULL` 仍是 `MOD-08` 的待确认项。

</details>

<details><summary>为什么 sha1_final 之后要把上下文清零？</summary>

先看一个例子。假设 `Sha1Context` 里还残留着上一条消息的最后几个字节：

```c
sha1_update(&ctx, password, password_len);
sha1_final(&ctx, digest);
// 如果不清零，ctx.buffer 里仍留着 password 的片段
```

`sha1_final` 把上下文清零，是在做三件事：

- **正确性**：单次摘要已经算完，不清零不会影响这一次的 `digest`。
- **安全性**：`buffer` 里可能残留原文片段，`count` 里残留消息长度；清零能缩短敏感数据留在内存里的时间。
- **误用难度**：不清零时，上下文看起来还像“可用状态”，一旦忘了重新 `sha1_init`，就会从旧状态继续算，得到一个看似正常、实际错误的结果；清零后更容易暴露问题。

如果不清零，后果可以这样对比：

| 层面 | 后果 |
| --- | --- |
| 正确性 | 本次摘要仍正确，因为摘要已经在 `final` 里算完 |
| 安全性 | `buffer` 残留原文片段，`count` 残留消息长度，有泄露风险 |
| 误用难度 | 忘记 `init` 就复用时，会基于旧状态继续算，错误更隐蔽 |

一个现实案例可以说明“崩溃 + core dump”为什么会放大这类风险。2025 年，Qualys TRU 披露了 Linux 崩溃处理器 Apport 和 systemd-coredump 的两个本地信息泄露漏洞（`CVE-2025-5054`、`CVE-2025-4598`）：攻击者可以诱导一个 SUID 程序崩溃，让生成的 core dump 落到可读取的位置，从中拿到 `/etc/shadow` 里的 password hash。这个案例不是 SHA-1 特有的，但它说明同一件事——**只要敏感字节还留在进程内存里，程序一旦崩溃，core dump 就可能把它们带出进程**。

契约对应：`MOD-12` 要求 `sha1_final` 返回后整个 `Sha1Context` 清零；`MOD-13` 要求之后必须重新 `sha1_init` 才能继续使用。参考案例：[Qualys TRU: CVE-2025-5054 / CVE-2025-4598](https://blog.qualys.com/vulnerability-threat-research/2025/05/29/qualys-tru-discovers-two-local-information-disclosure-vulnerabilities-in-apport-and-systemd-coredump-cve-2025-5054-and-cve-2025-4598)。

</details>

<details><summary>sha1_final 之后 Message 也会被清零吗？</summary>

不会。`sha1_final` 清零的是 `Sha1Context`，不是你传入的 `Message`。`sha1_update` 只读 `data`，不修改、不释放、也不保留它的指针（契约 `MOD-01`）。`final` 结束后，你的 `Message` 仍然在调用方内存里，内容不变。

举个例子：

```c
unsigned char msg[3] = {'a', 'b', 'c'};
unsigned char digest[SHA1_DIGEST_LEN];
Sha1Context ctx;

sha1_init(&ctx);
sha1_update(&ctx, msg, sizeof(msg));
sha1_final(&ctx, digest);

// msg 仍然是 "abc"
// ctx 已经被清零，不能再用
```

三样东西的归属可以这样对照：

| 对象 | 谁拥有 | `sha1_final` 之后的状态 |
| --- | --- | --- |
| `Message` | 调用方 | 原样保留，模块只读 |
| `Digest` | 调用方 | 已被写入 20 字节摘要 |
| `Sha1Context` | 调用方 | 被清零并视为失效 |

如果连 `Message` 也想清掉，要由调用方自己做，例如：

```c
memset(msg, 0, sizeof(msg));
```

契约对应：`MOD-01` 只保证模块不保留 `data` 指针；`MOD-12` 只保证清零 `Sha1Context`。清不清 `Message`，完全是调用方的责任。

</details>

<details><summary>把 abc 拆成 ab 和 c 两次 sha1_update 结果为什么相同？</summary>

先看小例子。两次调用和一次调用的区别只在“数据分几次交进来”：

```text
一次：sha1_update(ctx, "abc", 3)
两次：sha1_update(ctx, "ab", 2) → sha1_update(ctx, "c", 1)
```

两次调用中，累计字节始终是 `a`、`b`、`c`。`"abc"` 只有 3 字节，还没凑满 SHA-1 的一个 64 字节块，所以两次调用都只是把字节接在待处理的尾巴后面；到 `sha1_final` 时，尾部都是同样的 `"abc"`、消息长度都是 3 字节，padding 和最终摘要自然相同。

再看跨块的情况，假设输入是 67 字节：

```text
一次：update 67 字节 → 处理前 64 字节的块，尾巴留 3 字节

两次：update 62 字节 → 尾巴 62 字节
      update 5 字节  → 62 + 5 = 67，处理前 64 字节的块，尾巴留 3 字节
```

原因：`sha1_update` 的语义不是“把本次传入的字节单独算一遍”，而是把这些字节追加到同一条消息流里（契约 `MOD-05`）。算法按累计字节流每 64 字节处理一块；上下文保存当前处理状态和未凑满一块的尾部。块的边界由累计字节位置决定，不由调用次数决定，所以怎样切分调用都得到同一条字节流。

边界：顺序不能换，先传 `"ab"` 再传 `"c"` 是 `"abc"`，先传 `"c"` 再传 `"ab"` 是 `"cab"`，摘要不同；`len == 0` 是空追加，不改变消息（`MOD-07`）；padding 只在 `sha1_final` 做一次，`final` 之后不能再追加（`MOD-11`、`MOD-13`）。

</details>
