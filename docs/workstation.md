# Workstation

## Build and open

Use Node.js 24.14.1, npm 11.11 and the existing Python 3.12.16 environment.

```sh
uv sync --locked
npm --prefix workstation ci
npm --prefix workstation run build
uv run --no-sync machinarch serve --host 127.0.0.1 --port 8765
```

Open `http://127.0.0.1:8765/operations`. Read the bearer credential from the private file named by the CLI and paste it into the browser prompt. Neither the server nor the workstation includes the token in the URL. The workstation keeps it in tab memory. Lock or refresh clears it. After reconnecting, the workstation attaches to the current backend session and marks earlier browser history unavailable. A server restart creates a fresh credential and an empty session registry.

With assets available, `machinarch serve` serves both the static workstation and the protected API. The service stays API-only when no workstation build is present or when you pass `--api-only`. Vite is a build tool in this workflow. There is no production Node listener or dev proxy.

| Route | Work |
| --- | --- |
| `/operations` | Select a saved detector, reconstruct and control replay, inspect synchronized source signals, quality, score, attribution and advisory PSI |
| `/telemetry` | Query a bounded MetroPT-3 source-time interval and inspect registered channels, raw identities and validity |
| `/incidents` | Inspect retained incidents, export evidence and reopen verified reviews |
| `/evaluation` | Inspect accepted MetroPT-3, original synthetic and fresh synthetic reports |
| `/experiments` | Inspect verified saved runs, model identities, thresholds, split bounds and provenance |

A model, dataset, partition, device or gap-policy change takes effect when you switch replay. Switching closes the single active backend session first. Start and resume use the configured delivery speed. Seek reconstructs the prefix and updates the generation only after the engine commits it. A long seek can take more than 15 seconds. Keep the page open until confirmation. The backend rate-limits seek and restart attempts. A failed reconstruction leaves the previous position available.

## Data and demonstration

On the accepted checkout, Operations can open either verified MetroPT-3 or the synthetic process replay. The accepted seed 1749 TCN is selected when present, and PCA appears alongside it. To prepare a clean checkout for synthetic replay, run an explicit small synthetic training command from the repository root. It writes a new saved run under `runs/` and needs no industrial dataset.

```sh
uv run machinarch train synthetic --detector pca
uv run machinarch runs list
```

The original and fresh benchmark views require the corresponding completed comparison records under the configured run registry. Opening the workstation does not acquire data, train models, or rerun evaluation. Historical telemetry requires the verified normalized MetroPT-3 registry. To prepare it, use the existing explicit dataset acquisition, verification and import commands. [Dataset provenance and commands](datasets.md)

## Comparison and incident interpretation

MetroPT-3 timestamps remain in the dataset's civil clock coordinates. MetroPT-3 authoritative event accuracy is unavailable. Exploratory event results identify the frozen source-local matching assumption. Synthetic comparisons use their saved generator labels. The table preserves unavailable average precision, PR-AUC and frozen-slice VUS-PR values. Observed incident counts and ranking scores answer different questions. [Evaluation protocol](evaluation.md)

The browser retains up to 2,048 recent replay observations and the engine's retained incident page. Canvas strips share a cursor and zoom over ordered samples, with original source clock labels and separate gap markers. Downsampling preserves local extrema and boundaries for gaps, missingness, regime changes and threshold crossings. The display shows retained and plotted counts when they differ. A broken stream draws no new line through lost history. Historical queries use keyset pagination on clock and source row, one page of at most 256 rows at a time, up to 32 pages for one view. Narrow the interval to continue beyond that client limit. No route loads the full normalized dataset.

Incident context comes from the retained browser observations. Earlier context can be reconstructed by the engine's local evidence export, where the export budgets permit. The page reports the actual bundle ID. Verify the bundle under the configured work directory using `machinarch incident verify`. Model contributions explain score terms and do not establish causality.

## Review a saved incident

On Incidents, select a retained incident and choose **Export evidence**. **Open saved review** opens the exact exported bundle. Its confirmation clock and source rows identify the recorded incident. During replay, a browser can show confirmation-time signal or threshold detail only when it retained that exact observation. An export can reconstruct context after the browser drops earlier frames.

Choose **Investigating** or **Reviewed**, add a handoff note of up to 500 characters and save. The workstation displays the saved revision. After a seek or server restart, reconnect and select the bundle under **Saved incident reviews**. Expand **Evidence identity** to compare its manifest SHA-256, session, generation and format. The server verifies each selected bundle, including supported older exports, before displaying or updating its review.

The local review store keeps the latest disposition and note for up to 32 distinct bundles under the configured work directory. Copy both the exports and the review store when preserving this workspace with the service stopped. If another operator saves first, read your draft and choose **Discard draft and load latest review** before editing again. A changed manifest prevents a note from being attached to different evidence. A review describes operator handling. Detector scores and contributions retain their original interpretation.

## Build the wheel

After `npm --prefix workstation run build`, Vite output is staged into the ignored `src/machinarch/workstation_dist/` package directory. The build inventory covers only content-named JavaScript, CSS, original brand SVGs and local WOFF2 fonts. Build the distribution after generating assets.

```sh
uv build --no-build-isolation
UV_PROJECT_ENVIRONMENT=.package-env uv sync --locked --no-dev --no-install-project
uv pip install --python .package-env --no-deps dist/*.whl
```

The isolated wheel can serve the built application without Node or a source checkout. Give the CLI a local `machinarch.toml` and the desired input and run directories. The wheel built without Node assets retains the M4 API. Source-only Python checks continue on Linux, macOS and Windows.

Barlow Condensed, IBM Plex Sans and IBM Plex Mono are Latin WOFF2 builds from the exact locked Fontsource packages, sourced from the official font families. Their SIL Open Font License 1.1 files are included in the wheel. The original project SVGs remain the brand authority. [Brand assets and upstream licenses](../assets/brand/README.md)

## Troubleshooting and verification

- A rejected credential means the entered value may belong to a prior server. Read the current private file printed by the active process.
- An unavailable engine means the loopback process may have stopped or the browser is using the wrong authority. Use exactly the literal loopback host and port printed by the CLI.
- If the engine expires an SSE cursor, the client retrieves the snapshot and retained incidents, clears unrecoverable history, and resumes at the snapshot cursor. Unpaced delivery can exceed browser capacity. Use a paced speed when continuous visual inspection is required.
- Chromium is the tested browser. The frontend Playwright job runs on Linux against the installed production wheel and isolated synthetic fixtures. The Python matrix remains cross-platform. Browser verification does not download MetroPT-3 or create production models in CI.

Developers can run `npm --prefix workstation run types:generate` after changing the committed OpenAPI contract. The focused verification workflow runs type checking, lint, Vitest, production build, npm audit, and real loopback Playwright tests. Run the separate accepted-artifact browser screenshots using `M5_ACCEPTED_CHECKOUT`, `M5_VISUAL_DIR`, and `M5_TEST_PYTHON` with the Playwright configuration. These measurements and screenshots stay local.

The release includes a tested wheel workflow with no Node runtime requirement. [Release installation](install.md)
