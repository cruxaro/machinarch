# Machinarch

Machinarch is a local-first industrial telemetry and anomaly analysis engine. M1 acquires MetroPT-3, verifies its provenance, normalizes the CSV into wide Parquet, and provides bounded DuckDB queries and deterministic offline replay. It flags telemetry quality problems and summarizes compressor valve states. It also generates labeled synthetic sensor and acquisition faults. M2 adds four causal classical detectors and frozen validation calibration. M3 adds a causal temporal autoencoder. M4 replays the five saved detectors through an authenticated local API with SSE, incident tracking and evidence export.

Machinarch is an experimental analytical system. It has no certification for industrial safety or control.

## Install and check the runtime

Use CPython 3.12.16 and uv 0.13.13 or newer in a non-synced checkout.

```sh
uv sync --locked
uv run --no-sync machinarch --help
uv run --no-sync machinarch --version
uv run --no-sync machinarch check-config --config machinarch.toml
uv run --no-sync machinarch doctor
```

The foundation commands use local inputs. Configuration defaults to `machinarch.toml` in the working directory. Exit status 0 indicates success, 1 indicates an operational failure, and 2 indicates CLI usage errors.

## Import and inspect MetroPT-3

```sh
uv run --no-sync machinarch dataset fetch metropt3
uv run --no-sync machinarch dataset verify metropt3
uv run --no-sync machinarch dataset ingest metropt3 --revision "$(git rev-parse HEAD)"
uv run --no-sync machinarch dataset inspect metropt3
uv run --no-sync machinarch dataset list
uv run --no-sync machinarch dataset query metropt3 --start 2020-02-01T00:00:00 --end 2020-02-01T00:05:00 --channel tp2 --channel comp --limit 30
uv run --no-sync machinarch replay metropt3
```

Only explicit acquisition contacts UCI. The dataset commands default to the ignored `data/` directory. Use `--data-dir` to select a registry outside the checkout when importing independently under different quality or clock assumptions. The registry publishes a raw acquisition and a normalized artifact once per dataset. An ingest attempt against an existing artifact fails without replacing it.

Source clocks are unzoned by default. Use `--timezone` only for an explicit assumption. For repeated daylight-saving hours, `--ambiguous reject` is the default. `earlier` and `later` select the corresponding UTC instant. Nonexistent local times are rejected. `UTC` works on all platforms. Other IANA zones require a host timezone database available to Python's `zoneinfo`.

See the [dataset and source notes](docs/datasets.md) and the [M1 contract](SPEC.md) for limits, quality flags, and regime rules. The registry stores the machine-readable ingestion report next to the published Parquet.

## Synthetic fault fixtures

```sh
uv run --no-sync machinarch synthetic generate --fault stuck --channel oil_temperature --start 8 --length 12
uv run --no-sync python examples/generate_synthetic_telemetry.py
```

The scenario stream begins with the seed, affected channels, exact half-open interval, and expected behavior. It supports separate missing, dropout, spike, drift, stuck, duplicate, reorder, and invalid-digital scenarios. The legacy generator reproduces the original [12 synthetic records](examples/synthetic_telemetry.jsonl). Synthetic observations are independent of real benchmark evidence.

## Train, score, and evaluate

```sh
uv run --no-sync machinarch protocol validate
uv run --no-sync machinarch train metropt3 --detector mad
uv run --no-sync machinarch score --run RUN_ID
uv run --no-sync machinarch evaluate --run RUN_ID
uv run --no-sync machinarch benchmark metropt3
uv run --no-sync machinarch benchmark synthetic
uv run --no-sync machinarch runs list
uv run --no-sync machinarch runs inspect RUN_ID
```

The other detector options are `ewma`, `pca`, and `isolation-forest`. A benchmark also scores constant and seeded random references. `--budget` fixes incidents per observed day before training and validation. Use `--exploratory-source-clock` at real run creation to include explicitly conditional interval overlap. Test thresholds come only from the frozen validation result. The local test ledger rejects changes to the model, threshold, or alarm policy after the first held-out score for that detector.

By default, each calibration, held-out score, and evaluation publishes atomically under the ignored `runs/` registry. Use `--runs-dir` for an alternate local registry. Runs contain split hashes, validation calibration, numeric model state, Parquet scores, incident JSON, and integrity information. All M2 commands use local files. See the [frozen evaluation protocol](docs/evaluation.md).

## Train and compare the temporal autoencoder

M3 adds a compact causal TCN with a bounded 12 × 9 input, an explicit latent bottleneck, and only local weights. CPU is the default. MPS requires `--device mps` on both training and held-out scoring.

```sh
uv run --no-sync machinarch protocol validate --neural
uv run --no-sync machinarch train metropt3 --detector tcn-autoencoder --device cpu --seed 1749 --experiment machinarch-tcn-v1
uv run --no-sync machinarch score --run RUN_ID
uv run --no-sync machinarch evaluate --run RUN_ID
uv run --no-sync machinarch runs inspect RUN_ID
```

To compare all three neural seeds, pass the ID of a completed M2 benchmark using the default alarm policy and the same dataset. The synthetic fresh holdout reuses those baseline models and thresholds, along with the calibrated neural models.

```sh
uv run --no-sync machinarch benchmark metropt3 --neural --classical-run METROPT3_M2_RUN --device cpu --exploratory-source-clock
uv run --no-sync machinarch benchmark synthetic --neural --classical-run SYNTHETIC_M2_RUN --device cpu --fresh-holdout
```

The original `benchmark DATASET` command still runs M2. Neural reports are published separately in `runs/`, with cohort comparisons under `runs/.comparisons/`. [M3 experiment](docs/evaluation.md#m3-temporal-experiment)

## Stream saved inference

```sh
uv run --no-sync machinarch serve --host 127.0.0.1 --port 8765
uv run --no-sync machinarch stream synthetic --limit 30
uv run --no-sync machinarch stream metropt3 --detector pca --verify-offline
uv run --no-sync machinarch incident verify BUNDLE_DIRECTORY
```

Replay uses a verified saved run with its original threshold. The synthetic demonstration uses the accepted seed 1749 synthetic TCN and requires no industrial dataset. Use `--run RUN_ID` for another compatible saved run, or `--detector pca` for the accepted comparison. The local service prints the path to its session credential. [API, SSE, replay controls and resource limits](docs/streaming.md)

## Open the workstation

```sh
npm --prefix workstation ci
npm --prefix workstation run build
uv run --no-sync machinarch serve --host 127.0.0.1 --port 8765
```

Open the local workstation URL and paste the credential from the private file printed by the CLI. The browser keeps it in memory. The five pages share one active replay. See the [workstation build, usage and verification guide](docs/workstation.md).

## Development

```sh
uv run --no-sync ruff check .
uv run --no-sync ruff format --check .
uv run --no-sync mypy
uv run --no-sync pytest -q
uv build --no-build-isolation
```

CI uses small local synthetic inputs on Linux, macOS and Windows. The FIFO and subprocess SIGTERM checks require POSIX. The named-timezone DST check requires a host IANA database. The workflow audits locked dependencies through PyPI and smoke-tests the installed wheel. [Quality workflow](.github/workflows/quality.yml)

- [Architecture](docs/architecture.md) and [roadmap](docs/roadmap.md)
- [Dataset governance](docs/datasets.md) and [evaluation](docs/evaluation.md)
- [Security](docs/security.md) and [reporting](SECURITY.md)
- [Brand guidelines](assets/brand/README.md) and [Apache-2.0 license](LICENSE)
