# Changelog

## 0.2.0 candidate

- Add authenticated, durable event-time intake with idempotent sample IDs, bounded reordering and UTC telemetry inspection.
- Retain verified incident review across sessions and strengthen exported replay evidence.
- Report recent quality and coverage separately from anomaly scores, and label stale drift inputs.


## 0.1.0

Experimental prerelease.

- Verify, normalize and inspect local MetroPT-3 telemetry with bounded queries, explicit quality reasons and deterministic synthetic fault fixtures.
- Run causal MAD, EWMA, PCA, Isolation Forest and temporal convolutional autoencoder detectors. Apply frozen validation thresholds and evaluate against chronological partitions.
- Replay authenticated local streams with bounded SSE history, deterministic seek, retained incidents, advisory drift diagnostics and local evidence export.
- Inspect five workstation views for operations, telemetry, incidents, evaluation and saved experiments.
- Install from a source distribution or a production wheel with bundled workstation assets and third-party notices.

MetroPT-3 event alignment remains unresolved. Real-data event results are conditional source-local comparisons. See the [known limitations](docs/limitations.md).
