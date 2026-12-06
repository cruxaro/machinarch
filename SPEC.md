# Machinarch specification

## M0 contract

The Python distribution and executable are both named `machinarch`. The version comes from installed distribution metadata. The executable and `python -m machinarch` share the CLI. CPython 3.12 is the supported runtime.

The CLI exposes `--help`, `--version`, `check-config`, and `doctor`. Commands use local inputs and make no network requests. The configuration path defaults to `machinarch.toml` in the working directory. Operational failures exit 1 and command-line usage errors exit 2.

### Configuration

The configuration is a regular UTF-8 TOML file of at most 65,536 bytes. Each field is required. Values must have their declared TOML types. Unknown keys, duplicate keys, unsupported schemas, and non-finite numbers are rejected.

| Key | Type | Accepted values |
| --- | --- | --- |
| `schema_version` | Integer | 1 |
| `resources.max_batch_rows` | Integer | 1 to 1,000,000 |
| `resources.max_memory_mib` | Integer | 16 to 65,536 |
| `resources.max_workers` | Integer | 1 to 64 |

M0 validates resource settings. Later milestones will enforce these limits in their processing loops and storage engines.

### Telemetry sample

A sample contains a required timestamp, channel ID, value and explicit validity. A JSON timestamp uses calendar date and time, uppercase `T`, optional fractional seconds of one to six digits, and `Z` or an explicit offset. Naive timestamps, numeric epochs, leap seconds and unknown offsets (`-00:00`) are rejected. Typed Python inputs provide an aware `datetime`. Valid timestamps are normalized to UTC.

Channel IDs use 1 to 64 lowercase ASCII letters and digits, start with a letter, and allow single dots, underscores, or hyphens between groups. A channel registry and unit checks belong to ingestion.

| Validity | Value | Interpretation |
| --- | --- | --- |
| `valid` | Finite number | Usable sensor measurement. Zero is permitted. |
| `missing` | Null | No measurement available. |
| `sensor_fault` | Null | Measurement unavailable because of a sensor fault. |

The synthetic JSON Lines envelope contains a `source` marker, a seed and the sample. A sensor fault is independent of a machine anomaly. Any future score uses its own validity contract. Missing or invalid scores require an absent value.

## v0.1.0 target

The [roadmap](docs/roadmap.md) sequences the remaining work. Evaluation claims require the protocol in [docs/evaluation.md](docs/evaluation.md), documented dataset provenance, and reproducible detector artifacts.
