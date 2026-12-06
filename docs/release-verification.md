# v0.1.0 release verification

The release candidate starts from accepted M5 commit `fb327f9c2e9c0d92ce3a4909166cc430faae27e2`. The annotated tag and the verification summary attached to the prerelease identify the exact release commit. The summary records the checks, CI runs, artifact inventory and measured results for that revision.

| Frozen evaluation input | SHA-256 |
| --- | --- |
| M2 evaluation protocol | `af4b8e4c6a47597e1ac6efade9e625292ee0e657c514048539fc542dcd60e5fb` |
| M3 neural and comparison protocol | `ba6ac1895a19a244e184ee2841b341a888092de9f57e3c0cc617b4a7efb81c3d` |

## Saved evidence

Verify MetroPT-3 provenance before running queries. The accepted normalized data has 1,516,948 rows and 15 signals. Its canonical replay digest is `9271c5ea817a23e240a97718ce2ca13f0ee4bfa3249f41fb43407c4c49cb61b9`. The SHA-256 of the acquired CSV is a locally established baseline. Authoritative annotation alignment remains unresolved. [Dataset provenance](datasets.md)

Verify a published comparison by loading its existing model artifacts and frozen thresholds. Use `machinarch stream metropt3 --run RUN_ID --detector pca --verify-offline` with a saved PCA run. Substitute the accepted TCN run and `tcn-autoencoder` to repeat the neural comparison. The accepted Apple M2 MacBook Air CPU comparison covers 660,116 MetroPT-3 test rows, including 640,028 scored and 20,088 unscorable rows for each of the five detectors. On that workload, score digests, decisions, unavailable reasons and finalized incidents agreed. Run `machinarch incident verify BUNDLE` to check the contents of a local evidence export against its manifest. [Evaluation](evaluation.md) · [Streaming verification](streaming.md)

## Source and artifact checks

The release review covered acquisition, registry paths, Parquet queries, model deserialization, loopback authentication, static files, browser credential handling, SSE, resource limits and evidence exports. The classical loader now parses the same bounded bytes that it hashes. This prevents it from accepting different bytes reopened from a mutable local path. Numeric arrays and Safetensors load without executing model-supplied code. A trusted local manifest is still required. [Security](security.md)

Release verification uses Gitleaks with redaction for reachable history, Actions logs, tracked files and the unpacked distributions. It also checks Git blob sizes, distribution inventories, package licenses, exact dependency locks and archived frontend build inputs. Locally generated registries, model weights and raw telemetry are outside the distributions. Dependency audits reflect the advisories available at the time they run.

## Reproduce the release build

Start from the exact annotated tag or the verified source distribution in a clean directory. Use the locked source install in the installation guide, build the workstation, then run `uv build --no-build-isolation`. Inspect the wheel for the staged application, local fonts and frontend license notices. Check the source archive for lockfiles, configuration, frontend sources, brand files and the OpenAPI schema. Build from the extracted archive and compare the generated frontend files. Wheel byte reproducibility requires a separate byte comparison. [Installation and build](install.md) · [Third-party notices](../THIRD_PARTY_NOTICES.md)

The release's CycloneDX SBOM covers the locked Python runtime across platforms, the bundled frontend runtime and the vendored evaluation metric. Compare release downloads with `SHA256SUMS` before unpacking them. These hashes establish integrity relative to the release manifest.
