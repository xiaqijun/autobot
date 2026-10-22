# PHP 8.5.12 security release detector

Non-exploitative detection PoC for:

- **CVE-2026-109618** — RCE via OOM corruption
- **CVE-2026-109619** — RCE via stale global state

The tool does **not** attempt code execution, memory corruption, heap grooming,
or exploitation. It only checks whether a PHP installation contains the fix and
whether a data-integrity invariant from the upstream regression test holds.

## Background

Both vulnerabilities were fixed by php-src commit
`31c0ea7d7ff1d1fccb6492e52dab544011628065` ("Avoid state corruption via
bailout"), shipped in PHP **8.5.12, 8.4.27, 8.3.36 and 8.2.35**.

Before the fix, an out-of-memory condition could call `zend_bailout()` from an
arbitrary allocation site. The longjmp skipped C-level cleanup while request
state was only partially initialized. A later request handled by the same worker
could observe stale handlers/globals, which is the basis of the two RCEs.

The fix:

- replaces OOM bailout with a delayed-OOM state (`EG(delayed_oom)`),
- adds fallible allocation APIs (`femalloc`, `array_finit`, `HASH_FALLIBLE`, ...),
- unwinds through `UnwindExit` at VM safe points,
- resets request-owned globals and hardens session upload-progress startup.

## Decision tree (proof mode)

`--mode proof` never reads the version or the INI fingerprint. The verdict comes
only from runtime observations:

```text
[S] session / upload-progress probe
  S1  worker did not run ..................... INCONCLUSIVE  (harness problem)
  S2  session file missing, or the original
      record was replaced / destroyed ........ VULNERABLE   (state corruption)
  S3  original record preserved byte-for-byte
      AND progress key appended ............. PATCHED      (invariant holds)
  S4  record preserved but no progress key ... INCONCLUSIVE  (handler inactive)

[O] request-startup OOM probe
  O1  any case reports a sanitizer error or a
      crash exit code ....................... VULNERABLE   (state corruption)
  O2  every case produced a clean OOM fatal
      error .................................. NO-SIGNAL    (silent in release)
  O3  no expected OOM fatal error ............ INCONCLUSIVE

[C] combination
  C1  S2 or O1 ............................... VULNERABLE   exit 1
  C2  S3 and (O2 or O3) ...................... PATCHED      exit 0
  C3  only S4 / O3, or S1 .................... INCONCLUSIVE exit 2
```

Precedence rules:

- Observed corruption (S2/O1) always wins. Nothing can downgrade it.
- A clean OOM run (O2) never overrides an observed corruption, and never
  proves a patch on its own: in a release build the request-startup corruption
  produces the same clean fatal error on patched and unpatched binaries.
- S3 (the session invariant holds) plus O2/O3 is the only path to `PATCHED`.

`--explain` prints the tree and the branch that was actually taken:

```powershell
python detect.py --php C:\php\php.exe --mode proof --explain
```

```text
Decision path
  -> S2: session record destroyed/replaced during upload progress
  -> C1: corruption observed

VERDICT: VULNERABLE - behavioural proof: request-startup state corruption observed
Exit code: 1
```

The same tree lives in the code as `PROOF_DECISION_TREE`, and
`decide_proof()` is the only place that maps observations to a verdict, so the
printed path and the verdict cannot drift apart.

## verify_php_cve.py — chain verification (single file)

`verify_php_cve.py` is a self-contained script that verifies, link by link,
whether the chain the upstream fix addresses is present and reachable on a
given system. It observes runtime behaviour only: no code execution, no
deliberate memory corruption, no exploitation.

```powershell
# Local: fingerprint + behavioural proof + mitigation audit
python verify_php_cve.py --php C:\php\php.exe

# Remote: an unauthenticated endpoint, with the crafted session record placed
# on the target so the B-link check becomes conclusive
python verify_php_cve.py --url https://target --endpoint /index.php `
    --session-file /var/lib/php/sess_detectpoc20261022 --session-write

# JSON for automation
python verify_php_cve.py --php C:\php\php.exe --json
```

Chain links reported by the script:

| Link | Meaning |
| ---- | ------- |
| A1 | unauthenticated request body controls parsing-time allocations |
| A2 | an out-of-memory condition during request parsing |
| A3 | the longjmp leaves request state partially initialized |
| B1 | session storage contents / upload-progress field reach request startup |
| B2 | the session is decoded during request startup, before RINIT |
| B3 | request-owned state survives its memory and is reused by the next request |

Exit codes: `0` chain closed, `1` chain present, `2` inconclusive.

Validated against the official Windows NTS builds:

| Target | Remote B-link | Verdict |
| --- | --- | --- |
| PHP 8.5.11 | session record destroyed by the startup decode | **CHAIN PRESENT** |
| PHP 8.5.12 | session record survived unchanged | **CHAIN CLOSED** |

Notes:

- The remote OOM probe sends a single bounded body (4 MiB by default,
  `--oom-size-mb`). It costs the target some memory and CPU and does not
  corrupt anything, but it is still an active probe: keep `--mode remote` for
  it out of scans of third-party systems.
- The A-link probe cannot close the link on a release build: the corruption is
  silent there. Point it at an ASan/debug build to see the memory error.
- `--session-file` needs read access to the target's session file. Without it
  the remote B-link result is `unknown` rather than `open`/`closed`, because
  production servers usually have `display_errors` off.

## What the detector checks

### 1. Fingerprint

- PHP version against the fixed releases for its branch.
- Presence of the `memory_hard_limit_percent` INI, added by the security commit.

### 2. Session/upload-progress invariant

This replays the scenario from the upstream test
`ext/session/tests/rfc1867_no_user_code.phpt`:

1. Write a session record containing an enum (`E:`), a `Serializable` payload
   (`C:`), and objects of classes that are not loaded during request startup.
2. Send a multipart POST with `PHP_SESSION_UPLOAD_PROGRESS`.
3. Inspect the session file after the upload-progress handler.

Patched behaviour: every object stays `__PHP_Incomplete_Class`, the original
record is preserved byte-for-byte, and the progress key is appended.

Vulnerable behaviour: the handler tries to resolve the enum class, fails, and
destroys the session. The original record is lost and a
`Session has been destroyed` warning is emitted.

This is a data-integrity oracle. It confirms the request-startup hardening
without executing attacker-controlled code.

## Usage

Requires Python 3.9+ and a local PHP installation. `php-cgi` is needed for the
behavioural probes; the official Windows builds include it next to `php.exe`.

```powershell
# Behavioural proof only: no version check, no INI fingerprint
python detect.py --php C:\php\php.exe --mode proof

# Full check (fingerprint + session probe)
python detect.py --php C:\php\php.exe

# Only the version/INI fingerprint
python detect.py --php C:\php\php.exe --mode fingerprint

# Only the behavioural probe
python detect.py --php C:\php\php.exe --php-cgi C:\php\php-cgi.exe --mode session

# JSON output for automation
python detect.py --php C:\php\php.exe --json

# Request-startup OOM probe (see limitations)
python detect.py --php C:\php\php.exe --mode oom --verbose
```

`--mode proof` deliberately ignores the version and the INI fingerprint. The
verdict comes only from observed runtime behaviour.

Exit codes:

| Code | Meaning |
| ---- | ------- |
| 0 | patched / likely patched |
| 1 | vulnerable / likely vulnerable |
| 2 | inconclusive or error |

Remote mode only performs a version-disclosure fingerprint. It cannot confirm
the patch without host access:

```powershell
python detect.py --url https://example.com/
```

## Validation

The detector was run against the official Windows NTS builds of PHP 8.5.11
(vulnerable) and 8.5.12 (patched):

| Check | 8.5.11 | 8.5.12 |
| --- | --- | --- |
| `memory_hard_limit_percent` | absent | present |
| Session record preserved | no | yes |
| `Session has been destroyed` | yes | no |
| `--mode proof` verdict (no version check) | **VULNERABLE** | **PATCHED** |

The request-startup OOM probe was run over the four bodies from upstream's
`oom_request_parsing.phpt` (deep nesting, one 6 MiB value, 200 000 small
variables, a 3 MiB value plus 100 000 variables). On **both** release builds
every case produced an identical clean `Allowed memory size ... exhausted`
fatal error and a normal exit:

| Body | 8.5.11 | 8.5.12 |
| --- | --- | --- |
| deep_nesting | clean | clean |
| single_large_value | clean | clean |
| many_small_vars | clean | clean |
| large_value_plus_vars | clean | clean |

That is the expected shape of this bug class: the request-startup corruption is
**silent** in a release build. It is not observable as a crash, which is why
the session/upload-progress invariant is the reliable behavioural oracle.

## Observing the memory error directly

To see the underlying memory error instead of a clean fatal error, run the
vulnerable build with a sanitizer or a debug build. This proves the bug without
any exploitation: the sanitizer reports the defect, it does not hijack control
flow.

```bash
git clone --depth=1 https://github.com/php/php-src.git
cd php-src && git checkout php-8.5.11
./buildconf --force
CC="clang" CFLAGS="-fsanitize=address -g -O1" \
  ./configure --enable-debug --disable-opcache
make -j"$(nproc)"

# Upstream's own regression tests decide the expectation for each build
ASAN_OPTIONS=detect_leaks=0 \
TEST_PHP_CGI_EXECUTABLE="$PWD/sapi/cgi/php-cgi" \
  make test TESTS="Zend/tests/oom_request_parsing.phpt ext/session/tests/rfc1867_no_user_code.phpt"
```

The same request bodies are also what `--mode oom` sends, so the detector can
be pointed at the sanitized build: it recognises `AddressSanitizer` /
`heap-use-after-free` markers in the output and reports the case as
`corrupted`.

## Limitations

- The behavioural probe is local. It needs a `php`/`php-cgi` binary and a
  writable temporary directory.
- If `session.upload_progress.enabled=0`, the probe is inconclusive. That
  setting is also a documented mitigation; it does not prove the binary is
  patched.
- A CLI binary may differ from the FPM/Apache binary actually serving traffic.
  Point `--php` at the deployed build when possible.
- Vendor backports can differ. The version check and the INI fingerprint are
  independent signals; the session probe resolves conflicts.
- The OOM mode is a regression check, not a reliable vulnerability oracle:
  both old and new builds may print a clean fatal error. It only flags abnormal
  termination.

## Remediation

Upgrade to PHP 8.5.12, 8.4.27, 8.3.36 or 8.2.35. If upgrading immediately is not
possible, apply the mitigations from the advisory: force
`memory_limit=-1` through server configuration, cap `post_max_size`, disable
`session.upload_progress`, and remove per-request settings that emit
diagnostics before request initialization. These are partial mitigations only.

## References

- Security commit: <https://github.com/php/php-src/commit/31c0ea7d7ff1d1fccb6492e52dab544011628065>
- Release diff: <https://github.com/php/php-src/compare/php-8.5.11...php-8.5.12>
- Upstream session regression test: `ext/session/tests/rfc1867_no_user_code.phpt`
- Upstream OOM regression test: `Zend/tests/oom_request_parsing.phpt`
- Advisory: <https://www.php.net/archive/2026.php#2026-10-21-5>

## Authorization

Run this only against systems you own or have explicit permission to test. The
session probe writes a temporary session file and sends a small multipart
request; the OOM probe sends a 6 MiB POST to a local `php-cgi` process.
