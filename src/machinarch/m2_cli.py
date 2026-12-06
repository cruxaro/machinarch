"""Local protocol, experiment, and held-out evaluation commands."""

import json
import re
import subprocess
from enum import StrEnum
from itertools import islice
from pathlib import Path
from typing import Annotated

import typer

from machinarch.config import DEFAULT_CONFIG, load_config
from machinarch.m1_cli import ConfigPath, DataRoot, operation
from machinarch.telemetry.acquire import DatasetError, registry

protocol_app = typer.Typer(help="Validate the frozen evaluation protocol.", rich_markup_mode=None)
runs_app = typer.Typer(help="Inspect the local experiment registry.", rich_markup_mode=None)
DEFAULT_RUNS = Path("runs")
RunRoot = Annotated[Path, typer.Option("--runs-dir", help="Local ignored experiment registry.")]


class DatasetChoice(StrEnum):
    METROPT3 = "metropt3"
    SYNTHETIC = "synthetic"


class DetectorChoice(StrEnum):
    MAD = "mad"
    EWMA = "ewma"
    PCA = "pca"
    FOREST = "isolation-forest"


def _revision(revision: str | None) -> str:
    if revision is None:
        result = subprocess.run(
            ["git", "rev-parse", "HEAD"],
            capture_output=True,
            text=True,
            check=False,
            timeout=5,
        )
        revision = result.stdout.strip()
    if not re.fullmatch(r"[0-9a-f]{40}", revision):
        raise DatasetError("provide a full Git SHA with --revision or run from a Git checkout")
    return revision


@protocol_app.command("validate")
def protocol_validate() -> None:
    """Check the packaged protocol contents and SHA-256."""
    from machinarch.learning.protocol import PROTOCOL_SHA256, frozen_protocol

    with operation():
        protocol = frozen_protocol()
        typer.echo(
            json.dumps(
                {"sha256": PROTOCOL_SHA256, "protocol": protocol.model_dump(mode="json")}, indent=2
            )
        )


def train_model(
    dataset: DatasetChoice,
    detector: Annotated[DetectorChoice, typer.Option(help="Classical detector to fit.")],
    data_dir: DataRoot = Path("data"),
    runs_dir: RunRoot = DEFAULT_RUNS,
    config: ConfigPath = DEFAULT_CONFIG,
    budget: Annotated[
        float,
        typer.Option(min=0.001, max=1000, help="Validation alarm incidents per observed day."),
    ] = 8.0,
    revision: Annotated[str | None, typer.Option(help="Full source Git SHA.")] = None,
    exploratory_source_clock: Annotated[
        bool, typer.Option(help="Record conditional MetroPT-3 interval matching.")
    ] = False,
) -> None:
    """Fit on training and calibrate alarms on validation."""
    from machinarch.learning.detectors import DetectorId
    from machinarch.learning.pipeline import Data
    from machinarch.learning.protocol import AlarmPolicy, frozen_protocol
    from machinarch.learning.runs import train

    with operation():
        protocol = frozen_protocol()
        commit = _revision(revision)
        policy = AlarmPolicy.model_validate(
            {**protocol.alarm.model_dump(), "incidents_per_day": budget}
        )
        data = Data.open(dataset.value, protocol, load_config(config).resources, data_dir)
        run = train(
            runs_dir, data, [DetectorId(detector.value)], policy, commit, exploratory_source_clock
        )
        typer.echo(json.dumps({"run": run}))


def score_model(
    run: Annotated[str, typer.Option(help="Frozen trained run identifier.")],
    data_dir: DataRoot = Path("data"),
    runs_dir: RunRoot = DEFAULT_RUNS,
) -> None:
    """Score the untouched test partition with the frozen run."""
    from machinarch.learning.pipeline import Data
    from machinarch.learning.protocol import frozen_protocol
    from machinarch.learning.runs import read_run, score

    with operation():
        _, record = read_run(runs_dir, run)
        data = Data.open(record.dataset, frozen_protocol(), record.resources, data_dir)
        typer.echo(score(runs_dir, run, data).model_dump_json(indent=2))


def evaluate_run(
    run: Annotated[str, typer.Option(help="Previously scored run identifier.")],
    runs_dir: RunRoot = DEFAULT_RUNS,
) -> None:
    """Publish held-out coverage, alarms, and supported evaluation measures."""
    from machinarch.learning.runs import evaluate

    with operation():
        typer.echo(evaluate(runs_dir, run).model_dump_json(indent=2))


def benchmark_run(
    dataset: DatasetChoice,
    data_dir: DataRoot = Path("data"),
    runs_dir: RunRoot = DEFAULT_RUNS,
    config: ConfigPath = DEFAULT_CONFIG,
    budget: Annotated[
        float,
        typer.Option(min=0.001, max=1000, help="Validation alarm incidents per observed day."),
    ] = 8.0,
    revision: Annotated[str | None, typer.Option(help="Full source Git SHA.")] = None,
    exploratory_source_clock: Annotated[
        bool, typer.Option(help="Record conditional MetroPT-3 interval matching.")
    ] = False,
) -> None:
    """Run all classical detectors and both references under one protocol."""
    from machinarch.learning.pipeline import Data
    from machinarch.learning.protocol import AlarmPolicy, frozen_protocol
    from machinarch.learning.runs import benchmark

    with operation():
        protocol = frozen_protocol()
        commit = _revision(revision)
        policy = AlarmPolicy.model_validate(
            {**protocol.alarm.model_dump(), "incidents_per_day": budget}
        )
        data = Data.open(dataset.value, protocol, load_config(config).resources, data_dir)
        typer.echo(
            benchmark(runs_dir, data, policy, commit, exploratory_source_clock).model_dump_json(
                indent=2
            )
        )


@runs_app.command("list")
def runs_list(
    runs_dir: RunRoot = DEFAULT_RUNS,
    limit: Annotated[int, typer.Option(min=1, max=100)] = 25,
) -> None:
    """List published runs and their current stages."""
    from machinarch.learning.runs import RUN_ID, read_run

    with operation():
        root = registry(runs_dir)
        if not root.exists():
            typer.echo("[]")
            return
        results = []
        for entry in islice(root.iterdir(), 10_000):
            if not RUN_ID.fullmatch(entry.name):
                continue
            folder, record = read_run(root, entry.name)
            stage = (
                "evaluated"
                if (folder / "evaluation" / "integrity.json").is_file()
                else ("scored" if (folder / "scored" / "score.json").is_file() else "calibrated")
            )
            results.append({"run": record.run, "dataset": record.dataset, "stage": stage})
            if len(results) == limit:
                break
        typer.echo(json.dumps(results, indent=2))


@runs_app.command("inspect")
def runs_inspect(run: str, runs_dir: RunRoot = DEFAULT_RUNS) -> None:
    """Print run metadata, calibration and available evaluation reports."""
    from machinarch.learning.runs import read_run, report_bundle

    with operation():
        folder, record = read_run(runs_dir, run)
        typer.echo(json.dumps(report_bundle(folder, record), indent=2))
