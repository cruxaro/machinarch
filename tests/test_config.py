import os
import subprocess
import sys
from pathlib import Path

import pytest

from machinarch.config import MAX_CONFIG_BYTES, ConfigError, load_config


def test_example_config() -> None:
    config = load_config(Path("machinarch.toml"))
    assert config.schema_version == 1
    assert config.resources.max_batch_rows == 4096
    assert config.resources.max_memory_mib == 256
    assert config.resources.max_workers == 1


@pytest.mark.parametrize(
    "body",
    [
        "extra = 7\n",
        "schema_version = 2\n",
        "schema_version = true\n",
        "schema_version = 1.0\n",
        'schema_version = "1"\n',
        "schema_version = 1\n",
        "schema_version = 1\n[resources]\n",
        "schema_version = 1\nresources = 4\n",
        "schema_version = 1\n[resources]\nunknown = 7\n",
        "schema_version = 1\nschema_version = 1\n",
        "[",
    ],
)
def test_invalid_config(tmp_path: Path, body: str) -> None:
    path = tmp_path / "invalid.toml"
    path.write_text(body, encoding="utf-8")
    with pytest.raises(ConfigError):
        load_config(path)


@pytest.mark.parametrize(
    ("key", "value"),
    [
        ("max_workers", "0"),
        ("max_workers", "65"),
        ("max_workers", "true"),
        ("max_workers", '"1"'),
        ("max_memory_mib", "15"),
        ("max_memory_mib", "65537"),
        ("max_batch_rows", "-1"),
        ("max_batch_rows", "1000001"),
        ("max_batch_rows", "inf"),
        ("max_batch_rows", "-inf"),
        ("max_memory_mib", "nan"),
    ],
)
def test_invalid_limits(tmp_path: Path, key: str, value: str) -> None:
    original = Path("machinarch.toml").read_text(encoding="utf-8")
    path = tmp_path / "bad-limits.toml"
    lines = [
        f"{key} = {value}" if line.startswith(f"{key} =") else line
        for line in original.splitlines()
    ]
    path.write_text("\n".join(lines), encoding="utf-8")
    with pytest.raises(ConfigError, match=key):
        load_config(path)


def test_size_limit(tmp_path: Path) -> None:
    path = tmp_path / "large.toml"
    sample = Path("machinarch.toml").read_bytes()
    path.write_bytes(sample.ljust(MAX_CONFIG_BYTES, b" "))
    assert load_config(path).schema_version == 1
    with path.open("ab") as stream:
        stream.write(b" ")
    with pytest.raises(ConfigError, match="exceeds"):
        load_config(path)


def test_invalid_utf8(tmp_path: Path) -> None:
    path = tmp_path / "invalid.toml"
    path.write_bytes(b"\xff")
    with pytest.raises(ConfigError, match="UTF-8"):
        load_config(path)


@pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="FIFOs require POSIX")
def test_fifo_returns_without_waiting(tmp_path: Path) -> None:
    path = tmp_path / "fifo.toml"
    make_fifo = getattr(os, "mkfifo", None)
    assert callable(make_fifo)
    make_fifo(path)
    result = subprocess.run(
        [sys.executable, "-m", "machinarch", "check-config", "--config", str(path)],
        capture_output=True,
        text=True,
        timeout=5,
        check=False,
    )
    assert result.returncode == 1
    assert "regular file" in result.stderr


def test_unknown_field_does_not_echo_value(tmp_path: Path) -> None:
    path = tmp_path / "secret.toml"
    example = Path("machinarch.toml").read_text(encoding="utf-8")
    path.write_text(example + 'unknown = "secret value"\n', encoding="utf-8")
    with pytest.raises(ConfigError, match="resources.unknown") as result:
        load_config(path)
    assert "secret value" not in str(result.value)
