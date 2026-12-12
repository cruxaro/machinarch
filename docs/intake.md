# Collect and inspect local telemetry

Use the loopback service to accept observations from a local collector. Each registered device has a fixed channel and unit contract, an expected cadence, an allowed lateness window and optional analog limits. A sample carries an event ID and UTC epoch milliseconds. Attach dashboard access and any machine network to separate systems. This API accepts signed-in local collectors through the same bearer boundary as replay.

Start with new, private data, model and work directories. The sample sends only synthetic readings and does not need a model.

```sh
work=$(mktemp -d)
machinarch serve --port 18765 --data-dir "$work/data" --runs-dir "$work/runs" --work-dir "$work/streaming"
```

From a second terminal, provide the credential file path printed by the first command.

```sh
python examples/intake_collector.py --api http://127.0.0.1:18765 \
  --credential-file /absolute/path/to/credential
```

Open the Telemetry view in the authenticated workstation. Choose the synthetic device, inspect a signal and use **Follow samples** for a two-second refresh. The fixture includes reordered batches, missing current, an operator-configured pressure range, a cadence gap and suspected pressure flatlines. Live intake shows reported and invalid readings only after their event time is finalized. Historical queries and scoring replay remain available in their existing views.

## Collector integration

Send `Content-Type: application/json`, the current local bearer credential and `X-Machinarch-Intent: control` for writes. The [OpenAPI contract](openapi.json) and [synthetic collector](../examples/intake_collector.py) include the payload shapes.

| Method and endpoint | Behavior |
| --- | --- |
| POST /api/v1/intake/devices | Register a fixed device profile. An identical re-registration is safe. Changing units or interpretation requires a new device ID. |
| GET /api/v1/intake/devices | Inspect registered source labels, revision, high-water time, finalized and pending row counts. An empty registry does not create files. |
| POST /api/v1/intake/devices/{id}/samples | Commit an atomic batch of up to 16 observations. Each accepted event ID can be retried with the same timestamp and values. |
| GET /api/v1/intake/devices/{id}/samples | Read up to 128 finalized observations. Without a cursor returns the latest page. With an exclusive `after_ms` cursor returns ascending event time. |
| POST /api/v1/intake/devices/{id}/flush | Seal the final buffered tail through the highest observed event time, using the current `expected_revision`. |

At each accepted batch the service advances the watermark to highest observed event time minus allowed lateness, bounded by the previous sealed time. Timestamps at or below that watermark are final. A new late observation, conflicting event ID, different event ID for the same device clock or unknown channel rejects the whole batch. The device watermark does not advance on rejection. Exact retries remain recognized across restarts even when their events have already finalized. A conflict or stale flush returns 409, invalid schema or an event more than five minutes ahead of the server returns 422, a temporarily busy database returns 503 and capacity returns 507. Store event IDs and payloads in the collector until receipt confirms delivery. Preserve each rejected sample for operator investigation in the collector's own storage.

The SQLite rollback-journal transaction records acceptance and finalization together with the next quality state. The work directory is private and the database lives below `intake/`. Keep it on a trusted, local filesystem. To transfer or back up it, stop the service first and retain the complete directory. Process termination tests exercise an interrupted transaction and retry. Machine power-loss behavior depends on the host and storage. The application does not automatically delete or evict samples. Limits are 32 devices, 100,000 retained samples total, 512 pending observations per device and the existing 8 KiB body limit. When a capacity fails, use a new explicitly selected workspace after preserving the old one.

Missing values become null, and an actual zero remains valid. Digital observations outside 0 and 1 and analog values outside a registered range have a null quality projection. A gap is an observed interval longer than 1.5 times the declared cadence. This duration cannot establish exactly how many samples were lost. A flatline retains its numeric reading, resets at a gap or invalid observation, and suggests inspection. A declared limit is an operator's rule, not a vendor's safety threshold. Incoming telemetry carries no model score and causes no automatic equipment action. Detector thresholds continue to apply to compatible, frozen replay inputs.

The revision and clock record observed ordering. They establish no authenticity beyond the trusted local collector credential. Keep raw sample databases and exported evidence out of source control.
