#!/usr/bin/env python3
"""
Non-exploitative detection PoC for the PHP 8.5.12 security release:

  CVE-2026-109618  RCE via OOM corruption
  CVE-2026-109619  RCE via stale global state

The detector has two independent checks:

1. Fingerprint: compares the running PHP version against the fixed releases and
   looks for the `memory_hard_limit_percent` INI added by the security commit.

2. Session/upload-progress invariant: replays the scenario from the upstream
   regression test `ext/session/tests/rfc1867_no_user_code.phpt`. Before the
   fix, the upload-progress handler resolves classes during request startup,
   fails on the enum in the session record, and destroys the session. After the
   fix, every object is kept as `__PHP_Incomplete_Class` and the original
   session record is preserved byte-for-byte.

The session check is a data-integrity oracle. It does not attempt to execute
code or corrupt memory; it only observes whether the session record survives.

Exit codes: 0 patched, 1 vulnerable, 2 inconclusive/error.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

DETECTOR_VERSION = "1.0"

# Fixed versions from the PHP security advisory.
FIXED_RELEASES = {
    (8, 5): (12, "8.5.12"),
    (8, 4): (27, "8.4.27"),
    (8, 3): (36, "8.3.36"),
    (8, 2): (35, "8.2.35"),
}

SESSION_ID = "detectpoc20261022"
PROGRESS_KEY = "upload_progress_key"

# Exact record from ext/session/tests/rfc1867_no_user_code.phpt:
# an object with __wakeup(), one with __unserialize(), a Serializable payload,
# an enum shared through a back-reference, and an object of a missing class.
SESSION_RECORD = (
    b'w|O:1:"W":1:{s:1:"a";i:1;}'
    b'u|O:1:"U":1:{s:1:"a";i:2;}'
    b'c|C:4:"Cust":7:{payload}'
    b'e|a:2:{i:0;E:11:"Suit:Hearts";i:1;r:7;}'
    b'm|O:7:"Missing":1:{s:1:"x";i:3;}'
)

WORKER_PHP = b'<?php echo "PROBE_OK\\n";'
OOM_WORKER_PHP = b'<?php echo "NO_OOM\\n";'

SESSION_INI = {
    "error_reporting": "E_ALL&~E_DEPRECATED",
    "display_errors": "1",
    "html_errors": "0",
    "auto_prepend_file": "",
    "auto_append_file": "",
    "file_uploads": "1",
    "upload_max_filesize": "1024",
    "session.auto_start": "0",
    "session.name": "PHPSESSID",
    "session.use_strict_mode": "0",
    "session.use_cookies": "0",
    "session.use_only_cookies": "0",
    "session.cache_limiter": "",
    "session.save_handler": "files",
    "session.serialize_handler": "php",
    "session.upload_progress.enabled": "1",
    "session.upload_progress.cleanup": "0",
    "session.upload_progress.prefix": "upload_progress_",
    "session.upload_progress.name": "PHP_SESSION_UPLOAD_PROGRESS",
    "session.upload_progress.freq": "1%",
    "session.upload_progress.min_freq": "0.000000001",
}

OOM_INI = {
    "error_reporting": "E_ALL",
    "display_errors": "1",
    "html_errors": "0",
    "auto_prepend_file": "",
    "auto_append_file": "",
    "memory_limit": "8M",
    "post_max_size": "1G",
    "max_input_vars": "10000000",
}


def eprint(*args: object) -> None:
    print(*args, file=sys.stderr)


def run(cmd: list[str], **kwargs) -> subprocess.CompletedProcess:
    if os.name == "nt":
        kwargs.setdefault("creationflags", subprocess.CREATE_NO_WINDOW)
    return subprocess.run(cmd, **kwargs)


def normalize_rc(rc: int) -> int:
    """Normalize Windows' unsigned exit codes to signed values."""
    if os.name == "nt" and rc > 2**31 - 1:
        return rc - 2**32
    return rc


def is_fixed_version(ver: tuple[int, int, int]) -> tuple[bool, str | None]:
    """Return (fixed, fixed_release_label) for a PHP version tuple."""
    if ver >= (8, 5, 12):
        return True, "8.5.12"
    branch = ver[:2]
    if branch in FIXED_RELEASES:
        patch, label = FIXED_RELEASES[branch]
        return ver >= (branch[0], branch[1], patch), label
    return False, None


def php_json(php: str, code: str, use_ini: bool = False, timeout: int = 15) -> dict:
    cmd = [php]
    if not use_ini:
        cmd.append("-n")
    cmd += ["-r", code]
    proc = run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=timeout)
    out = proc.stdout.decode("utf-8", "replace").strip()
    err = proc.stderr.decode("utf-8", "replace").strip()
    if proc.returncode != 0 or not out:
        raise RuntimeError(f"php failed (exit {proc.returncode}): {err or out}")
    try:
        return json.loads(out)
    except json.JSONDecodeError as exc:
        raise RuntimeError(f"unexpected php output: {out!r} ({exc})") from exc


def fingerprint(php: str) -> dict:
    code = r"""
$hard = ini_get('memory_hard_limit_percent');
echo json_encode([
    'version' => PHP_VERSION,
    'version_id' => PHP_VERSION_ID,
    'sapi' => PHP_SAPI,
    'zts' => (bool) PHP_ZTS,
    'debug' => (bool) PHP_DEBUG,
    'hard_limit_ini' => $hard === false ? null : $hard,
    'upload_progress' => ini_get('session.upload_progress.enabled'),
    'session_loaded' => extension_loaded('session'),
    'extension_dir' => ini_get('extension_dir'),
]);
"""
    info = php_json(php, code, use_ini=False)
    ver = tuple(int(part) for part in info["version"].split(".")[:3])
    version_fixed, fixed_label = is_fixed_version(ver)
    hard_present = info.get("hard_limit_ini") is not None

    if version_fixed and hard_present:
        status, reason = "patched", "version and fix fingerprint agree"
    elif version_fixed and not hard_present:
        status, reason = "inconsistent", "version is fixed but memory_hard_limit_percent is absent"
    elif not version_fixed and hard_present:
        status, reason = "patched", "vendor backport (fix fingerprint present)"
    else:
        status, reason = "vulnerable", (
            f"{info['version']} is older than {fixed_label}"
            if fixed_label
            else "unsupported/EOL branch"
        )

    return {
        "php": php,
        "version": info["version"],
        "version_id": info["version_id"],
        "sapi": info["sapi"],
        "zts": info["zts"],
        "debug": info["debug"],
        "fixed_for_branch": fixed_label,
        "hard_limit_ini": info.get("hard_limit_ini"),
        "upload_progress": info.get("upload_progress"),
        "session_loaded": info.get("session_loaded"),
        "extension_dir": info.get("extension_dir"),
        "version_fixed": version_fixed,
        "hard_limit_present": hard_present,
        "status": status,
        "reason": reason,
    }


def find_php_cgi(php: str, explicit: str | None) -> str | None:
    if explicit:
        return explicit if Path(explicit).exists() else None
    candidate = Path(php).with_name("php-cgi.exe" if os.name == "nt" else "php-cgi")
    if candidate.exists():
        return str(candidate)
    return shutil.which("php-cgi")


def session_extension_ini_lines(php: str) -> list[str]:
    """Return php.ini lines that load the shared session module, when needed."""
    try:
        info = php_json(
            php,
            "echo json_encode(['loaded' => extension_loaded('session'), "
            "'dir' => ini_get('extension_dir')]);",
            use_ini=False,
        )
        if info["loaded"]:
            return []
        info = php_json(
            php,
            "echo json_encode(['loaded' => extension_loaded('session'), "
            "'dir' => ini_get('extension_dir')]);",
            use_ini=True,
        )
        if info["loaded"]:
            return []
        ext_dir = info.get("dir") or str(Path(php).parent / "ext")
        for name in ("php_session", "session"):
            for suffix in (".dll", ".so"):
                if (Path(ext_dir) / (name + suffix)).exists():
                    return [
                        f'extension_dir="{ext_dir}"',
                        f"extension={name}",
                    ]
    except Exception:
        pass
    return []


def cgi_env(
    script: Path, content_type: str, content_length: int, ini_path: Path, scan_dir: Path
) -> dict[str, str]:
    env = os.environ.copy()
    env.update(
        {
            "REDIRECT_STATUS": "1",
            "REQUEST_METHOD": "POST",
            "CONTENT_TYPE": content_type,
            "CONTENT_LENGTH": str(content_length),
            "SCRIPT_FILENAME": str(script),
            "PATH_TRANSLATED": str(script),
            "QUERY_STRING": "",
            "SERVER_PROTOCOL": "HTTP/1.1",
            "GATEWAY_INTERFACE": "CGI/1.1",
            # On Windows PHP-CGI skips all command-line options as soon as it
            # detects CGI mode, so -d/-n/-c cannot be used. PHPRC is honoured
            # in CGI mode on every platform.
            "PHPRC": str(ini_path),
            "PHP_INI_SCAN_DIR": str(scan_dir),
        }
    )
    return env


def run_cgi(
    cgi: str,
    php: str,
    tmp: Path,
    worker_name: str,
    worker_source: bytes,
    body: bytes,
    content_type: str,
    ini: dict[str, str],
    timeout: int,
) -> dict:
    worker = tmp / worker_name
    worker.write_bytes(worker_source)

    scan_dir = tmp / "ini-scan"
    scan_dir.mkdir(exist_ok=True)
    ini_path = tmp / "php.ini"
    lines = ["[PHP]"]
    for key, value in ini.items():
        # Quote filesystem paths so temporary directories with spaces work.
        if key in ("session.save_path", "extension_dir") and value:
            value = f'"{value}"'
        lines.append(f"{key}={value}")
    lines.extend(session_extension_ini_lines(php))
    ini_path.write_text("\n".join(lines) + "\n", encoding="utf-8")

    # -q/-f are ignored by php-cgi on Windows in CGI mode, but SCRIPT_FILENAME
    # selects the script. Keeping them makes the same code work on Unix.
    cmd = [cgi, "-q", "-f", str(worker)]

    proc = run(
        cmd,
        input=body,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        env=cgi_env(worker, content_type, len(body), ini_path, scan_dir),
        cwd=str(tmp),
        timeout=timeout,
    )
    return {
        "returncode": normalize_rc(proc.returncode),
        "stdout": proc.stdout.decode("utf-8", "replace"),
        "stderr": proc.stderr.decode("utf-8", "replace"),
    }


def multipart_body() -> tuple[bytes, str]:
    boundary = "---------------------------20896060251896012921717172737"
    body = (
        f"--{boundary}\r\n"
        f'Content-Disposition: form-data; name="PHPSESSID"\r\n\r\n{SESSION_ID}\r\n'
        f"--{boundary}\r\n"
        f'Content-Disposition: form-data; name="PHP_SESSION_UPLOAD_PROGRESS"\r\n\r\nkey\r\n'
        f"--{boundary}\r\n"
        f'Content-Disposition: form-data; name="file1"; filename="file1.txt"\r\n\r\n1\r\n'
        f"--{boundary}--\r\n"
    ).encode("ascii")
    return body, f"multipart/form-data; boundary={boundary}"


def session_probe(php: str, cgi: str, timeout: int, keep: bool) -> dict:
    tmp = Path(tempfile.mkdtemp(prefix="php-cve-2026-109618-"))
    try:
        session_file = tmp / f"sess_{SESSION_ID}"
        session_file.write_bytes(SESSION_RECORD)

        body, content_type = multipart_body()
        ini = dict(SESSION_INI)
        ini["session.save_path"] = str(tmp)

        result = run_cgi(
            cgi, php, tmp, "probe.php", WORKER_PHP, body, content_type, ini, timeout
        )

        combined = result["stdout"] + "\n" + result["stderr"]
        worker_ok = "PROBE_OK" in combined
        exists = session_file.exists()
        content = session_file.read_bytes() if exists else b""
        record_preserved = content.startswith(SESSION_RECORD)
        progress_written = PROGRESS_KEY.encode() in content
        destroyed_warning = "Session has been destroyed" in combined
        startup_warning = "PHP Request Startup" in combined

        if not worker_ok:
            status = "inconclusive"
            reason = "worker did not run (php-cgi/session extension problem?)"
        elif record_preserved and progress_written:
            status = "patched"
            reason = "original session record preserved and progress appended"
        elif not record_preserved and (progress_written or destroyed_warning):
            status = "vulnerable"
            reason = "session record was replaced/destroyed during upload progress"
        elif not exists:
            status = "vulnerable" if destroyed_warning else "inconclusive"
            reason = "session file missing after upload-progress update"
        elif not record_preserved:
            status = "vulnerable"
            reason = "session record changed during upload-progress update"
        else:
            status = "inconclusive"
            reason = "upload-progress handler did not update the session"

        return {
            "status": status,
            "reason": reason,
            "worker_ok": worker_ok,
            "session_file_exists": exists,
            "record_preserved": record_preserved,
            "progress_written": progress_written,
            "destroyed_warning": destroyed_warning,
            "startup_warning": startup_warning,
            "record_bytes": len(SESSION_RECORD),
            "session_bytes": len(content),
            "session_head": content[:120].decode("latin-1", "replace"),
            "returncode": result["returncode"],
            "stdout": result["stdout"][:4000],
            "stderr": result["stderr"][:4000],
            "tmpdir": str(tmp) if keep else None,
        }
    except Exception as exc:
        return {"status": "inconclusive", "reason": f"probe failed: {exc}"}
    finally:
        if not keep:
            shutil.rmtree(tmp, ignore_errors=True)


def oom_request_bodies() -> dict[str, bytes]:
    """The four request bodies used by upstream's oom_request_parsing.phpt."""
    deep = "&".join(["a[]" + "[b]" * 63 + "=c" for _ in range(1000)]).encode()
    one_value = b"a=" + b"x" * (6 * 1024 * 1024)
    many_vars = "&".join([f"k{i}=v{i}" for i in range(200000)]).encode()
    mixed = "a=" + "x" * (3 * 1024 * 1024)
    for i in range(100000):
        mixed += f"&k{i}=v{i}"
    return {
        "deep_nesting": deep,
        "single_large_value": one_value,
        "many_small_vars": many_vars,
        "large_value_plus_vars": mixed.encode(),
    }


def oom_probe(php: str, cgi: str, timeout: int, keep: bool) -> dict:
    """Request-startup OOM probe based on Zend/tests/oom_request_parsing.phpt.

    This exercises the code path the advisory calls out for CVE-2026-109618:
    an out-of-memory condition while the request is still being parsed, i.e.
    before any application code runs.

    It is a corruption *demonstrator*, not an exploit. It reports how the
    process terminated; on a build compiled with ASan or --enable-debug the
    same request surfaces the underlying memory error directly.
    """
    tmp = Path(tempfile.mkdtemp(prefix="php-cve-2026-109618-oom-"))
    try:
        cases = []
        for name, body in oom_request_bodies().items():
            result = run_cgi(
                cgi,
                php,
                tmp,
                "oom.php",
                OOM_WORKER_PHP,
                body,
                "application/x-www-form-urlencoded",
                OOM_INI,
                timeout,
            )
            combined = result["stdout"] + "\n" + result["stderr"]
            rc = result["returncode"]
            clean_fatal = "Allowed memory size of 8388608 bytes exhausted" in combined
            sanitizer = any(
                marker in combined
                for marker in (
                    "AddressSanitizer",
                    "heap-use-after-free",
                    "heap-buffer-overflow",
                    "attempting free on address",
                    "Segmentation fault",
                    "stack overflow",
                )
            )
            # 255/-1 is PHP's normal "fatal error" exit status, not a crash.
            crash_codes = (
                -1073741819,  # 0xC0000005 access violation (Windows)
                -1073741811,  # 0xC0000375 heap corruption (Windows)
                -11,
                -6,
                -7,
                -4,
                -8,
                139,
                134,
                3221225477,
            )
            crashed = rc in crash_codes
            if sanitizer or crashed:
                status = "corrupted"
            elif clean_fatal:
                status = "clean"
            else:
                status = "inconclusive"
            cases.append(
                {
                    "name": name,
                    "status": status,
                    "returncode": rc,
                    "clean_fatal": clean_fatal,
                    "sanitizer_report": sanitizer,
                    "output_tail": combined.strip().splitlines()[-3:],
                }
            )

        corrupted = [c["name"] for c in cases if c["status"] == "corrupted"]
        clean = [c["name"] for c in cases if c["status"] == "clean"]
        if corrupted:
            status = "vulnerable"
            reason = (
                "request-startup OOM left the process in a corrupted state: "
                + ", ".join(corrupted)
            )
        elif clean:
            status = "clean"
            reason = (
                "every request body produced a clean OOM fatal error; the "
                "corruption is silent in a release build, so the session "
                "invariant is the reliable behavioural oracle"
            )
        else:
            status = "inconclusive"
            reason = "no expected OOM fatal error"

        return {
            "status": status,
            "reason": reason,
            "cases": cases,
            "tmpdir": str(tmp) if keep else None,
        }
    except Exception as exc:
        return {"status": "inconclusive", "reason": f"probe failed: {exc}"}
    finally:
        if not keep:
            shutil.rmtree(tmp, ignore_errors=True)


def remote_fingerprint(url: str, timeout: int = 15) -> dict:
    req = Request(url, headers={"User-Agent": f"php-cve-2026-109618-detector/{DETECTOR_VERSION}"})
    try:
        with urlopen(req, timeout=timeout) as resp:
            headers = dict(resp.headers.items())
            body = resp.read(512 * 1024).decode("utf-8", "replace")
    except HTTPError as exc:
        headers = dict(exc.headers.items()) if exc.headers else {}
        body = exc.read(64 * 1024).decode("utf-8", "replace") if exc.fp else ""
    except URLError as exc:
        return {"status": "error", "reason": f"request failed: {exc.reason}"}

    haystack = "\n".join(
        [headers.get("X-Powered-By", ""), headers.get("Server", ""), body]
    )
    match = re.search(r"PHP/(\d+\.\d+\.\d+)", haystack, re.IGNORECASE)
    if not match:
        return {
            "status": "unknown",
            "reason": "no PHP version disclosed; remote black-box confirmation is not possible",
            "headers": {k: v for k, v in headers.items() if k.lower() in ("server", "x-powered-by")},
        }

    version = match.group(1)
    info = fingerprint_from_version(version)
    info.update({"status": info["status"], "disclosed_version": version, "source": url})
    info["reason"] = "version disclosure only; confirm on the host with the local session probe"
    return info


def fingerprint_from_version(version: str) -> dict:
    ver = tuple(int(part) for part in version.split(".")[:3])
    fixed, label = is_fixed_version(ver)
    if fixed:
        status = "patched"
        reason = f"{version} >= {label}"
    elif label:
        status = "vulnerable"
        reason = f"{version} < {label}"
    else:
        status = "vulnerable"
        reason = f"{version} is an unsupported/EOL branch"
    return {
        "version": version,
        "fixed_for_branch": label,
        "status": status,
        "reason": reason,
    }


PROOF_DECISION_TREE = """
Proof-mode decision tree (no version, no INI fingerprint is consulted)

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

  Precedence: observed corruption (S2/O1) always wins. A clean OOM run (O2)
  never overrides an observed corruption, and never proves a patch on its own:
  in a release build the request-startup corruption produces the same clean
  fatal error on patched and unpatched binaries.
"""


def decide_proof(
    sp: dict | None, op: dict | None
) -> tuple[str, str, int, list[str]]:
    """Decision tree for --mode proof. Returns (verdict, reason, exit, path)."""
    path: list[str] = []
    sp_status = (sp or {}).get("status")
    op_status = (op or {}).get("status")

    if sp_status == "vulnerable" and op_status == "vulnerable":
        path.append("S2: session record destroyed/replaced during upload progress")
        path.append("O1: request-startup OOM left the process corrupted")
        path.append("C1: corruption observed on both paths")
        return (
            "VULNERABLE",
            "behavioural proof: request-startup state corruption observed on both paths",
            1,
            path,
        )

    if sp_status == "vulnerable":
        path.append("S2: session record destroyed/replaced during upload progress")
        path.append("C1: corruption observed")
        return (
            "VULNERABLE",
            "behavioural proof: request-startup state corruption observed",
            1,
            path,
        )

    if op_status == "vulnerable":
        path.append("O1: request-startup OOM left the process corrupted")
        path.append("C1: corruption observed")
        return (
            "VULNERABLE",
            "behavioural proof: request-startup OOM left the process corrupted",
            1,
            path,
        )

    if sp_status == "patched":
        path.append("S3: session record preserved byte-for-byte, progress appended")
        if op_status == "clean":
            path.append("O2: OOM path produced a clean fatal error, no crash signal")
            path.append("C2: startup invariant intact")
        elif op_status == "inconclusive":
            path.append("O3: OOM probe inconclusive")
            path.append("C2: startup invariant intact")
        else:
            path.append("C2: startup invariant intact")
        return (
            "PATCHED",
            "behavioural proof: request-startup invariants intact",
            0,
            path,
        )

    if sp_status == "inconclusive":
        path.append("S4/S1: session probe inconclusive")
        if op_status == "clean":
            path.append("O2: OOM path produced no crash signal")
        path.append("C3: not enough evidence")
    else:
        path.append("C3: session probe did not run")
    return (
        "INCONCLUSIVE",
        "behavioural proof could not reach a verdict",
        2,
        path,
    )


def decide(fp: dict | None, sp: dict | None, op: dict | None) -> tuple[str, str, int, list[str]]:
    if fp is None:
        return decide_proof(sp, op)

    verdict, reason, code, path = decide_proof(sp, op)
    fp_status = fp.get("status")
    if verdict == "VULNERABLE":
        return verdict, reason, code, path
    if verdict == "PATCHED":
        if fp_status == "vulnerable":
            path.append("FP: version says vulnerable but the behavioural probe passed")
            return (
                "INCONCLUSIVE",
                "version says vulnerable but the behavioural probe passed; check for a "
                "different binary or a vendor backport",
                2,
                path,
            )
        return verdict, reason, code, path
    # INCONCLUSIVE behavioural result
    if fp_status == "vulnerable":
        path.append("FP: version/fingerprint only, behavioural probe unavailable")
        return "LIKELY VULNERABLE", "version/fingerprint only; behavioural probe unavailable", 1, path
    if fp_status == "patched":
        path.append("FP: version/fingerprint only, behavioural probe unavailable")
        return "LIKELY PATCHED", "version/fingerprint only; behavioural probe unavailable", 0, path
    return verdict, reason, code, path


def pretty_report(report: dict) -> str:
    lines = []
    lines.append("PHP CVE-2026-109618 / CVE-2026-109619 detection")
    lines.append("=" * 56)

    fp = report.get("fingerprint")
    if fp:
        lines.append(f"PHP binary       : {fp.get('php')}")
        lines.append(f"Version          : {fp.get('version')} ({fp.get('sapi')}, ZTS={fp.get('zts')})")
        lines.append(f"Fixed for branch : {fp.get('fixed_for_branch') or 'n/a (EOL)'}")
        lines.append(f"hard limit INI   : {fp.get('hard_limit_ini')!r}")
        lines.append(f"upload_progress  : {fp.get('upload_progress')!r}")
        lines.append(f"Fingerprint      : {fp.get('status').upper()} - {fp.get('reason')}")
        lines.append("")

    sp = report.get("session_probe")
    if sp:
        lines.append("Session/upload-progress probe")
        lines.append(f"  status           : {sp.get('status')}")
        lines.append(f"  reason           : {sp.get('reason')}")
        lines.append(f"  worker ran       : {sp.get('worker_ok')}")
        lines.append(f"  record preserved : {sp.get('record_preserved')}")
        lines.append(f"  progress written : {sp.get('progress_written')}")
        lines.append(f"  destroyed warning: {sp.get('destroyed_warning')}")
        lines.append(f"  session head     : {sp.get('session_head')!r}")
        lines.append("")

    op = report.get("oom_probe")
    if op:
        lines.append("Request-startup OOM probe (CVE-2026-109618 code path)")
        lines.append(f"  status           : {op.get('status')}")
        lines.append(f"  reason           : {op.get('reason')}")
        for case in op.get("cases", []):
            lines.append(
                f"    - {case['name']:<24} {case['status']:<12} exit={case['returncode']}"
            )
        lines.append("")

    lines.append("=" * 56)
    path = report.get("decision_path") or []
    if path:
        lines.append("Decision path")
        for step in path:
            lines.append(f"  -> {step}")
        lines.append("")
    lines.append(f"VERDICT: {report['verdict']} - {report['verdict_reason']}")
    lines.append("Exit code: " + str(report["exit_code"]))
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--php", default="php", help="path to the php CLI binary")
    parser.add_argument("--php-cgi", default=None, help="path to php-cgi (default: next to php)")
    parser.add_argument(
        "--mode",
        choices=("auto", "fingerprint", "session", "oom", "proof"),
        default="auto",
        help=(
            "auto = fingerprint + session; proof = behavioural probes only "
            "(session invariant + request-startup OOM), no version check"
        ),
    )
    parser.add_argument("--url", default=None, help="remote fingerprint only (no active probe)")
    parser.add_argument(
        "--explain",
        action="store_true",
        help="print the proof-mode decision tree and the path that was taken",
    )
    parser.add_argument("--json", action="store_true", help="JSON output")
    parser.add_argument("--keep", action="store_true", help="keep temporary probe directories")
    parser.add_argument("--verbose", action="store_true", help="include probe stdout/stderr")
    parser.add_argument("--timeout", type=int, default=30, help="per-probe timeout in seconds")
    args = parser.parse_args(argv)

    report: dict = {
        "detector_version": DETECTOR_VERSION,
        "fingerprint": None,
        "session_probe": None,
        "oom_probe": None,
    }

    if args.url:
        remote = remote_fingerprint(args.url, args.timeout)
        report["remote"] = remote
        report["verdict"] = remote.get("status", "unknown").upper()
        report["verdict_reason"] = remote.get("reason", "")
        report["exit_code"] = (
            0
            if remote.get("status") == "patched"
            else 1
            if remote.get("status") == "vulnerable"
            else 2
        )
        if args.json:
            print(json.dumps(report, indent=2))
        else:
            print(pretty_report(report))
            print(f"Remote: {remote}")
        return report["exit_code"]

    php = args.php
    if not (Path(php).exists() or shutil.which(php)):
        eprint(f"error: PHP binary not found: {php}")
        return 2

    try:
        if args.mode == "proof":
            # Behavioural proof only: no version or INI fingerprint is used.
            fp = None
        else:
            fp = fingerprint(php)
            report["fingerprint"] = fp
    except Exception as exc:
        eprint(f"error: fingerprint failed: {exc}")
        return 2

    cgi = find_php_cgi(php, args.php_cgi)
    need_cgi = args.mode in ("auto", "session", "oom", "proof")

    if need_cgi and not cgi:
        eprint("warning: php-cgi not found; behavioral probes skipped")
        eprint("         pass --php-cgi, or install the php-cgi package")
    else:
        if args.mode in ("auto", "session", "proof") and cgi:
            report["session_probe"] = session_probe(php, cgi, args.timeout, args.keep)
        if args.mode in ("oom", "proof") and cgi:
            report["oom_probe"] = oom_probe(php, cgi, args.timeout, args.keep)

    verdict, reason, code, path = decide(
        report.get("fingerprint"), report.get("session_probe"), report.get("oom_probe")
    )
    report["verdict"] = verdict
    report["verdict_reason"] = reason
    report["exit_code"] = code
    report["decision_path"] = path

    if not args.verbose:
        for key in ("session_probe", "oom_probe"):
            probe = report.get(key)
            if probe:
                probe.pop("stdout", None)
                probe.pop("stderr", None)

    if args.explain:
        print(PROOF_DECISION_TREE)

    if args.json:
        print(json.dumps(report, indent=2))
    else:
        print(pretty_report(report))

    return code


if __name__ == "__main__":
    sys.exit(main())
