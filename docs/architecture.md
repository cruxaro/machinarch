# Architecture

## Implemented through M1

Typer supplies the CLI. Pydantic validates configuration, typed samples, and manifests. The UCI acquisition path is explicit and bounded. Ingest and queries work from local files.

Ingest verifies raw provenance, frames bounded CSV records and processes them into typed Polars batches. NumPy computes differences across successive source clock values. DuckDB sorts by interpreted clock and source ordinal within its memory and spill settings. The quality engine keeps state across batches for duplicate groups, gap boundaries, analog flatlines, and valve regimes. It writes compressed wide Parquet parts and verifies their schema, row count and canonical logical digest before atomic publication.

The raw acquisition preserves source order. Offline replay yields chronological batches with source ordinal tie-breaking. The same normalized artifacts support parameterized DuckDB queries with fixed expressions, an allowlist of local Parquet files, and bounded output. Runtime memory consists of the engine buffers, native libraries, Python records, and other allocations. Measure total RSS independently of the DuckDB memory setting.

## Later milestones

M2 fits and evaluates classical detectors over causal replay features. M3 adds the compact temporal convolutional autoencoder. M4 adds a loopback-only FastAPI and SSE stream with bounded queues and recovery semantics. M5 uses React, TypeScript and Apache ECharts to inspect signals, validity and alarms. M6 verifies the complete release.

Keep sensor faults and missingness separate from machine anomaly scores. Missing and invalid scores carry a reason and an absent value.
