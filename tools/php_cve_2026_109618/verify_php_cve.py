#!/usr/bin/env python3
"""
verify_php_cve.py — self-contained verification for the PHP 8.5.12 security
release (CVE-2026-109618 / CVE-2026-109619).

The tool verifies, link by link, whether the *chain* that the upstream fix
addresses is present and reachable on a given system. It observes runtime
behaviour only; it does not attempt to obtain code execution, does not
corrupt memory deliberately, and does not exploit the vulnerability.

Chain links
------------
A1  unauthenticated request body controls parsing-time allocations
A2  an out-of-memory condition during request parsing
A3  the longjmp leaves request state partially initialized, and the request
    cleanup treats invalid data as valid
B1  session storage contents and the upload-progress field reach the
    request-startup path
B2  the session is decoded during request startup, before RINIT
B3  request-owned state survives its backing memory, and the next request in
    the same worker uses it before initialization resets it

Local checks need a PHP binary; the behavioural proof needs php-cgi.
Remote checks need an unauthenticated HTTP endpoint and a crafted session file
placed on the target (see --session-file).

Exit codes: 0 = fixed / links closed, 1 = vulnerable / links open,
2 = inconclusive or error.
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
import urllib.error
import urllib.request
from pathlib import Path

VERSION = "1.0"

FIXED_RELEASES = {
    (8, 5): (12, "8.5.12"),
    (8, 4): (27, "8.4.27"),
    (8, 3): (36, "8.3.36"),
    (8, 2): (35, "8.2.35"),
}

# The record used by upstream's ext/session/tests/rfc1867_no_user_code.phpt:
# an object with __wakeup(), one with __unserialize(), a Serializable payload,
# an enum shared through a back-reference, and an object of a missing class.
SESSION_RECORD = (
    b'w|O:1:"W":1:{s:1:"a";i:1;}'
    b'u|O:1:"U":1:{s:1:"a";i:2;}'
    b'c|C:4:"Cust":7:{payload}'
    b'e|a:2:{i:0;E:11:"Suit:Hearts";i:1;r:7;}'
    b'm|O:7:"Missing":1:{s:1:"x";i:3;}'
)

SESSION_ID = "detectpoc20261022"
PROGRESS_KEY = "upload_progress_key"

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

# Advisory mitigations, and the chain link each one is meant to cut.
MITIGATIONS = [
    ("memory_limit=-1 forced at pool/server level", "A2", "memory_limit"),
    ("post_max_size capped", "A1", "post_max_size"),
    ("upload_max_filesize below post_max_size", "A1", "upload_max_filesize"),
    ("session.upload_progress disabled", "B1", "session.upload_progress.enabled"),
]


# --------------------------------------------------------------------------- #
# helpers
# --------------------------------------------------------------------------- #
def eprint(*args: object) -> None:
    print(*args, file=sys.stderr)


def run(cmd: list[str], **kwargs) -> subprocess.CompletedProcess:
    if os.name == "nt":
        kwargs.setdefault("creationflags", subprocess.CREATE_NO_WINDOW)
    return subprocess.run(cmd, **kwargs)


def normalize_rc(rc: int) -> int:
    if os.name == "nt" and rc > 2**31 - 1:
        return rc - 2**32
    return rc


def is_fixed_version(ver: tuple[int, int, int]) -> tuple[bool, str | None]:
    if ver >= (8, 5, 12):
        return True, "8.5.12"
    branch = ver[:2]
    if branch in FIXED_RELEASES:
        patch, label = FIXED_RELEASES[branch]
        return ver >= (branch[0], branch[1], patch), label
    return False, None


def php_json(php: str, code: str, use_ini: bool = False, timeout: int = 20) -> dict:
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
        raise RuntimeError(f"unexpected php output: {out!r}") from exc


def find_php_cgi(php: str, explicit: str | None) -> str | None:
    if explicit:
        return explicit if Path(explicit).exists() else None
    candidate = Path(php).with_name("php-cgi.exe" if os.name == "nt" else "php-cgi")
    if candidate.exists():
        return str(candidate)
    return shutil.which("php-cgi")


def session_extension_ini_lines(php: str) -> list[str]:
    for use_ini in (False, True):
        try:
            info = php_json(
                php,
                "echo json_encode(['loaded' => extension_loaded('session'), "
                "'dir' => ini_get('extension_dir')]);",
                use_ini=use_ini,
            )
            if info["loaded"]:
                return []
            ext_dir = info.get("dir") or str(Path(php).parent / "ext")
            for name in ("php_session", "session"):
                for suffix in (".dll", ".so"):
                    if (Path(ext_dir) / (name + suffix)).exists():
                        return [f'extension_dir="{ext_dir}"', f"extension={name}"]
        except Exception:
            continue
    return []


# --------------------------------------------------------------------------- #
# local checks
# --------------------------------------------------------------------------- #
def local_fingerprint(php: str) -> dict:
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
    'memory_limit' => ini_get('memory_limit'),
    'post_max_size' => ini_get('post_max_size'),
    'upload_max_filesize' => ini_get('upload_max_filesize'),
    'extension_dir' => ini_get('extension_dir'),
]);
"""
    info = php_json(php, code, use_ini=False)
    ver = tuple(int(p) for p in info["version"].split(".")[:3])
    fixed, label = is_fixed_version(ver)
    hard_present = info.get("hard_limit_ini") is not None
    if fixed and hard_present:
        status, reason = "patched", "version and fix fingerprint agree"
    elif fixed:
        status, reason = "inconsistent", "version is fixed but memory_hard_limit_percent is absent"
    elif hard_present:
        status, reason = "patched", "vendor backport (fix fingerprint present)"
    else:
        status, reason = (
            "vulnerable",
            f"{info['version']} is older than {label}" if label else "unsupported/EOL branch",
        )
    info.update(
        {
            "php": php,
            "fixed_for_branch": label,
            "version_fixed": fixed,
            "hard_limit_present": hard_present,
            "status": status,
            "reason": reason,
        }
    )
    return info


def mitigation_audit(php: str) -> dict:
    """Check the advisory mitigations against the local configuration."""
    code = r"""
$keys = ['memory_limit', 'post_max_size', 'upload_max_filesize',
         'session.upload_progress.enabled', 'session.upload_progress.name',
         'auto_prepend_file', 'auto_append_file', 'error_reporting',
         'display_errors', 'max_input_vars', 'max_input_nesting_level'];
$out = [];
foreach ($keys as $k) {
    $out[$k] = ['value' => ini_get($k), 'access' => ini_get('access' === '' ? '' : $k)];
}
$out['ini_entries'] = [];
foreach (ini_get_all() as $k => $v) {
    if (str_contains($k, 'upload_progress') || $k === 'memory_limit' || $k === 'post_max_size') {
        $out['ini_entries'][$k] = $v['global_value'] ?? null;
    }
}
echo json_encode($out);
"""
    try:
        raw = php_json(php, code, use_ini=True)
    except Exception as exc:
        return {"status": "error", "reason": str(exc), "items": []}

    items = []
    for name, link, key in MITIGATIONS:
        value = raw.get(key, {}).get("value")
        if key == "memory_limit":
            ok = value == "-1"
            detail = f"memory_limit={value}"
            if value is not None and value != "-1":
                detail += " (application code can raise this with ini_set())"
        elif key == "post_max_size":
            ok = bool(value) and value not in ("0", "-1")
            detail = f"post_max_size={value}"
        elif key == "upload_max_filesize":
            post = raw.get("post_max_size", {}).get("value")
            ok = bool(value) and bool(post) and value != post
            detail = f"upload_max_filesize={value} (post_max_size={post})"
        else:
            ok = value in ("0", "", "Off", "off", False)
            detail = f"{key}={value}"
        items.append(
            {
                "mitigation": name,
                "cuts_link": link,
                "value": detail,
                "effective": bool(ok),
            }
        )
    return {
        "status": "ok",
        "items": items,
        "note": (
            "These mitigations reduce exposure on specific paths only; the PHP "
            "advisory states they do not make an installation safe."
        ),
    }


def cgi_env(script: Path, content_type: str, length: int, ini_path: Path, scan: Path) -> dict:
    env = os.environ.copy()
    env.update(
        {
            "REDIRECT_STATUS": "1",
            "REQUEST_METHOD": "POST",
            "CONTENT_TYPE": content_type,
            "CONTENT_LENGTH": str(length),
            "SCRIPT_FILENAME": str(script),
            "PATH_TRANSLATED": str(script),
            "QUERY_STRING": "",
            "SERVER_PROTOCOL": "HTTP/1.1",
            "GATEWAY_INTERFACE": "CGI/1.1",
            # php-cgi on Windows ignores all command-line options once it
            # detects CGI mode, so PHPRC is the portable way to configure it.
            "PHPRC": str(ini_path),
            "PHP_INI_SCAN_DIR": str(scan),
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
    ini: dict,
    timeout: int,
) -> dict:
    worker = tmp / worker_name
    worker.write_bytes(worker_source)
    scan = tmp / "ini-scan"
    scan.mkdir(exist_ok=True)
    ini_path = tmp / "php.ini"
    lines = ["[PHP]"]
    for key, value in ini.items():
        if key in ("session.save_path", "extension_dir") and value:
            value = f'"{value}"'
        lines.append(f"{key}={value}")
    lines.extend(session_extension_ini_lines(php))
    ini_path.write_text("\n".join(lines) + "\n", encoding="utf-8")

    proc = run(
        [cgi, "-q", "-f", str(worker)],
        input=body,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        env=cgi_env(worker, content_type, len(body), ini_path, scan),
        cwd=str(tmp),
        timeout=timeout,
    )
    return {
        "returncode": normalize_rc(proc.returncode),
        "stdout": proc.stdout.decode("utf-8", "replace"),
        "stderr": proc.stderr.decode("utf-8", "replace"),
    }


def multipart_body(session_id: str = SESSION_ID) -> tuple[bytes, str]:
    boundary = "---------------------------20896060251896012921717172737"
    body = (
        f"--{boundary}\r\n"
        f'Content-Disposition: form-data; name="PHPSESSID"\r\n\r\n{session_id}\r\n'
        f"--{boundary}\r\n"
        f'Content-Disposition: form-data; name="PHP_SESSION_UPLOAD_PROGRESS"\r\n\r\nkey\r\n'
        f"--{boundary}\r\n"
        f'Content-Disposition: form-data; name="file1"; filename="file1.txt"\r\n\r\n1\r\n'
        f"--{boundary}--\r\n"
    ).encode("ascii")
    return body, f"multipart/form-data; boundary={boundary}"


def local_session_proof(php: str, cgi: str, timeout: int, keep: bool) -> dict:
    """Link B2/B3: does the request-startup session decode destroy state?"""
    tmp = Path(tempfile.mkdtemp(prefix="php-cve-verify-"))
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
        exists = session_file.exists()
        content = session_file.read_bytes() if exists else b""
        preserved = content.startswith(SESSION_RECORD)
        progress = PROGRESS_KEY.encode() in content
        destroyed = "Session has been destroyed" in combined
        startup = "PHP Request Startup" in combined
        # The startup decode tried to resolve a class name. That is the
        # code-execution-capable branch: in a deployment where such a class
        # exists, resolving it would run user code before RINIT. Upstream's
        # rfc1867_no_user_code.phpt asserts this branch is unreachable after
        # the fix, so reaching it is the precondition, not the exploit.
        class_resolution = re.search(r"Class '[^']+' not found", combined) is not None
        worker_ok = "PROBE_OK" in combined
        if not worker_ok:
            status = "inconclusive"
            reason = "worker did not run"
        elif preserved and progress:
            status = "closed"
            reason = "startup decode kept every object incomplete and preserved the record"
        elif not preserved and (progress or destroyed):
            status = "open"
            reason = "startup decode resolved classes and destroyed the session record"
        else:
            status = "inconclusive"
            reason = "upload-progress handler did not update the session"
        return {
            "status": status,
            "reason": reason,
            "links": ["B1", "B2", "B3"],
            "worker_ok": worker_ok,
            "record_preserved": preserved,
            "progress_written": progress,
            "destroyed_warning": destroyed,
            "startup_warning": startup,
            "class_resolution_reached": class_resolution,
            "exec_capable_precondition": class_resolution,
            "session_bytes": len(content),
            "session_head": content[:120].decode("latin-1", "replace"),
            "output": combined[:1500],
            "returncode": result["returncode"],
            "tmpdir": str(tmp) if keep else None,
        }
    except Exception as exc:
        return {"status": "inconclusive", "reason": f"probe failed: {exc}"}
    finally:
        if not keep:
            shutil.rmtree(tmp, ignore_errors=True)


def oom_request_bodies() -> dict[str, bytes]:
    deep = "&".join(["a[]" + "[b]" * 63 + "=c" for _ in range(1000)]).encode()
    one = b"a=" + b"x" * (6 * 1024 * 1024)
    many = "&".join([f"k{i}=v{i}" for i in range(200000)]).encode()
    mixed = "a=" + "x" * (3 * 1024 * 1024)
    for i in range(100000):
        mixed += f"&k{i}=v{i}"
    return {
        "deep_nesting": deep,
        "single_large_value": one,
        "many_small_vars": many,
        "large_value_plus_vars": mixed.encode(),
    }


def local_oom_probe(php: str, cgi: str, timeout: int, keep: bool) -> dict:
    """Link A1/A2/A3: request-startup OOM handling.

    In a release build the corruption is silent, so a clean result does not
    prove the links are closed. A sanitized build turns the corruption into a
    visible error, which this probe detects.
    """
    tmp = Path(tempfile.mkdtemp(prefix="php-cve-verify-oom-"))
    try:
        cases = []
        for name, body in oom_request_bodies().items():
            res = run_cgi(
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
            out = res["stdout"] + res["stderr"]
            rc = res["returncode"]
            sanitizer = any(
                m in out
                for m in (
                    "AddressSanitizer",
                    "heap-use-after-free",
                    "heap-buffer-overflow",
                    "attempting free on address",
                    "Segmentation fault",
                    "stack overflow",
                )
            )
            crash_codes = (-1073741819, -1073741811, -11, -6, -7, -4, -8, 139, 134, 3221225477)
            crashed = rc in crash_codes
            clean = "Allowed memory size of 8388608 bytes exhausted" in out
            cases.append(
                {
                    "name": name,
                    "corrupted": bool(sanitizer or crashed),
                    "clean_fatal": clean,
                    "returncode": rc,
                    "sanitizer_report": sanitizer,
                    "output_tail": out.strip().splitlines()[-3:],
                }
            )
        corrupted = [c["name"] for c in cases if c["corrupted"]]
        if corrupted:
            status = "open"
            reason = "request-startup OOM left the process corrupted: " + ", ".join(corrupted)
        else:
            status = "silent"
            reason = (
                "every body produced a clean OOM fatal error; on a release build the "
                "corruption is silent, so this result does not close the link"
            )
        return {
            "status": status,
            "reason": reason,
            "links": ["A1", "A2", "A3"],
            "cases": cases,
            "tmpdir": str(tmp) if keep else None,
        }
    except Exception as exc:
        return {"status": "inconclusive", "reason": f"probe failed: {exc}"}
    finally:
        if not keep:
            shutil.rmtree(tmp, ignore_errors=True)


def scan_module(path: str) -> dict:
    """Fingerprint a PHP binary or module without executing it.

    The fix adds the `memory_hard_limit_percent` INI entry, so its name is a
    string literal inside the engine. Scanning for it tells you whether a
    given php8.dll / mod_php.so / php8apache.dll was built from the patched
    source, even when the file cannot be run as a CLI.
    """
    p = Path(path)
    if not p.exists():
        return {"path": path, "status": "error", "reason": "file not found"}
    try:
        blob = p.read_bytes()
    except Exception as exc:
        return {"path": path, "status": "error", "reason": str(exc)}
    has_fix = b"memory_hard_limit_percent" in blob
    versions = sorted(
        {m.decode() for m in re.findall(rb"\b(8\.\d+\.\d{1,2})\b", blob)},
        key=lambda s: [int(x) for x in s.split(".")],
    )
    sapis = [
        name.decode()
        for name in (b"apache2handler", b"fpm-fcgi", b"cgi-fcgi", b"cli-server", b"cli")
        if name in blob
    ]
    version = versions[-1] if versions else None
    if version:
        ver = tuple(int(x) for x in version.split("."))
        fixed, label = is_fixed_version(ver)
    else:
        fixed, label = None, None
    if has_fix:
        status = "patched"
        reason = "fix fingerprint present in the binary"
    elif fixed is False:
        status = "vulnerable"
        reason = f"no fix fingerprint and {version} < {label}" if label else "no fix fingerprint"
    elif fixed is None:
        status = "unknown"
        reason = "fix fingerprint absent; version could not be determined"
    else:
        status = "inconsistent"
        reason = f"version {version} looks fixed but the fix fingerprint is absent"
    return {
        "path": path,
        "size": len(blob),
        "status": status,
        "reason": reason,
        "version": version,
        "sapi_hint": sapis,
        "fix_fingerprint": has_fix,
    }


# --------------------------------------------------------------------------- #
# remote checks
# --------------------------------------------------------------------------- #
def http_request(
    url: str, body: bytes | None, headers: dict, timeout: int
) -> tuple[int, str, dict]:
    req = urllib.request.Request(url, data=body, headers=headers, method="POST" if body else "GET")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, resp.read(512 * 1024).decode("utf-8", "replace"), dict(resp.headers.items())
    except urllib.error.HTTPError as exc:
        payload = exc.read(256 * 1024).decode("utf-8", "replace") if exc.fp else ""
        return exc.code, payload, dict(exc.headers.items()) if exc.headers else {}
    except Exception as exc:
        return 0, f"request error: {exc}", {}


def remote_session_path(
    url: str, session_id: str, timeout: int, session_file: str | None = None
) -> dict:
    """Link B1/B2 over HTTP: is the startup decode reachable unauthenticated?

    When session_file points at the target's session file and is readable from
    where this tool runs, the check becomes conclusive: the crafted record
    either survives the upload-progress update or it does not.
    """
    before = None
    if session_file:
        p = Path(session_file)
        if p.exists():
            before = p.read_bytes()

    body, content_type = multipart_body(session_id)
    headers = {
        "Content-Type": content_type,
        "Cookie": f"PHPSESSID={session_id}",
        "User-Agent": f"php-cve-verify/{VERSION}",
    }
    status, payload, resp_headers = http_request(url, body, headers, timeout)
    markers = {
        "session_destroyed": "Session has been destroyed" in payload,
        "class_not_found": re.search(r"Class '[^']+' not found", payload) is not None,
        "decode_failed": "Failed to decode session object" in payload,
        "request_startup": "PHP Request Startup" in payload,
        "progress_key": PROGRESS_KEY in payload,
    }
    observed = [k for k, v in markers.items() if v]

    after = None
    file_state = None
    if session_file:
        p = Path(session_file)
        if p.exists():
            after = p.read_bytes()
        if before is not None:
            if after is None:
                # The session file was removed: the startup decode destroyed it.
                file_state = "open"
            else:
                preserved = after.startswith(SESSION_RECORD)
                if preserved:
                    file_state = "closed"
                elif (
                    markers["session_destroyed"]
                    or markers["decode_failed"]
                    or markers["class_not_found"]
                ):
                    file_state = "open"
                else:
                    file_state = "changed"
        elif after is not None:
            file_state = "missing_record"

    if file_state == "open":
        status_txt = "open"
        reason = "session record was destroyed by the startup decode (file inspected)"
    elif file_state == "closed":
        status_txt = "closed"
        reason = "session record survived the startup decode unchanged (file inspected)"
    elif file_state == "changed":
        status_txt = "open"
        reason = "session record was rewritten during the startup decode (file inspected)"
    elif markers["session_destroyed"] or markers["decode_failed"] or markers["class_not_found"]:
        status_txt = "open"
        reason = "startup-phase session decode failed: " + ", ".join(observed)
    elif markers["request_startup"]:
        status_txt = "inconclusive"
        reason = "startup diagnostics present but no decode failure: " + ", ".join(observed)
    elif status == 0:
        status_txt = "inconclusive"
        reason = payload[:200]
    else:
        status_txt = "unknown"
        reason = (
            "no startup diagnostics in the response and no session file access; "
            "pass --session-file to make this conclusive"
        )
    return {
        "status": status_txt,
        "reason": reason,
        "links": ["B1", "B2"],
        "http_status": status,
        "markers": markers,
        "session_file_state": file_state,
        "response_headers": {
            k: v for k, v in resp_headers.items() if k.lower() in ("server", "x-powered-by", "x-php-version")
        },
    }


def remote_oom_path(url: str, timeout: int, size_mb: int) -> dict:
    """Link A1/A2 over HTTP: can an unauthenticated body reach parsing-time OOM?

    Bounded: a single request of at most size_mb MiB. This costs the target
    some memory and CPU; it does not corrupt anything.
    """
    body = ("a=" + "x" * (size_mb * 1024 * 1024)).encode()
    headers = {
        "Content-Type": "application/x-www-form-urlencoded",
        "User-Agent": f"php-cve-verify/{VERSION}",
    }
    status, payload, resp_headers = http_request(url, body, headers, timeout)
    fatal = "Allowed memory size" in payload
    startup = "PHP Request Startup" in payload
    return {
        "status": "open" if (fatal or startup) else ("unknown" if status else "inconclusive"),
        "reason": (
            "target reported an OOM during request handling"
            if (fatal or startup)
            else f"no OOM diagnostics in the response (http {status})"
        ),
        "links": ["A1", "A2"],
        "http_status": status,
        "bytes_sent": len(body),
        "oom_reported": fatal,
        "startup_diagnostics": startup,
        "response_headers": {
            k: v for k, v in resp_headers.items() if k.lower() in ("server", "x-powered-by")
        },
    }


def remote_fingerprint(url: str, timeout: int) -> dict:
    status, payload, headers = http_request(url, None, {"User-Agent": f"php-cve-verify/{VERSION}"}, timeout)
    haystack = (
        "\n".join(
            [headers.get("X-Powered-By", ""), headers.get("Server", "")]
            + [f"{k}: {v}" for k, v in headers.items()]
        )
        + "\n"
        + payload
    )
    version = None
    match = re.search(r"php/(\d+\.\d+\.\d+)", haystack, re.IGNORECASE)
    if match:
        version = match.group(1)
    else:
        match = re.search(r"php\s*version\s*([0-9.]+)", payload, re.IGNORECASE)
        if match:
            version = match.group(1)
    info = {"http_status": status, "headers": {k: v for k, v in headers.items() if k.lower() in ("server", "x-powered-by")}}
    if version:
        ver = tuple(int(p) for p in version.split(".")[:3])
        fixed, label = is_fixed_version(ver)
        info.update(
            {
                "version": version,
                "status": "patched" if fixed else "vulnerable",
                "reason": f"{version} {'>=' if fixed else '<'} {label}" if label else "unsupported branch",
            }
        )
    else:
        info.update({"version": None, "status": "unknown", "reason": "no PHP version disclosed"})
    return info


# --------------------------------------------------------------------------- #
# reporting
# --------------------------------------------------------------------------- #
def build_chain_table(report: dict) -> list[dict]:
    """Map observations to the chain links they inform."""
    rows = []
    fp = report.get("fingerprint")
    sp = report.get("session_probe")
    op = report.get("oom_probe")
    rs = report.get("remote_session")
    ro = report.get("remote_oom")

    def row(link, desc, state, evidence):
        rows.append({"link": link, "description": desc, "state": state, "evidence": evidence})

    if fp:
        row("FIX", "fix present in this binary?", "CLOSED" if fp.get("status") == "patched" else "OPEN",
            fp.get("reason", ""))
    if sp:
        state = {"open": "OPEN", "closed": "CLOSED"}.get(sp.get("status"), "UNKNOWN")
        row("B2", "session decoded during request startup", state, sp.get("reason", ""))
    if rs:
        state = {"open": "OPEN", "closed": "CLOSED"}.get(rs.get("status"), "UNKNOWN")
        row("B1", "upload-progress path reachable unauthenticated", state, rs.get("reason", ""))
    if rs and rs.get("markers", {}).get("class_not_found"):
        row(
            "B2-exec",
            "startup path reaches class resolution (code-execution-capable branch)",
            "REACHABLE",
            "the startup decode tried to resolve a class name; upstream's "
            "rfc1867_no_user_code.phpt asserts this branch is unreachable after the fix",
        )
    if op:
        state = {"open": "OPEN", "silent": "UNKNOWN", "closed": "CLOSED"}.get(op.get("status"), "UNKNOWN")
        row("A1/A2", "OOM reachable during request parsing", state, op.get("reason", ""))
    if ro:
        state = {"open": "OPEN"}.get(ro.get("status"), "UNKNOWN")
        row("A1", "request body reaches parsing-time allocation", state, ro.get("reason", ""))
    if report.get("mitigations"):
        eff = [i for i in report["mitigations"]["items"] if i["effective"]]
        row("MIT", "advisory mitigations effective in this config", "PARTIAL" if eff else "NONE",
            "; ".join(f"{i['mitigation']} -> {i['value']}" for i in report["mitigations"]["items"]))
    return rows


def decide(report: dict) -> tuple[str, str, int]:
    fp = report.get("fingerprint")
    sp = report.get("session_probe")
    op = report.get("oom_probe")
    rs = report.get("remote_session")
    ro = report.get("remote_oom")

    open_signals = []
    closed_signals = []
    if sp and sp.get("status") == "open":
        open_signals.append("session startup decode destroys state (B1-B3)")
    if op and op.get("status") == "open":
        open_signals.append("request-startup OOM corrupts the process (A1-A3)")
    if rs and rs.get("status") == "open":
        open_signals.append("remote startup-phase session decode failure (B1-B2)")
    if ro and ro.get("status") == "open":
        open_signals.append("remote OOM during request parsing (A1-A2)")
    if fp and fp.get("status") == "vulnerable":
        open_signals.append(f"binary predates the fix ({fp.get('version')})")
    for mod in report.get("modules", []) or []:
        if mod.get("status") == "vulnerable":
            open_signals.append(
                f"module lacks the fix fingerprint ({mod.get('path')}, {mod.get('version')})"
            )

    if sp and sp.get("status") == "closed":
        closed_signals.append("local startup decode kept the session record intact (B2-B3)")
    if rs and rs.get("status") == "closed":
        closed_signals.append("remote startup decode kept the session record intact (B1-B2)")

    fp_vulnerable = bool(fp and fp.get("status") == "vulnerable")
    fp_patched = bool(fp and fp.get("status") == "patched")

    if open_signals and fp_vulnerable and closed_signals:
        return (
            "INCONCLUSIVE",
            "version says vulnerable but a behavioural probe passed; check which "
            "binary actually serves traffic",
            2,
        )
    if open_signals:
        return "CHAIN PRESENT", "; ".join(open_signals), 1
    if closed_signals:
        reason = "; ".join(closed_signals)
        if fp_patched:
            reason += f"; {fp.get('reason')}"
        return "CHAIN CLOSED", reason, 0
    if fp_patched:
        return "CHAIN CLOSED (version only)", "fix present; behavioural probes unavailable", 0
    return "INCONCLUSIVE", "not enough evidence", 2


def pretty(report: dict) -> str:
    out = ["PHP CVE-2026-109618 / CVE-2026-109619 chain verification", "=" * 60]
    fp = report.get("fingerprint")
    if fp:
        out += [
            f"Target binary    : {fp.get('php')}",
            f"Version          : {fp.get('version')} ({fp.get('sapi')}, ZTS={fp.get('zts')})",
            f"Fix fingerprint  : {fp.get('status').upper()} - {fp.get('reason')}",
            "",
        ]
    mods = report.get("modules")
    if mods:
        out += ["Module fingerprints (scanned, not executed)"]
        for m in mods:
            out.append(
                f"  {m.get('status','').upper():<12} {m.get('path')}"
                f"  version={m.get('version')} sapi_hint={m.get('sapi_hint')}"
            )
            out.append(f"              {m.get('reason')}")
        out.append("")
    sp = report.get("session_probe")
    if sp:
        out += [
            "B-link local proof (session/upload progress)",
            f"  status           : {sp.get('status')}",
            f"  reason           : {sp.get('reason')}",
            f"  record preserved : {sp.get('record_preserved')}",
            f"  destroyed warning: {sp.get('destroyed_warning')}",
            "",
        ]
    op = report.get("oom_probe")
    if op:
        out += [
            "A-link local probe (request-startup OOM)",
            f"  status           : {op.get('status')}",
            f"  reason           : {op.get('reason')}",
        ]
        for c in op.get("cases", []):
            out.append(f"    - {c['name']:<24} corrupted={c['corrupted']!s:<5} exit={c['returncode']}")
        out.append("")
    rs = report.get("remote_session")
    if rs:
        out += [
            "B-link remote probe",
            f"  status           : {rs.get('status')}",
            f"  reason           : {rs.get('reason')}",
            f"  http status      : {rs.get('http_status')}",
            "",
        ]
    ro = report.get("remote_oom")
    if ro:
        out += [
            "A-link remote probe",
            f"  status           : {ro.get('status')}",
            f"  reason           : {ro.get('reason')}",
            f"  bytes sent       : {ro.get('bytes_sent')}",
            "",
        ]
    mit = report.get("mitigations")
    if mit and mit.get("items"):
        out += ["Advisory mitigations"]
        for item in mit["items"]:
            mark = "OK  " if item["effective"] else "OPEN"
            out.append(f"  [{mark}] cuts {item['cuts_link']}: {item['mitigation']} ({item['value']})")
        out.append("")
    out += ["Chain status"]
    for row in build_chain_table(report):
        out.append(f"  {row['link']:<7} {row['state']:<8} {row['description']}")
        out.append(f"          {row['evidence']}")
    out += ["=" * 60, f"VERDICT: {report['verdict']} - {report['verdict_reason']}",
            f"Exit code: {report['exit_code']}"]
    return "\n".join(out)


# --------------------------------------------------------------------------- #
# main
# --------------------------------------------------------------------------- #
def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--php", default="php", help="local php binary (for fingerprint and local probes)")
    p.add_argument("--php-cgi", default=None, help="local php-cgi binary")
    p.add_argument("--url", default=None, help="base URL of an unauthenticated endpoint")
    p.add_argument(
        "--module",
        action="append",
        default=[],
        help="PHP binary or module to fingerprint without running it "
        "(e.g. mod_php.so, php8apache.dll); repeatable",
    )
    p.add_argument("--endpoint", default=None, help="path appended to --url (default: /)")
    p.add_argument(
        "--mode",
        choices=("all", "fingerprint", "session", "oom", "mitigations", "remote"),
        default="all",
    )
    p.add_argument("--session-id", default=SESSION_ID, help="session id to use in the probes")
    p.add_argument(
        "--session-file",
        default=None,
        help="path to the session file on the target (e.g. /var/lib/php/sess_<id>); "
        "makes the remote B-link check conclusive",
    )
    p.add_argument(
        "--session-write",
        action="store_true",
        help="write the crafted session record to --session-file before probing",
    )
    p.add_argument(
        "--oom-size-mb",
        type=int,
        default=4,
        help="size of the bounded remote OOM probe body (default 4 MiB)",
    )
    p.add_argument("--timeout", type=int, default=30)
    p.add_argument("--json", action="store_true")
    p.add_argument("--keep", action="store_true", help="keep temporary probe directories")
    p.add_argument("--verbose", action="store_true")
    args = p.parse_args(argv)

    report: dict = {"verdict": None, "verdict_reason": "", "exit_code": 2}

    if args.module:
        report["modules"] = [scan_module(m) for m in args.module]
        for mod in report["modules"]:
            if mod.get("status") == "vulnerable":
                report.setdefault("module_open", []).append(mod["path"])

    if args.mode != "remote":
        php = args.php
        have_php = bool(Path(php).exists() or shutil.which(php))
        if not have_php and not args.module:
            eprint(f"error: PHP binary not found: {php}")
            return 2
        if have_php:
            try:
                report["fingerprint"] = local_fingerprint(php)
            except Exception as exc:
                eprint(f"error: fingerprint failed: {exc}")
                return 2
        else:
            eprint(f"note: {php} not found; running with module fingerprints only")

        cgi = find_php_cgi(php, args.php_cgi) if have_php else None
        if args.mode in ("all", "session", "oom") and have_php and cgi:
            if args.mode in ("all", "session"):
                report["session_probe"] = local_session_proof(php, cgi, args.timeout, args.keep)
            if args.mode in ("all", "oom"):
                report["oom_probe"] = local_oom_probe(php, cgi, args.timeout, args.keep)
        elif args.mode in ("all", "session", "oom") and have_php:
            eprint("warning: php-cgi not found; local behavioural probes skipped")
        if args.mode in ("all", "mitigations") and have_php:
            report["mitigations"] = mitigation_audit(php)

    if args.url and args.mode in ("all", "remote"):
        base = args.url.rstrip("/")
        endpoint = args.endpoint if args.endpoint is not None else "/"
        target = base + ("" if endpoint.startswith("/") else "/") + endpoint
        if args.session_file and args.session_write:
            sp = Path(args.session_file)
            sp.parent.mkdir(parents=True, exist_ok=True)
            sp.write_bytes(SESSION_RECORD)
            eprint(f"crafted session record written to {sp}")
        report["remote_fingerprint"] = remote_fingerprint(target, args.timeout)
        report["remote_session"] = remote_session_path(
            target, args.session_id, args.timeout, args.session_file
        )
        report["remote_oom"] = remote_oom_path(target, args.timeout, args.oom_size_mb)

    verdict, reason, code = decide(report)
    report["verdict"] = verdict
    report["verdict_reason"] = reason
    report["exit_code"] = code
    report["chain"] = build_chain_table(report)

    if not args.verbose:
        for key in ("session_probe", "oom_probe"):
            probe = report.get(key)
            if probe:
                probe.pop("output", None)
                for case in probe.get("cases", []):
                    case.pop("output_tail", None)

    if args.json:
        print(json.dumps(report, indent=2))
    else:
        print(pretty(report))
    return code


if __name__ == "__main__":
    sys.exit(main())
