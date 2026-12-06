"""Read and validate the versioned local configuration."""

import os
import stat
import tomllib
from pathlib import Path
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, ValidationError

DEFAULT_CONFIG = Path("machinarch.toml")
MAX_CONFIG_BYTES = 65_536


class ConfigError(ValueError):
    """The configuration could not be read or validated."""


class ResourceLimits(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid", frozen=True)

    max_batch_rows: Annotated[int, Field(ge=1, le=1_000_000)]
    max_memory_mib: Annotated[int, Field(ge=16, le=65_536)]
    max_workers: Annotated[int, Field(ge=1, le=64)]


class Config(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid", frozen=True)

    schema_version: Annotated[int, Field(ge=1, le=1)]
    resources: ResourceLimits


def _open_config(path: str, flags: int) -> int:
    # Avoid blocking on a FIFO before inspecting the opened descriptor.
    return os.open(path, flags | getattr(os, "O_NONBLOCK", 0))


def load_config(path: Path) -> Config:
    """Read at most one byte beyond the limit and accept only regular files."""
    try:
        with open(path, "rb", opener=_open_config) as stream:
            if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
                raise ConfigError("expected a regular file")
            contents = stream.read(MAX_CONFIG_BYTES + 1)
    except OSError as exc:
        raise ConfigError(f"cannot read configuration ({exc.strerror})") from exc

    if len(contents) > MAX_CONFIG_BYTES:
        raise ConfigError(f"file exceeds {MAX_CONFIG_BYTES} bytes")

    try:
        document = tomllib.loads(contents.decode("utf-8"))
    except UnicodeDecodeError as exc:
        raise ConfigError("expected UTF-8") from exc
    except tomllib.TOMLDecodeError as exc:
        raise ConfigError(f"invalid TOML ({exc})") from exc
    except (RecursionError, ValueError) as exc:
        raise ConfigError("TOML exceeds parser limits") from exc

    try:
        return Config.model_validate(document)
    except ValidationError as exc:
        issues = exc.errors(include_url=False, include_input=False, include_context=False)
        messages = []
        for issue in issues[:5]:
            location = ".".join(str(part) for part in issue["loc"])
            messages.append(f"{ascii(location[:80])}: {issue['msg']}")
        if len(issues) > 5:
            messages.append(f"{len(issues) - 5} more validation errors")
        raise ConfigError("\n".join(messages)) from exc
