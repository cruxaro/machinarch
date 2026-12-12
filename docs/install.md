# Installation and quickstart

## Prerequisites

The release supports CPython 3.12 and pins 3.12.16 for the verified setup. Use uv 0.13.13 or a compatible newer version. A source workstation build also uses Node.js 24.14.1 and npm 11.11. Tested Python platforms are Linux, Apple Silicon macOS, and Windows. The browser verification uses Chromium. The lock selects the official PyTorch CPU index on Linux and Windows and the native PyPI wheel on macOS. CPU is the default.

On macOS, use a native ARM64 terminal and Python when running on Apple Silicon. Optional MPS requires a supported Mac and can produce small numerical differences. For Windows, the source commands below also work from PowerShell with Git, uv, npm and Node in PATH. An isolated environment's executable is `Scripts\machinarch.exe` on Windows and `bin/machinarch` on macOS and Linux.

## Source install

```sh
git clone --branch v0.1.0 https://github.com/orivstelq/machinarch.git
cd machinarch
uv sync --locked
npm --prefix workstation ci
npm --prefix workstation run build
uv run --no-sync machinarch check-config --config machinarch.toml
uv run --no-sync machinarch doctor
uv run --no-sync machinarch train synthetic --detector pca
uv run --no-sync machinarch serve --host 127.0.0.1 --port 8765
```

Open `http://127.0.0.1:8765/operations`. Read the credential from the private CLI-generated file and paste it into the local prompt. Select **Synthetic process**, **PCA**, **Test**, and **CPU**. Choose **Open replay**, then **Start** or **Step**. Select a faster speed for inspection if desired. Refresh clears the browser's in-memory credential. A fresh authenticated browser can reconnect to the current session.

## Wheel install

Download the wheel, source distribution and `SHA256SUMS` from the same GitHub prerelease. Verify both archives before installing by comparing the output of `shasum -a 256 machinarch-0.1.0-py3-none-any.whl machinarch-0.1.0.tar.gz` with the two entries in `SHA256SUMS`. On Linux, `sha256sum` produces the same hashes. On PowerShell, use `Get-FileHash -Algorithm SHA256` for each archive.

The source distribution supplies the configuration and locked runtime dependency set. The wheel supplies the application and workstation assets. The wheel workflow uses neither Node nor the original Git checkout.

```sh
tar -xzf machinarch-0.1.0.tar.gz
uv sync --project machinarch-0.1.0 --locked --no-dev --no-install-project
uv pip install --python machinarch-0.1.0/.venv --no-deps machinarch-0.1.0-py3-none-any.whl
cd machinarch-0.1.0
release_commit=$(git ls-remote https://github.com/orivstelq/machinarch.git 'refs/tags/v0.1.0^{}' | cut -f1)
.venv/bin/machinarch check-config --config machinarch.toml
.venv/bin/machinarch doctor
.venv/bin/machinarch train synthetic --detector pca --revision "$release_commit"
.venv/bin/machinarch serve --host 127.0.0.1 --port 8765
```

The Git lookup is only for recording commit provenance on the synthetic run. Offline, use the full annotated tag target recorded in the release verification summary as `--revision`. In PowerShell, obtain that target with `$releaseCommit = (git ls-remote https://github.com/orivstelq/machinarch.git 'refs/tags/v0.1.0^{}').Split()[0]`. Invoke `.\.venv\Scripts\machinarch.exe` and pass `--revision $releaseCommit`.

Open and authenticate to the same loopback URL as for the source workflow. Ctrl+C requests orderly shutdown and removes the active credential file. The wheel archive is substantially smaller than the installed environment, which includes PyTorch and the other runtime dependencies.

## Advanced MetroPT-3 workflow

Run these from a Git checkout with the locked source environment. Dataset acquisition contacts UCI explicitly. Ingest and verify use the local registry.

```sh
uv run --no-sync machinarch dataset fetch metropt3
uv run --no-sync machinarch dataset verify metropt3
uv run --no-sync machinarch dataset ingest metropt3 --revision "$(git rev-parse HEAD)"
uv run --no-sync machinarch dataset inspect metropt3
uv run --no-sync machinarch benchmark metropt3 --exploratory-source-clock
uv run --no-sync machinarch runs list
```

The classical benchmark fits all four classical models and the references. To fit the primary TCN separately, use the following commands and replace `NEURAL_RUN_ID` with the printed ID.

```sh
uv run --no-sync machinarch train metropt3 --detector tcn-autoencoder --device cpu --seed 1749 --exploratory-source-clock
uv run --no-sync machinarch score --run NEURAL_RUN_ID
uv run --no-sync machinarch evaluate --run NEURAL_RUN_ID
```

For a three-seed comparison, use the completed classical benchmark ID in `uv run --no-sync machinarch benchmark metropt3 --neural --classical-run CLASSICAL_RUN_ID --exploratory-source-clock`. Run this in a fresh local run registry when reproducing the study. Existing ledgers enforce frozen test identity, weights and thresholds. Inspect finished runs with `machinarch runs inspect RUN_ID` and compare replay with `machinarch stream metropt3 --run RUN_ID --detector pca --verify-offline`. Use a detector present in the selected run.

The optional source-local matching flag preserves the unresolved annotation assumption. [Dataset provenance](datasets.md) · [Evaluation](evaluation.md)

## Build from the source archive

Extract the published source distribution in a separate directory. It contains the lockfiles, configuration, frontend sources, brand assets and OpenAPI schema. Run `uv sync --locked`, `npm --prefix workstation ci`, `npm --prefix workstation run build`, then `uv build --no-build-isolation`. The rebuilt production assets can be compared with the release wheel. Wheel-byte reproducibility is not assumed.


## Opening 0.1.0 model artifacts

The 0.2.0 loader accepts the 0.1.0 classical and neural artifact formats for the existing frozen protocols. It checks every recorded numerical dependency version, tensor or array layout, model metadata digest, training identity and protocol identity. The compatibility exception runs in one direction and applies only to these two Machinarch releases. Keep the original run directory and its manifests intact. An incompatible numerical dependency set requires the original locked environment for reproduction.
