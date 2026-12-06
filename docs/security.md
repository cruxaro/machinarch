# Reliability and security requirements

## M0 controls

The CLI has no network listener, data transfer, or artifact loading. Its TOML loader reads at most 65,537 bytes, requires a regular file, and validates types, fields and bounds. Telemetry records reject invalid timestamps, channel IDs, states and non-finite values. The checked-in fixture is small, seeded, and explicitly synthetic.

GitHub Actions uses commit-pinned actions, read-only repository permission and no persisted checkout credentials. The audit step queries advisory metadata from the same PyPI service used for dependency resolution, using exact locked versions and hashes. It fails on advisory or lookup errors. Tests and package smoke checks use local files. No industrial datasets or service credentials are required by the workflow.

## M1 controls

Download uses verified HTTPS, an allowlisted UCI origin, at most two redirects per attempt, a 15-second network timeout, a 120-second streaming deadline per attempt, and at most three attempts. A read already in progress remains subject to the network timeout. A 256 MiB cap applies separately to the downloaded archive and its total expansion. ZIP directory size, member count, path, type, encryption, compression method, expansion ratio, and emitted bytes are checked before publication.

The immutable application registry never replaces a published raw acquisition. Fetch and ingest stage beside their destinations so a completed directory is atomically visible. A process killed before cleanup can leave an ignored temporary directory. The fixed final directory names and committed manifests define completeness. Verify SHA-256 before every raw import and normalized read. The local user controls the directory and its trust anchors.

DuckDB runs in memory against an exact allowlist of local Parquet paths. External access, automatic extension installation and loading, and unsigned extensions are disabled. The configuration is locked before dataset queries. Query values are bound parameters, and column identifiers come from the fixed channel registry. The CLI exposes no SQL entry point or network listener.

Source and normalization staging each have a 512 MiB budget. DuckDB spill has a separate 512 MiB cap. These budgets and row batch sizes are engine limits. Measured peak RSS includes native and host-language allocations outside DuckDB's memory manager.

## M2 controls

Model artifacts use strict JSON metadata and bounded little-endian float64 NPY arrays. The loader verifies array file hashes and byte counts, caps the header and dimensions, checks the exact dtype before reading values, and rejects object arrays and non-finite state. Forest validation rejects cycles, incompatible node counts, invalid feature indices, disconnected or shared children, and excessive depth. PCA validates normalization, dimensions and the projection basis. Model inference loads no executable objects. Scikit-learn's required transitive dependencies include joblib and cloudpickle. Machinarch does not call their serialization or loading interfaces.

Registry paths are local and validated. Protocol, model and calibration hashes bind scoring to a run. Test and evaluation artifacts are published atomically. Hashes provide integrity relative to the trusted run manifest and cannot establish publisher identity. Score-series storage and model arrays have independent byte limits. M2 exposes local CLI commands.

## M3 controls

Neural artifact metadata is strict and bound by its run hash. Safetensors bytes are bounded and hashed before decoding. Validate exact tensor names, shapes, float32 byte counts, offsets, and finiteness before constructing the supported local model. The loader accepts no paths or executable layers from tensor metadata. CPU is the default and MPS requires explicit selection.

The archived dependency lock controls installed wheel hashes. PyPI publishes advisory metadata for the public PyTorch version, so the audit maps the official `+cpu` distribution to that same public release. The CPU index remains explicit in the lock for Linux and Windows. M3 maintains a separate test ledger and publishes only completed scoring and evaluation stages. File hashes establish integrity relative to trusted manifests.

## Requirements for later milestones

- Keep replay deterministic. Record stable ordering and tie-breaks, resolved config, dependency versions, input and artifact digests, and seeds. Specify floating-point comparison tolerances where exact cross-platform replay is unsupported.
- Enforce bounded memory, input size, wall time, concurrency, queue length, and output growth. Exercise rollback or resume behavior for interrupted writes.
- Validate file paths, archive contents, metadata, numeric shape and size, schema versions, and API inputs before allocation or use. Keep invalid telemetry, sensor faults and machine anomaly scores distinct.
- Use Safetensors or explicitly typed numeric state and validated metadata for model artifacts. Model loading may never use pickle or joblib. Reject unknown artifact types and verify expected digests from a trusted manifest before loading. A digest alone does not establish publisher identity.
- Bind any API to loopback by default. Bound request and SSE buffer sizes. Keep processing local and keep credentials, raw industrial data and trained model binaries out of Git.
- Audit locked dependencies on changes. Document known findings and remediation. Missing or invalid scores carry an explicit reason and no numeric value.

Machinarch is experimental and has no certification for industrial safety or control. Keep it outside safety interlocks and equipment control loops.

## M4 local threat model

The service is single-process and restricted to literal loopback. Requests must use the exact configured Host to prevent DNS rebinding. Browser Origins must match the listening HTTP authority. CORS is disabled. The bearer credential is generated using the operating system's cryptographic randomness and written to a new private local file. The CLI reports only its path. Windows inherits the local account's directory permissions. Keep the work directory under that account's control. Credentials travel in Authorization headers. A separate required control header and Origin validation guard state-changing requests. The API serves no interactive documentation or user-supplied file paths.

Input bodies, headers, queries, concurrent requests, replay state, SSE journal, and export size have explicit limits. Bearer tokens and full telemetry payloads are excluded from application logs. Uvicorn ignores proxy headers and its access log is disabled. Local processes with the same user permissions can read that user's files. Orderly shutdown removes the credential file. A forced termination can leave a private file behind. A new process uses a new credential.

Model and dataset registries stay read-only during serving. Separate drift and evidence outputs use staged publication and hashed manifests. Evidence exports omit credentials and model weights. A trusted manifest is required to establish what content was expected. [Local API and resource limits](streaming.md)

## M5 browser surface

Only exact shell paths and content-named build files are publicly readable. The production loader validates the bounded built inventory at startup and caches only listed bytes and media types. It does not resolve user-controlled paths on requests. The API guard still validates literal Host and same-origin Origin on shell and asset requests. API routes keep bearer authentication and the explicit control header. The default production process serves both surfaces.

The shell sends no-store caching, anti-framing, no-referrer and MIME protections. CSP permits local scripts, connections, images, fonts and style sheets. Inline style attributes support the Canvas widget and chart sizing. CSP disables inline scripts, eval, objects, remote origins and forms. Hashed static assets use immutable caching. Fetch sends the credential in the Authorization header from volatile tab memory. The app has no browser persistence, cookies, analytics, or service worker. Lock and refresh clear the credential. [Browser verification and usage](workstation.md)

## Release review

The maintainers reviewed acquisition, local path validation, deserialization, authentication, browser delivery, replay limits and evidence export. Classical model parsing consumes the bounded byte snapshot that was hashed, matching the neural loader integrity boundary. The findings are from a focused maintainership review. [Release verification](release-verification.md)
