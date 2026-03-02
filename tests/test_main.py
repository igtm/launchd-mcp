import json
import plistlib
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import main


def test_sanitize_task_name() -> None:
    assert main._sanitize_task_name("  hello world  ") == "hello-world"
    assert main._sanitize_task_name("a/b:c") == "a-b-c"


def test_parse_octal_umask() -> None:
    assert main._parse_octal_umask("022") == 0o22
    assert main._parse_octal_umask("0o077") == 0o77
    assert main._parse_octal_umask("89") is None


def test_parse_launchctl_print_summary() -> None:
    output = """
state = running
pid = 1234
last exit code = 0
disabled = false
"""
    summary = main._parse_launchctl_print_summary(output)
    assert summary["state"] == "running"
    assert summary["pid"] == 1234
    assert summary["last_exit_status"] == 0
    assert summary["disabled"] is False


def test_resolve_python_bin_with_command_name(monkeypatch) -> None:
    monkeypatch.setattr(main.shutil, "which", lambda name: "/usr/bin/python3" if name == "python3" else None)
    resolved = main._resolve_python_bin("python3")
    assert resolved == "/usr/bin/python3"


def test_create_or_update_python_task_writes_plist_and_uses_options(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setattr(main.platform, "system", lambda: "Darwin")
    monkeypatch.setattr(main, "TASK_ROOT", tmp_path / "tasks")
    monkeypatch.setattr(main, "LOG_ROOT", tmp_path / "logs")
    monkeypatch.setattr(main, "USER_LAUNCH_AGENTS", tmp_path / "LaunchAgents")
    monkeypatch.setattr(main, "_domain_target_for_current_user", lambda: "gui/501")
    monkeypatch.setattr(main, "_resolve_python_bin", lambda requested=None: "/usr/bin/python3")

    calls: list[list[str]] = []

    def fake_run_launchctl(args, timeout_sec=20.0):  # noqa: ANN001
        calls.append(args)
        return {
            "ok": True,
            "command": "launchctl " + " ".join(args),
            "exit_code": 0,
            "stdout": "",
            "stderr": "",
        }

    monkeypatch.setattr(main, "_run_launchctl", fake_run_launchctl)

    result = main.create_or_update_python_task(
        task_name="demo task",
        python_script="print('hello')",
        start_interval_seconds=30,
        start_calendar={"Minute": 0},
        keep_alive={"SuccessfulExit": False},
        throttle_interval_seconds=5,
        process_type="Background",
        nice=10,
        umask="022",
        hard_resource_limits={"NumberOfFiles": 1024},
    )

    body = json.loads(result)
    assert body["ok"] is True
    assert any(call[0] == "bootstrap" for call in calls)
    assert any(call[0] == "kickstart" for call in calls)

    label = "link.igtm.launchd-mcp.demo-task"
    plist_path = tmp_path / "LaunchAgents" / f"{label}.plist"
    assert plist_path.exists()

    with plist_path.open("rb") as f:
        plist = plistlib.load(f)

    assert plist["Label"] == label
    assert plist["StartInterval"] == 30
    assert plist["StartCalendarInterval"] == {"Minute": 0}
    assert plist["KeepAlive"] == {"SuccessfulExit": False}
    assert plist["ThrottleInterval"] == 5
    assert plist["ProcessType"] == "Background"
    assert plist["Nice"] == 10
    assert plist["Umask"] == 0o22
    assert plist["HardResourceLimits"] == {"NumberOfFiles": 1024}


def test_create_or_update_python_task_rejects_invalid_process_type(monkeypatch) -> None:
    monkeypatch.setattr(main.platform, "system", lambda: "Darwin")
    monkeypatch.setattr(main, "_resolve_python_bin", lambda requested=None: "/usr/bin/python3")

    body = json.loads(
        main.create_or_update_python_task(
            task_name="demo",
            python_script="print(1)",
            process_type="InvalidType",
        )
    )

    assert body["ok"] is False
    assert "process_type must be one of" in body["stderr"]
