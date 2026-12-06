# Machinarch specification

## M0 contract

The Python distribution and executable are both named `machinarch`. The version comes from installed distribution metadata. The executable and `python -m machinarch` share the CLI. CPython 3.12 is the supported runtime.

The foundation CLI exposes `--help`, `--version`, `check-config`, and `doctor`. Commands use local inputs and make no network requests. The configuration path defaults to `machinarch.toml` in the working directory. Operational failures exit 1 and command-line usage errors exit 2.

### Configuration

The configuration is a regular UTF-8 TOML file of at most 65,536 bytes. Each field is required. Values must have their declared TOML types. Unknown keys, duplicate keys, unsupported schemas, and non-finite numbers are rejected.

| Key | Type | Accepted values |
| --- | --- | --- |
| `schema_version` | Integer | 1 |
| `resources.max_batch_rows` | Integer | 1 to 1,000,000 |
| `resources.max_memory_mib` | Integer | 16 to 65,536 |
| `resources.max_workers` | Integer | 1 to 64 |

M1 applies these settings within the engine boundaries described below.

### Telemetry sample

A sample contains a required timestamp, channel ID, value and explicit validity. A JSON timestamp uses calendar date and time, uppercase `T`, optional fractional seconds of one to six digits, and `Z` or an explicit offset. Naive timestamps, numeric epochs, leap seconds and unknown offsets (`-00:00`) are rejected. Typed Python inputs provide an aware `datetime`. Valid timestamps are normalized to UTC.

Channel IDs use 1 to 64 lowercase ASCII letters and digits, start with a letter, and allow single dots, underscores, or hyphens between groups. A channel registry and unit checks belong to ingestion.

| Validity | Value | Interpretation |
| --- | --- | --- |
| `valid` | Finite number | Usable sensor measurement. Zero is permitted. |
| `missing` | Null | No measurement available. |
| `sensor_fault` | Null | Measurement unavailable because of a sensor fault. |

The synthetic JSON Lines envelope contains a `source` marker, a seed and the sample. A sensor fault is independent of a machine anomaly. Any future score uses its own validity contract. Missing or invalid scores require an absent value.

## M1 telemetry contract

### Registry and queries

The registry uses fixed dataset identifiers. `raw/` contains the archive, extracted CSV, optional source PDF, and a version-1 provenance manifest. The manifest records SHA-256, byte counts, retrieval time and digest authority. The local baseline is anchored to the official HTTPS acquisition. UCI supplies no authoritative digest for this artifact in the checked source.

`normalized/` contains numbered wide Parquet parts, an ingest report, a separate annotation manifest, and a version-1 registry manifest. The registry records the source hash, asset, per-part hash and row count, clock policy, quality settings, and logical replay digest. The report records original and canonical channel names, units and channel types. Publication occurs by renaming a completed staging directory after Parquet schema, row counts, order and logical digest have been checked.

Dataset queries accept only a registered channel list and a half-open source-clock interval, bounded to 31 days and 1,000 returned rows. A query returns values, per-channel quality codes, clock flags and regime metadata. Replay iterates in `(clock_s, source_row)` order. `source_row` is the one-based acquisition ordinal, and `source_index` preserves the CSV index. `source_timestamp` keeps the input clock text. With no timezone assumption, `clock_s` is a civil ordering coordinate measured from 1970-01-01 in the same clock domain. An explicitly assumed timezone changes that coordinate to UTC seconds. The M0 sample adapter requires an explicit timezone to produce an aware timestamp.

The logical digest hashes a UTF-8 JSON array per ordered row, each terminated by LF, using the version-1 column order, finite numeric values and explicit nulls. The digest is independent of read batch sizes. Per-part SHA-256 verifies physical artifact integrity.

### Validity and rules

| Code | Meaning | Stored value |
| --- | --- | --- |
| 0 | Valid finite measurement | Measurement |
| 1 | Empty measurement | Null |
| 2 | Non-numeric measurement | Null |
| 3 | NaN or infinity | Null |
| 4 | Digital value outside 0 or 1 | Null |
| 5 | Outside a configured physical range | Null |

No physical range is assumed by default. `dataset ingest --ranges` accepts a JSON object of canonical analog channels mapped to finite inclusive `minimum` and `maximum` endpoints and a `rationale` that identifies the source and units. Malformed reading tokens remain in the hashed raw CSV and can be located using `source_row`. A malformed header, index, timestamp, or record width aborts publication. The error identifies the offending data record where available. There is no separate growing quarantine.

The clock regression flag compares consecutive source rows. Replayed rows sharing a time with an earlier source row are flagged as duplicates. They are conflicting when their measurements, quality codes, or raw invalid tokens differ from the first tied observation. The cadence is the most frequent positive chronological delta with ties resolved to the smaller delta. A gap is greater than 1.5 times that cadence. Estimated missing observations sum the rounded delta-to-cadence ratio minus one at gap boundaries. The estimate is not a count of verified missing records. Irregular positive deltas differ from the cadence.

An analog flatline bit is set from the configured number of consecutive identical usable readings onward, defaulting to 60. Gaps and conflicting duplicates reset the applicable streaks, and digital channels are excluded. Flatlines are suspected sensor behavior and preserve the underlying value and validity. Bit positions follow the analog channels in CSV order.

### Resource boundaries

Ingest processes at most the smallest of `max_batch_rows`, 16,384, and 32 rows per configured memory MiB in a batch. It uses one Polars worker by default and rejects an already configured pool larger than `max_workers`. DuckDB applies `max_workers`, `max_memory_mib`, and a 512 MiB spill limit. Raw CSV ingestion caps lines at 4 KiB and rows at two million. Each Parquet phase uses at most 2,048 parts and 512 MiB, with a 64 MiB cap per part. Lower batch settings can exhaust the part count before a full import. There is no hard guarantee on total process RSS. The report measures process high-water RSS where the operating system exposes it.

## M2 model and run contract

The packaged protocol JSON is checked against its frozen hash at startup. M2 accepts the verified, source-local MetroPT-3 artifact or the separate seeded process simulation. Each training, validation and test partition receives clean feature state, and validation and test exclude the frozen embargo. The training-only cadence, bounded causal feature schema and assessment rules are specified in [the evaluation protocol](docs/evaluation.md).

The experiment registry records dataset and split digests, feature schema, source commit, runtime versions, resource settings, model state and the validation alarm budget. Held-out scoring may only use that immutable calibration. Published score parts contain nullable scores and explicit unavailability reasons, suspected flatline flags, source ordinals, clock coordinates and regime codes. Logical scoring digests serialize fixed-width little-endian values in source order with normalized null representations and score rounding to 10 decimal places. Artifact digests verify physical bytes.

M2 uses capped per-regime training reservoirs and native numerical threads are limited to one in training and scoring. Score partitions are bounded to two million rows, 2,048 parts and 256 MiB of compressed output. Evaluation reads bounded score columns for one partition. NumPy, BLAS, DuckDB, Polars and Python allocations contribute separately to total RSS, which is measured where supported.

## M3 temporal model and evaluation contract

The M3 JSON experiment is byte-pinned independently of the accepted M2 protocol. A causal 12-row window contains seven ordered analog measurements and the two raw valve bits. The shared feature engine controls eligibility, partition and gap resets, chronology and warm-up. A current unknown or transition regime yields an unavailable score. The temporal window stores no labels or identifying metadata as tensor features.

The neural registry uses strict JSON and bounded Safetensors, loaded only into the supported local architecture. It records trained weights and fit/monitor digests, normalization, device, seed, calibration candidates, and validation and held-out score manifests. Test comparators reuse verified M2 run state and thresholds. The fresh holdout has a separate ledger identity and can only be scored with identified frozen models and thresholds.

Training caps each regime at 4,000 fit and 1,500 monitor windows, uses one numerical thread and at most eight epochs, and checks a 180 s per-model training deadline at batch boundaries. Inference uses batches of at most 256 windows. Weights are capped at 1 MiB. Score partitions retain the M2 256 MiB storage cap, and artifacts are only published on successful completion. Process peak RSS is measured independently of allocator and storage limits.

## M4 streaming contract

A replay session loads one validated run and reuses its causal feature engine, model, training cadence, partition bounds, embargo and validation threshold. CPU is the default. Playback pacing changes delivery timing. All score and incident logic uses the source clock. An unavailable score is null and has an explicit reason.

The loopback API uses a per-process local credential, exact listening authority, same-origin validation and an explicit control header. The versioned SSE protocol uses one bounded recent-event journal. A client outside that history receives a resynchronization requirement. Seek reconstructs the partition prefix before replacing session state. Stop and end of stream finalize provisional incidents at the observed boundary.

Advisory drift profiles are derived from the original training partition and published separately from saved model artifacts. Incident evidence is a bounded, locally published bundle with a strict inventory and SHA-256 manifest. [Full streaming and evidence contract](docs/streaming.md)

## M5 workstation contract

The optional production frontend is served by the existing loopback process. Exact public routes expose the shell and named immutable assets. The API retains its bearer, Host, Origin and mutation controls. The browser holds the credential in memory and uses authenticated fetch for versioned SSE. A cursor resynchronization clears unrecoverable history and restores the current session generation and retained incidents. Charts keep bounded source-clock observations and preserve gaps and nulls.

Verified runs, model identities and frozen benchmark reports are read-only from the workstation. Local evidence export uses the established incident limits and publication format. [Workstation contract](docs/workstation.md)

## v0.1.0 target

The [roadmap](docs/roadmap.md) sequences the remaining work. Evaluation claims require the protocol in [docs/evaluation.md](docs/evaluation.md), documented dataset provenance, and reproducible detector artifacts.
