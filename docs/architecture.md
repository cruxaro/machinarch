# Architecture

## M0

The Typer CLI reads a bounded local TOML file and validates it with Pydantic. The doctor reads local runtime metadata and checks the same configuration. The typed telemetry record validates channel IDs, UTC-normalized timestamps, finite measurements and explicit validity. A seeded generator produces the checked-in synthetic fixture.

## Planned data path

1. Validate input, retain source identity, units, timestamps and validity, and process bounded batches with Polars. Persist normalized telemetry to local Parquet and query it through DuckDB.
2. Replay in timestamp order using a documented stable tie-break for equal timestamps. Persist the input digest, configuration, clock and timezone policy, model versions, seeds and replay order. Use NumPy and bounded history for causal feature calculation.
3. Train and score classical detectors with NumPy and scikit-learn. Compare them with one compact PyTorch temporal convolutional autoencoder. Store approved model state as validated metadata and numeric arrays or Safetensors.
4. Serve local results through a loopback-only FastAPI API and SSE stream. Use a React and TypeScript interface with Apache ECharts to inspect signals, validity and alarms.

Bound memory, execution time, concurrency, queues and on-disk growth. Enforce backpressure or fail explicitly when a limit is reached. Keep sensor faults and missingness separate from machine anomaly scores. A missing or invalid score carries a reason and an absent value.
