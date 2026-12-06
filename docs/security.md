# Reliability and security requirements

## M0 controls

The CLI has no network listener, data transfer, or artifact loading. Its TOML loader reads at most 65,537 bytes, requires a regular file, and validates types, fields and bounds. Telemetry records reject invalid timestamps, channel IDs, states and non-finite values. The checked-in fixture is small, seeded, and explicitly synthetic.

GitHub Actions uses commit-pinned actions, read-only repository permission and no persisted checkout credentials. The audit step queries advisory metadata from the same PyPI service used for dependency resolution, using exact locked versions and hashes. It fails on advisory or lookup errors. Tests and package smoke checks use local files. No industrial datasets or service credentials are required by the workflow.

## Requirements for later milestones

- Keep replay deterministic. Record stable ordering and tie-breaks, resolved config, dependency versions, input and artifact digests, and seeds. Specify floating-point comparison tolerances where exact cross-platform replay is unsupported.
- Enforce bounded memory, input size, wall time, concurrency, queue length, and output growth. Exercise rollback or resume behavior for interrupted writes.
- Validate file paths, archive contents, metadata, numeric shape and size, schema versions, and API inputs before allocation or use. Keep invalid telemetry, sensor faults and machine anomaly scores distinct.
- Use Safetensors or explicitly typed numeric state and validated metadata for model artifacts. Model loading may never use pickle or joblib. Reject unknown artifact types and verify expected digests from a trusted manifest before loading. A digest alone does not establish publisher identity.
- Bind any API to loopback by default. Bound request and SSE buffer sizes. Keep processing local and keep credentials, raw industrial data and trained model binaries out of Git.
- Audit locked dependencies on changes. Document known findings and remediation. Missing or invalid scores carry an explicit reason and no numeric value.

Machinarch is experimental and has no certification for industrial safety or control. Keep it outside safety interlocks and equipment control loops.
