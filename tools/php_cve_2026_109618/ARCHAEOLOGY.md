# PHP 8.5.12 / 8.4.27 / 8.3.36 / 8.2.35 — 修复源码考古

四个发布版本**共用同一个上游修复**。本文说明它的组织方式、核心机制、以及各分支的差异。

## 1. 同一个修复，四次发布

修复在 PHP-8.2 分支上开发（最老分支，代码面最小），然后沿分支链向上合并：

```
3584a98bda  "Avoid state corruption via bailout"        2026-10-21 14:06 UTC
            Arnaud Le Blanc (+ Ilija Tovilo, Jakub Zelenka, Nora Dossche, Nicolas Grekas)
            389 files, +10,759 / -988
   │
   ├─ c1a5f468d0  Merge 'PHP-8.2' → 'PHP-8.3'   16:12   → 8.3.36
   ├─ 8a94bb3822b Merge 'PHP-8.3' → 'PHP-8.4'   16:27   → 8.4.27
   ├─ c7273b9ba8c Merge 'PHP-8.4' → 'PHP-8.5'   16:30   → 8.5.12
   ├─ d6373dfe150 Merge 'PHP-8.5' → 'PHP-8.6'   16:33
   └─ 9705fda1bbb Merge 'PHP-8.6' → master      16:34
```

版本号提交紧随其后（`a640b5288b` → 8.2.36-dev、`f35ed4fb5c` → 8.3.37-dev …），
证明修复确实包含在 8.2.35 / 8.3.36 / 8.4.27 / 8.5.12 之中。

8.5 分支上还多一个**更早的 8.5 原生变体**：

```
31c0ea7d7f  "Avoid state corruption via bailout"        2026-10-18 17:23 UTC
            423 files, +11,556 / -1,017
```

它比 base 版早三天，覆盖了 8.5 独有的代码路径。因此 8.5.12 同时含有两个同标题提交；
在 8.2/8.3/8.4 中只有 base 版。

**两个版本触及的源文件集合交集：381 个文件**（其中 252 个 blob 逐字节相同，
其余因分支代码漂移而不同）。

## 2. base 版的四块核心机制

base 版（`3584a98bda`）与 8.5 版在语义上完全一致，核心是四件事：

### 2.1 OOM 不再 longjmp

`Zend/zend_alloc.h`

```c
typedef enum _zend_oom_state {
    ZEND_OOM_STATE_NONE = 0,
    ZEND_OOM_STATE_PENDING,
    ZEND_OOM_STATE_HANDLING,
    ZEND_OOM_STATE_HANDLED
} zend_oom_state;

typedef struct _zend_oom_info {
    zend_oom_state state;
    uint32_t lineno;
    zend_string *message;
    zend_string *filename;
} zend_oom_info;

#define ZEND_HAS_OOM() (UNEXPECTED(EG(delayed_oom).state != ZEND_OOM_STATE_NONE))
```

原先的 `zend_mm_safe_error()` → `zend_bailout()`（longjmp）被替换为
`zend_mm_delayed_verror()`：只记录 OOM、置 `vm_interrupt`，由 VM 安全点
（`zend_interrupt_helper` / `zend_execute_script` / `zend_call_function` /
`sapi_handle_post`）调用 `zend_handle_delayed_oom()` 抛 `UnwindExit` 展开。

### 2.2 可失败分配 API

`Zend/zend_alloc.h`

```c
/* Fallible allocation.
 * These functions return NULL if allocation would exceed memory limit. */
ZEND_API void* ZEND_FASTCALL _femalloc(size_t size ...);
ZEND_API void* ZEND_FASTCALL _fecalloc(size_t nmemb, size_t size ...);
ZEND_API void* ZEND_FASTCALL _ferealloc(void *ptr, size_t size ...);
...
#define femalloc(size, fallible) \
    ((fallible)?_femalloc((size) ...):_emalloc((size) ...))
```

配套容器/字符串层：`array_finit*`、`object_finit`、`ZVAL_FSTRING*`、
`RETURN_OOM()`、`HASH_FALLIBLE` / `HASH_NOMEM`、`zend_string_finit/frealloc`、
`smart_str_f*`。

### 2.3 请求间全局状态复位

`Zend/zend_globals.h`

```c
struct _zend_executor_globals {
    ...
    zend_oom_info delayed_oom;
};
```

`Zend/zend_execute_API.c`（`zend_shutdown_executor_values()`）复位
`user_error_handler`、`user_exception_handler`、handler 栈、
`last_fatal_error_backtrace`、`EG(record_errors)`、`EG(errors)`、
`EG(error_handling)`、`EG(exception)`；
`main/main.c`（`php_request_shutdown()`）复位 `PG(http_globals)`、
`PG(modules_activated)`、`EG(delayed_oom).state` 并 `clear_last_error()`。

### 2.4 session 启动期不再解析类

`ext/session/session.c`

```c
/* The upload progress handler (php_session_rfc1867_update()) decodes and
 * re-encodes the session during request startup, before RINIT, when no user
 * code may run. Objects are then kept as __PHP_Incomplete_Class: no
 * autoloading, no unserialize_callback_func, no __wakeup() or __unserialize(),
 * and they are written back unchanged. */
static void php_session_unserialize_init(php_unserialize_data_t *var_hash)
{
    PHP_VAR_UNSERIALIZE_INIT(*var_hash);
    if (PS(in_rfc1867_update)) {
        php_var_unserialize_set_incomplete_classes_only(*var_hash, true);
    }
}
```

并在 multipart 结束后删除提前填充的 `$_SESSION`。

## 3. 分支差异

### 3.1 base 版独有（8.2 / 8.3 / 8.4 才有）

| 文件 | 原因 |
|---|---|
| `ext/imap/php_imap.c` | ext/imap 在 8.4 被移除 |
| `ext/mbstring/php_unicode.c` | 8.4 起移除 |
| `ext/intl/normalizer/normalizer_normalize.c` | 8.5 改写为 `.cpp` |
| `ext/opcache/jit/zend_jit_{arm64,x86}.dasc`, `zend_jit_disasm.c` | 8.2–8.4 的 JIT 布局 |
| `main/SAPI.h` | 8.5 中该头文件不再被改动 |

### 3.2 8.5 独有（新增子系统的同构处理）

| 文件 | 说明 |
|---|---|
| `ext/uri/php_uri.c`, `php_uri_common.c`, `uri_parser_rfc3986.c`, `uri_parser_whatwg.c` | 8.5 新增 ext/uri，11 个新测试 |
| `ext/lexbor/php_lexbor.c` | 8.5 新 HTML5 解析器 |
| `ext/intl/grapheme/grapheme_string.c` | 8.5 将 grapheme 迁到 C |
| `ext/opcache/jit/zend_jit.c`, `zend_jit_ir.c`, `zend_jit_trace.c` | 8.5 JIT 重写 |
| `ext/opcache/tests/jit/frameless_interrupt_00{1,2,3}.phpt` | **回归测试直接点名 frameless** |
| `ext/zend_test/observer.c`, `php_test.h` | 8.5 调整 observer API |
| `sapi/fpm/tests/request_parse_body_multipart_options_post_max_size.phpt` | FPM 侧 post_max_size 限制 |

## 4. 引入点考古结论

| 层次 | 提交 | 时间 | 说明 |
|---|---|---|---|
| 机制 | PHP 5 时代 | ~2008 | OOM → `zend_bailout()`（longjmp） |
| 展开机制 | `75a04eac97` | 2020-06-29 | `zend_throw_unwind_exit()` / UnwindExit（"Make exit() unwind properly"）—— 本次修复复用它替代 bailout |
| 前置条件 | `631bc81607` | 2024-02-06 | "Implement stackless internal function calls"（frameless，PHP 8.4）—— 调用帧在栈上不存在，OOM/bailout 时状态不完整 |
| 前置条件 | `2db05d6f41` | 2011-08-30 | session.upload_progress INI 家族（后续版本把 session 解码提前到请求启动期） |

结论：这不是「新写错了」，而是**新优化（frameless 调用）叠加到老机制（OOM longjmp）**，
使「应用代码运行之前」的请求启动阶段第一次能可预测地破坏引擎状态。
8.5 修复里专门为 frameless 加固的三处（`Skip frameless registration for temporary modules`、
`Include frameless functions in the system id`、`release the trampoline when zend_call_function() bails early`）
与 `frameless_interrupt_*.phpt` 回归测试互相印证。

## 5. 与检测器的对应

| 补丁机制 | 可观测行为 | 检测器判定 |
|---|---|---|
| 2.4 session 启动期不解析类 | session 原记录逐字节保留 / 被销毁 | `--mode proof` 的 S2 / S3 |
| 2.1 OOM 走安全点展开 | release 构建下与修复前输出相同（静默） | 不可作为判据；需 ASan/Debug 构建才能看到 O1 |
| 2.3 全局状态复位 | 跨请求无残留 | 需 FPM 场景验证 |

## 参考

- base 修复：`https://github.com/php/php-src/commit/3584a98bda0f2c0d367255b046798b0d3a221a19`
- 8.5 变体：`https://github.com/php/php-src/commit/31c0ea7d7ff1d1fccb6492e52dab544011628065`
- 公告：`https://www.php.net/archive/2026.php#2026-10-21-5`
