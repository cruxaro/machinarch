![Machinarch wordmark](assets/brand/wordmark.svg)

Machinarch is a local-first industrial anomaly detection engine for multivariate telemetry. It combines causal statistical and machine learning detectors, temporal reconstruction, deterministic replay and an authenticated analysis workstation.

![Machinarch Operations showing synthetic compressor replay, synchronized channels, and an anomaly score](docs/images/operations.png)

[Operations, Telemetry, Incidents, Evaluation and Experiments screenshots](docs/screenshots.md)

## Features

- Verify and normalize MetroPT-3 locally, then query selected channels with explicit timestamps, gaps and validity flags.
- Compare saved detectors with frozen thresholds and chronology-aware evaluation.
- Replay recorded telemetry with synchronized charts, deterministic seek, regime and quality lanes, and advisory drift diagnostics.
- Inspect replay incidents, save verified evidence and retain local review notes across sessions.
- Accept bounded local collector batches, finalize by event time and inspect incoming data quality separately from replay scores.

## Quickstart

Use Python 3.12.16, uv 0.13.13, Node.js 24.14.1 and npm 11.11 for the source build. This example prepares a seeded synthetic model explicitly and requires no industrial data.

```sh
git clone --branch v0.1.0 https://github.com/orivstelq/machinarch.git
cd machinarch
uv sync --locked
npm --prefix workstation ci
npm --prefix workstation run build
uv run --no-sync machinarch doctor
uv run --no-sync machinarch train synthetic --detector pca
uv run --no-sync machinarch serve --host 127.0.0.1 --port 8765
```

Open `http://127.0.0.1:8765/operations` and paste the credential from the private file named by the CLI. Select **Synthetic process** and the saved **PCA** detector, then choose **Open replay** and **Start**. [Wheel installation without Node.js and advanced workflows](docs/install.md)

## Try the candidate collector and incident workflow

The 0.2.0 source candidate adds authenticated local intake and restart-safe incident review. Use the [collector guide](docs/intake.md) to send a synthetic trace from a second terminal and inspect finalized observations in Telemetry. In Incidents, export a retained observation interval, then reopen the verified bundle and save a review status or note. The previous public 0.1.0 archive remains the starting release.

## Architecture

Normalized telemetry is stored as Parquet and queried with DuckDB. A shared causal feature engine serves the offline scores and streaming replay. FastAPI serves the versioned API, authenticated SSE and the bundled React workstation from the same loopback origin. [Architecture](docs/architecture.md)

## Supported detectors

| Detector | Score basis |
| --- | --- |
| Robust MAD | Regime-specific deviations from robust location and scale |
| EWMA | Causal innovations and deviations from the training anchor |
| PCA | Reconstruction residuals |
| Isolation Forest | Mean tree path length |
| Temporal convolutional autoencoder | Causal reconstruction error over analog telemetry and valve state |

## Benchmark findings

Average precision and post-onset event matches below are from the recorded CPU synthetic study. Each synthetic case had four labeled events.

| Detector | Original AP | Original matches | Fresh AP | Fresh matches |
| --- | ---: | ---: | ---: | ---: |
| Robust MAD | 0.298 | 0/4 | 0.296 | 0/4 |
| EWMA | 0.338 | 0/4 | 0.337 | 0/4 |
| PCA | 0.747 | 1/4 | 0.739 | 1/4 |
| Isolation Forest | 0.318 | 0/4 | 0.308 | 0/4 |
| TCN, seed 1749 | 0.943 | 2/4 | 0.937 | 2/4 |

The TCN's high synthetic average precision describes ranking on the simulated process. It does not establish detection reliability on industrial equipment. MetroPT-3 covers one train compressor and contains four documented air-leak intervals. Unresolved clock and endpoint alignment makes authoritative event metrics unavailable. Optional source-local matches are conditional. Observed alarms do not establish false alarms. [Evaluation protocol, all seeds and references](docs/evaluation.md)

## Reproducibility

On an Apple M2 MacBook Air, all five CPU detectors reproduced their accepted offline results on **660,116** frozen MetroPT-3 test observations. Each matched **640,028** scores exactly, preserved **20,088** unavailable scores and their reasons, and reproduced finalized incidents. The release verification also checks locked builds, saved artifacts and the exact installed wheel. [Verification](docs/release-verification.md)

## Security and limitations

The workstation binds to literal loopback and requires authentication for API access. Machinarch is experimental analytical software. It provides no equipment control, safety certification, failure probability or remaining useful life prediction. [Security reporting](SECURITY.md) · [Known limitations](docs/limitations.md)

## Documentation

- [Install and run](docs/install.md) and [workstation guide](docs/workstation.md)
- [Telemetry provenance](docs/datasets.md) and [streaming contract](docs/streaming.md)
- [Changelog](CHANGELOG.md) and [roadmap](docs/roadmap.md)

## License

[Apache-2.0](LICENSE) · [Third-party notices](THIRD_PARTY_NOTICES.md)
