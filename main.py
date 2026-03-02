from __future__ import annotations

import json
import os
import platform
import plistlib
import re
import shlex
import shutil
import subprocess
import sys
from collections import deque
from pathlib import Path
from typing import Any

from mcp.server.fastmcp import FastMCP

mcp = FastMCP("launchd")

LAUNCHCTL_BIN = "launchctl"
DEFAULT_LABEL_PREFIX = "link.igtm.launchd-mcp"
TASK_ROOT = Path("~/.local/share/launchd-mcp/tasks").expanduser()
LOG_ROOT = Path("~/.local/share/launchd-mcp/logs").expanduser()
USER_LAUNCH_AGENTS = Path("~/Library/LaunchAgents").expanduser()
ALLOWED_PROCESS_TYPES = {"Background", "Standard", "Adaptive", "Interactive"}


def _run_launchctl(args: list[str], timeout_sec: float = 20.0) -> dict[str, Any]:
    if platform.system() != "Darwin":
        return {
            "ok": False,
            "command": " ".join([LAUNCHCTL_BIN, *args]),
            "exit_code": None,
            "stdout": "",
            "stderr": "This tool only works on macOS (Darwin).",
        }

    command = [LAUNCHCTL_BIN, *args]
    try:
        completed = subprocess.run(
            command,
            capture_output=True,
            text=True,
            timeout=timeout_sec,
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        return {
            "ok": False,
            "command": " ".join(shlex.quote(part) for part in command),
            "exit_code": None,
            "stdout": exc.stdout or "",
            "stderr": f"launchctl timed out after {timeout_sec} seconds.",
        }

    return {
        "ok": completed.returncode == 0,
        "command": " ".join(shlex.quote(part) for part in command),
        "exit_code": completed.returncode,
        "stdout": completed.stdout.strip(),
        "stderr": completed.stderr.strip(),
    }


def _format_result(result: dict[str, Any]) -> str:
    return json.dumps(result, ensure_ascii=True, indent=2)


def _ok_result(command: str, stdout: str = "", details: dict[str, Any] | None = None) -> str:
    body: dict[str, Any] = {
        "ok": True,
        "command": command,
        "exit_code": 0,
        "stdout": stdout,
        "stderr": "",
    }
    if details:
        body["details"] = details
    return _format_result(body)


def _error_result(command: str, message: str, details: dict[str, Any] | None = None) -> str:
    body: dict[str, Any] = {
        "ok": False,
        "command": command,
        "exit_code": None,
        "stdout": "",
        "stderr": message,
    }
    if details:
        body["details"] = details
    return _format_result(body)


def _sanitize_task_name(task_name: str) -> str:
    sanitized = re.sub(r"[^a-zA-Z0-9_.-]+", "-", task_name.strip())
    return sanitized.strip(".-")


def _current_uid() -> int:
    return os.getuid()


def _resolve_python_bin(requested_python_bin: str | None = None) -> str | None:
    if requested_python_bin:
        explicit = Path(requested_python_bin).expanduser()
        if explicit.exists():
            return str(explicit.resolve())
        resolved = shutil.which(requested_python_bin)
        return resolved

    return shutil.which("python3") or shutil.which("python") or sys.executable


def _default_path_env(extra_paths: list[str] | None = None) -> str:
    path_parts = [
        "/opt/homebrew/bin",
        "/usr/local/bin",
        "/usr/bin",
        "/bin",
        "/usr/sbin",
        "/sbin",
    ]
    if extra_paths:
        path_parts = [*extra_paths, *path_parts]
    seen = set()
    deduped = []
    for part in path_parts:
        if part and part not in seen:
            deduped.append(part)
            seen.add(part)
    return ":".join(deduped)


def _domain_target_for_current_user() -> str:
    return f"gui/{_current_uid()}"


def _service_target(label: str) -> str:
    return f"{_domain_target_for_current_user()}/{label}"


def _tail_lines(path: Path, lines: int) -> str:
    if lines <= 0:
        return ""
    if not path.exists():
        return ""
    try:
        with path.open("r", encoding="utf-8", errors="replace") as f:
            last_lines = deque(f, maxlen=lines)
    except OSError:
        return ""
    return "".join(last_lines).rstrip("\n")


def _parse_octal_umask(umask: str) -> int | None:
    value = umask.strip().lower()
    if value.startswith("0o"):
        value = value[2:]
    if not value or re.search(r"[^0-7]", value):
        return None
    return int(value, 8)


def _parse_launchctl_print_summary(raw_print_output: str) -> dict[str, Any]:
    summary: dict[str, Any] = {}
    patterns = {
        "pid": r"^\s*pid\s*=\s*(\d+)\s*$",
        "last_exit_status": r"^\s*last exit code\s*=\s*(-?\d+)\s*$",
        "state": r"^\s*state\s*=\s*([^\n]+)\s*$",
    }
    for key, pattern in patterns.items():
        m = re.search(pattern, raw_print_output, flags=re.MULTILINE)
        if m:
            value = m.group(1).strip()
            if key in {"pid", "last_exit_status"}:
                try:
                    summary[key] = int(value)
                except ValueError:
                    summary[key] = value
            else:
                summary[key] = value

    disabled_matches = re.findall(r"^\s*disabled\s*=\s*(true|false)\s*$", raw_print_output, flags=re.MULTILINE)
    if disabled_matches:
        summary["disabled"] = disabled_matches[-1] == "true"
    return summary


@mcp.tool()
def list_services(label_filter: str | None = None) -> str:
    """List launchd services from `launchctl list`.

    Args:
        label_filter: Optional substring filter for the service label.
    """
    result = _run_launchctl(["list"])
    if not result["ok"] or not label_filter:
        return _format_result(result)

    lines = result["stdout"].splitlines()
    if len(lines) <= 1:
        return _format_result(result)

    header, *rows = lines
    filtered_rows = [
        row for row in rows if label_filter.lower() in row.lower()
    ]
    result["stdout"] = "\n".join([header, *filtered_rows]) if filtered_rows else ""
    return _format_result(result)


@mcp.tool()
def print_service(target: str) -> str:
    """Print detailed state for a launchd target via `launchctl print`.

    Args:
        target: A launchd target, e.g. "system/com.apple.cfprefsd.xpc.daemon" or "gui/501/com.example.app".
    """
    return _format_result(_run_launchctl(["print", target]))


@mcp.tool()
def kickstart_service(target: str, kill_existing: bool = True) -> str:
    """Start or restart a service via `launchctl kickstart`.

    Args:
        target: A launchd target, e.g. "gui/501/com.example.app".
        kill_existing: If true, pass `-k` to kill any running instance first.
    """
    args = ["kickstart"]
    if kill_existing:
        args.append("-k")
    args.append(target)
    return _format_result(_run_launchctl(args))


@mcp.tool()
def bootstrap_service(domain_target: str, plist_path: str) -> str:
    """Load a launchd plist into a domain via `launchctl bootstrap`.

    Args:
        domain_target: Domain like "system", "user/501", or "gui/501".
        plist_path: Absolute path to a LaunchAgent/LaunchDaemon plist.
    """
    plist = Path(plist_path).expanduser()
    if not plist.exists():
        return _format_result(
            {
                "ok": False,
                "command": f"{LAUNCHCTL_BIN} bootstrap {domain_target} {plist}",
                "exit_code": None,
                "stdout": "",
                "stderr": f"plist not found: {plist}",
            }
        )
    return _format_result(_run_launchctl(["bootstrap", domain_target, str(plist)]))


@mcp.tool()
def bootout_service(target: str) -> str:
    """Unload or remove a service/domain via `launchctl bootout`.

    Args:
        target: Service or domain target accepted by launchctl bootout.
    """
    return _format_result(_run_launchctl(["bootout", target]))


@mcp.tool()
def enable_service(service_target: str) -> str:
    """Enable a service via `launchctl enable`.

    Args:
        service_target: Service target like "system/com.example.daemon" or "gui/501/com.example.agent".
    """
    return _format_result(_run_launchctl(["enable", service_target]))


@mcp.tool()
def disable_service(service_target: str) -> str:
    """Disable a service via `launchctl disable`.

    Args:
        service_target: Service target like "system/com.example.daemon" or "gui/501/com.example.agent".
    """
    return _format_result(_run_launchctl(["disable", service_target]))


@mcp.tool()
def list_plists(scope: str = "all") -> str:
    """List available launchd plist files from common locations.

    Args:
        scope: "all", "system", or "user".
    """
    scope_norm = scope.lower().strip()
    if scope_norm not in {"all", "system", "user"}:
        return _format_result(
            {
                "ok": False,
                "command": "list_plists",
                "exit_code": None,
                "stdout": "",
                "stderr": 'scope must be one of: "all", "system", "user"',
            }
        )

    system_dirs = [Path("/Library/LaunchDaemons"), Path("/Library/LaunchAgents")]
    user_dirs = [Path("~/Library/LaunchAgents").expanduser()]

    selected_dirs: list[Path]
    if scope_norm == "system":
        selected_dirs = system_dirs
    elif scope_norm == "user":
        selected_dirs = user_dirs
    else:
        selected_dirs = [*system_dirs, *user_dirs]

    found = []
    for directory in selected_dirs:
        if not directory.exists():
            continue
        for plist in sorted(directory.glob("*.plist")):
            found.append(str(plist))

    return _format_result(
        {
            "ok": True,
            "command": "list_plists",
            "exit_code": 0,
            "stdout": "\n".join(found),
            "stderr": "",
        }
    )


@mcp.tool()
def create_or_update_python_task(
    task_name: str,
    python_script: str,
    label_prefix: str = DEFAULT_LABEL_PREFIX,
    run_at_load: bool = True,
    start_interval_seconds: int | None = None,
    start_calendar: dict[str, int] | list[dict[str, int]] | None = None,
    watch_paths_csv: str | None = None,
    queue_directories_csv: str | None = None,
    working_directory: str | None = None,
    python_bin: str | None = None,
    extra_path_csv: str | None = None,
    keep_alive: bool | dict[str, Any] | None = None,
    throttle_interval_seconds: int | None = None,
    process_type: str | None = None,
    nice: int | None = None,
    umask: str | None = None,
    hard_resource_limits: dict[str, int] | None = None,
    replace_existing: bool = True,
) -> str:
    """Create/update a LaunchAgent from a Python script string and load it.

    Args:
        task_name: Human friendly task name. Will be sanitized for label suffix.
        python_script: Python source code to execute.
        label_prefix: Reverse-domain prefix (e.g. "link.igtm.launchd-mcp").
        run_at_load: Whether to run immediately after load.
        start_interval_seconds: Optional StartInterval in seconds.
        start_calendar: Optional object/array for StartCalendarInterval.
        watch_paths_csv: Optional comma-separated list for WatchPaths.
        queue_directories_csv: Optional comma-separated list for QueueDirectories.
        working_directory: Optional WorkingDirectory. Defaults to task directory.
        python_bin: Optional python executable path. Defaults to python3 on PATH.
        extra_path_csv: Optional comma-separated PATH entries prepended in plist.
        keep_alive: Optional KeepAlive (bool or object).
        throttle_interval_seconds: Optional ThrottleInterval in seconds.
        process_type: Optional ProcessType (Background/Standard/Adaptive/Interactive).
        nice: Optional Nice value.
        umask: Optional octal umask like "022" or "0o022".
        hard_resource_limits: Optional HardResourceLimits object.
        replace_existing: If true, bootout existing service first.
    """
    if platform.system() != "Darwin":
        return _error_result("create_or_update_python_task", "This tool only works on macOS (Darwin).")

    safe_name = _sanitize_task_name(task_name)
    if not safe_name:
        return _error_result("create_or_update_python_task", "task_name produced an empty label suffix after sanitization.")

    label_prefix_norm = label_prefix.strip().strip(".")
    if not label_prefix_norm:
        return _error_result("create_or_update_python_task", "label_prefix must not be empty.")
    if re.search(r"[^a-zA-Z0-9_.-]", label_prefix_norm):
        return _error_result("create_or_update_python_task", "label_prefix contains invalid characters.")

    label = f"{label_prefix_norm}.{safe_name}"

    task_dir = TASK_ROOT / label
    script_path = task_dir / "task.py"
    task_dir.mkdir(parents=True, exist_ok=True)
    script_path.write_text(python_script, encoding="utf-8")

    LOG_ROOT.mkdir(parents=True, exist_ok=True)
    USER_LAUNCH_AGENTS.mkdir(parents=True, exist_ok=True)
    stdout_log = LOG_ROOT / f"{label}.out.log"
    stderr_log = LOG_ROOT / f"{label}.err.log"

    wd = Path(working_directory).expanduser() if working_directory else task_dir
    wd.mkdir(parents=True, exist_ok=True)

    python_exe = _resolve_python_bin(python_bin)
    if not python_exe:
        return _error_result(
            "create_or_update_python_task",
            f"python executable not found: {python_bin or 'python3/python'}",
            {"label": label, "script_path": str(script_path)},
        )

    extra_paths = [p.strip() for p in (extra_path_csv or "").split(",") if p.strip()]
    plist_obj: dict[str, Any] = {
        "Label": label,
        "ProgramArguments": [python_exe, str(script_path)],
        "RunAtLoad": run_at_load,
        "WorkingDirectory": str(wd),
        "StandardOutPath": str(stdout_log),
        "StandardErrorPath": str(stderr_log),
        "EnvironmentVariables": {
            "PATH": _default_path_env(extra_paths),
            "PYTHONUNBUFFERED": "1",
        },
    }

    if start_interval_seconds is not None:
        if start_interval_seconds <= 0:
            return _error_result("create_or_update_python_task", "start_interval_seconds must be > 0.")
        plist_obj["StartInterval"] = int(start_interval_seconds)

    if start_calendar is not None:
        if not isinstance(start_calendar, (dict, list)):
            return _error_result("create_or_update_python_task", "start_calendar must be an object or array.")
        plist_obj["StartCalendarInterval"] = start_calendar

    if watch_paths_csv:
        plist_obj["WatchPaths"] = [p.strip() for p in watch_paths_csv.split(",") if p.strip()]
    if queue_directories_csv:
        plist_obj["QueueDirectories"] = [p.strip() for p in queue_directories_csv.split(",") if p.strip()]
    if keep_alive is not None:
        if not isinstance(keep_alive, (bool, dict)):
            return _error_result("create_or_update_python_task", "keep_alive must be bool or object.")
        plist_obj["KeepAlive"] = keep_alive
    if throttle_interval_seconds is not None:
        if throttle_interval_seconds <= 0:
            return _error_result("create_or_update_python_task", "throttle_interval_seconds must be > 0.")
        plist_obj["ThrottleInterval"] = int(throttle_interval_seconds)
    if process_type is not None:
        if process_type not in ALLOWED_PROCESS_TYPES:
            allowed = ", ".join(sorted(ALLOWED_PROCESS_TYPES))
            return _error_result("create_or_update_python_task", f"process_type must be one of: {allowed}")
        plist_obj["ProcessType"] = process_type
    if nice is not None:
        if not -20 <= nice <= 20:
            return _error_result("create_or_update_python_task", "nice must be between -20 and 20.")
        plist_obj["Nice"] = int(nice)
    if umask is not None:
        parsed_umask = _parse_octal_umask(umask)
        if parsed_umask is None:
            return _error_result("create_or_update_python_task", "umask must be octal, e.g. 022 or 0o022.")
        plist_obj["Umask"] = parsed_umask
    if hard_resource_limits is not None:
        if not isinstance(hard_resource_limits, dict):
            return _error_result("create_or_update_python_task", "hard_resource_limits must be an object.")
        plist_obj["HardResourceLimits"] = hard_resource_limits

    plist_path = USER_LAUNCH_AGENTS / f"{label}.plist"
    with plist_path.open("wb") as f:
        plistlib.dump(plist_obj, f, sort_keys=False)

    domain = _domain_target_for_current_user()
    service_target = _service_target(label)
    lifecycle: list[dict[str, Any]] = []
    if replace_existing:
        lifecycle.append(_run_launchctl(["bootout", service_target]))
    lifecycle.append(_run_launchctl(["bootstrap", domain, str(plist_path)]))
    if run_at_load:
        lifecycle.append(_run_launchctl(["kickstart", "-k", service_target]))

    required_ops = ["bootstrap"]
    if run_at_load:
        required_ops.append("kickstart")
    success = True
    for op in required_ops:
        op_step = next((step for step in lifecycle if f"launchctl {op}" in step["command"]), None)
        if not op_step or not op_step["ok"]:
            success = False
            break
    command = f"{LAUNCHCTL_BIN} bootstrap {domain} {plist_path}"
    if success:
        return _ok_result(
            command,
            stdout=f"created/updated task: {label}",
            details={
                "label": label,
                "plist_path": str(plist_path),
                "script_path": str(script_path),
                "stdout_log": str(stdout_log),
                "stderr_log": str(stderr_log),
                "service_target": service_target,
                "lifecycle": lifecycle,
            },
        )
    return _error_result(
        command,
        "Failed to load task into launchd. Check lifecycle details.",
        details={
            "label": label,
            "plist_path": str(plist_path),
            "script_path": str(script_path),
            "service_target": service_target,
            "lifecycle": lifecycle,
        },
    )


@mcp.tool()
def remove_python_task(task_name: str, label_prefix: str = DEFAULT_LABEL_PREFIX, delete_files: bool = True) -> str:
    """Unload and remove a task created by create_or_update_python_task.

    Args:
        task_name: The original task name.
        label_prefix: Reverse-domain prefix used for task label.
        delete_files: If true, remove script/plist/log files.
    """
    safe_name = _sanitize_task_name(task_name)
    if not safe_name:
        return _error_result("remove_python_task", "task_name produced an empty label suffix after sanitization.")
    label = f"{label_prefix.strip().strip('.')}.{safe_name}"

    plist_path = USER_LAUNCH_AGENTS / f"{label}.plist"
    service_target = _service_target(label)
    lifecycle = [_run_launchctl(["bootout", service_target])]

    removed: dict[str, bool] = {}
    if delete_files:
        task_dir = TASK_ROOT / label
        stdout_log = LOG_ROOT / f"{label}.out.log"
        stderr_log = LOG_ROOT / f"{label}.err.log"

        if plist_path.exists():
            plist_path.unlink()
            removed["plist"] = True
        if task_dir.exists():
            shutil.rmtree(task_dir)
            removed["task_dir"] = True
        if stdout_log.exists():
            stdout_log.unlink()
            removed["stdout_log"] = True
        if stderr_log.exists():
            stderr_log.unlink()
            removed["stderr_log"] = True

    return _ok_result(
        f"{LAUNCHCTL_BIN} bootout {_service_target(label)}",
        stdout=f"removed task: {label}",
        details={"label": label, "lifecycle": lifecycle, "removed_files": removed},
    )


@mcp.tool()
def list_python_tasks(label_prefix: str = DEFAULT_LABEL_PREFIX) -> str:
    """List managed tasks matching `{label_prefix}.*`.

    Args:
        label_prefix: Reverse-domain prefix used for managed task labels.
    """
    prefix = label_prefix.strip().strip(".")
    if not prefix:
        return _error_result("list_python_tasks", "label_prefix must not be empty.")

    USER_LAUNCH_AGENTS.mkdir(parents=True, exist_ok=True)
    TASK_ROOT.mkdir(parents=True, exist_ok=True)
    LOG_ROOT.mkdir(parents=True, exist_ok=True)

    items: list[dict[str, Any]] = []
    for plist_path in sorted(USER_LAUNCH_AGENTS.glob(f"{prefix}.*.plist")):
        label = plist_path.stem
        service_target = _service_target(label)
        task_dir = TASK_ROOT / label
        script_path = task_dir / "task.py"
        stdout_log = LOG_ROOT / f"{label}.out.log"
        stderr_log = LOG_ROOT / f"{label}.err.log"
        launchctl_print_summary: dict[str, Any] | None = None
        if platform.system() == "Darwin":
            print_result = _run_launchctl(["print", service_target])
            if print_result["ok"] and print_result["stdout"]:
                launchctl_print_summary = _parse_launchctl_print_summary(print_result["stdout"])
            else:
                launchctl_print_summary = {
                    "ok": print_result["ok"],
                    "exit_code": print_result["exit_code"],
                    "stderr": print_result["stderr"],
                }
        items.append(
            {
                "label": label,
                "service_target": service_target,
                "plist_path": str(plist_path),
                "script_path": str(script_path),
                "script_exists": script_path.exists(),
                "stdout_log_path": str(stdout_log),
                "stderr_log_path": str(stderr_log),
                "stdout_log_exists": stdout_log.exists(),
                "stderr_log_exists": stderr_log.exists(),
                "status": launchctl_print_summary,
            }
        )

    launchctl_filtered: dict[str, Any] | None = None
    if platform.system() == "Darwin":
        raw = _run_launchctl(["list"])
        if raw["ok"] and raw["stdout"]:
            lines = raw["stdout"].splitlines()
            if lines:
                header, *rows = lines
                matched = [row for row in rows if prefix in row]
                raw["stdout"] = "\n".join([header, *matched]) if matched else ""
        launchctl_filtered = raw

    return _ok_result(
        "list_python_tasks",
        stdout="\n".join(item["label"] for item in items),
        details={
            "label_prefix": prefix,
            "count": len(items),
            "tasks": items,
            "launchctl_list_filtered": launchctl_filtered,
        },
    )


@mcp.tool()
def get_python_task_logs(
    task_name: str | None = None,
    label_prefix: str = DEFAULT_LABEL_PREFIX,
    lines: int = 200,
    include_stdout: bool = True,
    include_stderr: bool = True,
) -> str:
    """Fetch per-task execution logs (stdout/stderr).

    Args:
        task_name: Optional original task name. If omitted, return logs for all matching tasks.
        label_prefix: Reverse-domain prefix used for managed task labels.
        lines: Number of tail lines to return from each log file.
        include_stdout: Include stdout logs.
        include_stderr: Include stderr logs.
    """
    prefix = label_prefix.strip().strip(".")
    if not prefix:
        return _error_result("get_python_task_logs", "label_prefix must not be empty.")
    if lines < 1:
        return _error_result("get_python_task_logs", "lines must be >= 1.")
    if not include_stdout and not include_stderr:
        return _error_result("get_python_task_logs", "include_stdout/include_stderr are both false.")

    labels: list[str] = []
    if task_name:
        safe_name = _sanitize_task_name(task_name)
        if not safe_name:
            return _error_result("get_python_task_logs", "task_name produced an empty label suffix after sanitization.")
        labels = [f"{prefix}.{safe_name}"]
    else:
        labels = sorted(path.stem for path in USER_LAUNCH_AGENTS.glob(f"{prefix}.*.plist"))

    logs: list[dict[str, Any]] = []
    for label in labels:
        stdout_path = LOG_ROOT / f"{label}.out.log"
        stderr_path = LOG_ROOT / f"{label}.err.log"

        entry: dict[str, Any] = {"label": label}
        if include_stdout:
            entry["stdout_log_path"] = str(stdout_path)
            entry["stdout_exists"] = stdout_path.exists()
            entry["stdout_tail"] = _tail_lines(stdout_path, lines)
        if include_stderr:
            entry["stderr_log_path"] = str(stderr_path)
            entry["stderr_exists"] = stderr_path.exists()
            entry["stderr_tail"] = _tail_lines(stderr_path, lines)
        logs.append(entry)

    summary = "\n".join(entry["label"] for entry in logs)
    return _ok_result(
        "get_python_task_logs",
        stdout=summary,
        details={
            "label_prefix": prefix,
            "lines": lines,
            "count": len(logs),
            "logs": logs,
        },
    )


def main() -> None:
    mcp.run(transport="stdio")

if __name__ == "__main__":
    main()
