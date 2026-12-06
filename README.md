# Machinarch

Machinarch is a local-first foundation for industrial telemetry and anomaly analysis. **M0** provides offline configuration validation, runtime diagnostics, a typed telemetry record, and a reproducible synthetic fixture.

Machinarch is an experimental analytical system. It has no certification for industrial safety or control.

## Run locally

Use CPython 3.12, uv 0.13.13 or newer, and a checkout on non-synced local storage. From the repository root, run the following commands. The first command installs the locked dependencies.

```sh
uv sync --locked
uv run --no-sync machinarch --help
uv run --no-sync machinarch --version
uv run --no-sync machinarch check-config --config machinarch.toml
uv run --no-sync machinarch doctor
```

Both subcommands default to `machinarch.toml` in the working directory and accept `--config PATH`. Exit status 0 indicates success, 1 indicates a configuration or runtime failure, and 2 indicates invalid CLI usage. The CLI runs offline. The doctor prints local environment and configuration diagnostics without transmitting them.

The [configuration schema](SPEC.md) and [example TOML](machinarch.toml) define the accepted fields. Resource limits are validated settings for future processing stages. M0 runs no telemetry processing jobs and does not train models, serve an API, or expose a frontend.

## Synthetic example

```sh
uv run --no-sync python examples/generate_synthetic_telemetry.py
```

The fixed seed reproduces [12 synthetic records](examples/synthetic_telemetry.jsonl), including a missing reading and a sensor fault. These records exercise the schema and have no benchmark interpretation.

## Development

```sh
uv run --no-sync ruff check .
uv run --no-sync ruff format --check .
uv run --no-sync mypy
uv run --no-sync pytest -q
uv build --no-build-isolation
```

CI runs these checks, audits locked versions through PyPI, and smoke-tests the installed wheel on Linux, macOS, and Windows. [Quality workflow](.github/workflows/quality.yml)

## Project references

- [Architecture](docs/architecture.md) and [roadmap](docs/roadmap.md)
- [Evaluation protocol](docs/evaluation.md) and [dataset governance](docs/datasets.md)
- [Security requirements](docs/security.md) and [reporting process](SECURITY.md)
- [Brand guidelines and SVG assets](assets/brand/README.md)

The project is licensed under [Apache-2.0](LICENSE).
