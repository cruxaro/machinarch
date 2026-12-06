# Working in Machinarch

- Read [SPEC.md](SPEC.md) and the relevant documents in [docs/](docs/) before changing behavior.
- Use CPython 3.12 and locked uv environments. Keep changes within the current milestone.
- When a change involves a library, framework, SDK, API, CLI, or cloud service, use Context7 MCP to resolve its library ID and query the relevant documentation. Prefer upstream documentation when the MCP service is unavailable.
- Keep inputs and outputs local. Never commit raw datasets, private logs, credentials, or trained model binaries.
- Keep replay deterministic and bounded. Carry explicit validity forward and separate sensor faults from machine anomaly scores.
- Run Ruff lint and formatting checks, strict Mypy, Pytest and the relevant build or packaging checks before committing.
- Use concise language and distinguish implemented behavior from planned work. Report unresolved audit findings.
