import subprocess
import sys
from importlib.metadata import version

import pytest
from typer.testing import CliRunner

from machinarch.cli import app

runner = CliRunner()


def test_help() -> None:
    result = runner.invoke(app, ["--help"])
    assert result.exit_code == 0, result.output
    for option in ("check-config", "doctor", "--version"):
        assert option in result.output, result.output


def test_version() -> None:
    result = runner.invoke(app, ["--version"])
    assert result.exit_code == 0, result.output
    assert result.stdout.strip() == f"machinarch {version('machinarch')}"


def test_module_entry_point() -> None:
    result = subprocess.run(
        [sys.executable, "-m", "machinarch", "--version"],
        capture_output=True,
        check=True,
        text=True,
        timeout=10,
    )
    assert result.stdout.strip() == f"machinarch {version('machinarch')}"


def test_check_config() -> None:
    result = runner.invoke(app, ["check-config", "--config", "machinarch.toml"])
    assert result.exit_code == 0, result.output
    assert "Configuration valid (schema 1)" in result.stdout


def test_doctor() -> None:
    result = runner.invoke(app, ["doctor"])
    assert result.exit_code == 0, result.output
    for label in ("Python:", "Executable:", "Environment:", "Platform:", "Dependencies:"):
        assert label in result.stdout
    assert "Runtime: compatible" in result.stdout
    assert "Configuration valid" in result.stdout


def test_doctor_wrong_runtime(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("machinarch.cli.platform.python_implementation", lambda: "OtherPython")
    result = runner.invoke(app, ["doctor"])
    assert result.exit_code == 1, result.output
    assert "Runtime: incompatible" in result.stdout


@pytest.mark.parametrize("command", ["check-config", "doctor"])
def test_config_failure_exit_code(command: str) -> None:
    result = runner.invoke(app, [command, "--config", "nonexistent.toml"])
    assert result.exit_code == 1
    assert "Invalid configuration" in result.stderr
    assert "Traceback" not in result.output


def test_usage_error_exit_code() -> None:
    assert runner.invoke(app, ["unknown-command"]).exit_code == 2
