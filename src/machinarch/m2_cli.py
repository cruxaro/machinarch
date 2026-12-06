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
    TCN = "tcn-autoencoder"


class DeviceChoice(StrEnum):
    CPU = "cpu"
    MPS = "mps"


class ExperimentChoice(StrEnum):
    V1 = "machinarch-tcn-v1"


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
def protocol_validate(
    neural: Annotated[bool, typer.Option(help="Validate the M3 experiment.")] = False,
) -> None:
    """Check the packaged protocol contents and SHA-256."""
    from machinarch.learning.protocol import PROTOCOL_SHA256, frozen_protocol

    with operation():
        protocol = frozen_protocol()
        if neural:
            from machinarch.neural.protocol import EXPERIMENT_SHA256, experiment

            typer.echo(
                json.dumps(
                    {
                        "sha256": EXPERIMENT_SHA256,
                        "experiment": experiment(protocol).model_dump(mode="json"),
                    },
                    indent=2,
                )
            )
            return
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
    device: Annotated[
        DeviceChoice, typer.Option(help="Explicit neural execution device.")
    ] = DeviceChoice.CPU,
    seed: Annotated[int, typer.Option(help="Frozen neural seed.")] = 1749,
    experiment_version: Annotated[
        ExperimentChoice, typer.Option("--experiment")
    ] = ExperimentChoice.V1,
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
        if detector is DetectorChoice.TCN:
            from machinarch.neural import runs as neural_runs
            from machinarch.neural.protocol import experiment

            frozen = experiment(protocol)
            if seed not in frozen.training_seeds or policy != protocol.alarm:
                raise DatasetError(
                    "the neural experiment requires an approved seed and default alarm policy"
                )
            run = neural_runs.train(
                runs_dir,
                data,
                frozen,
                seed,
                device.value,
                commit,
                exploratory_source_clock,
            )
        else:
            if device is not DeviceChoice.CPU or seed != 1749:
                raise DatasetError("device and seed options apply to the neural detector")
            run = train(
                runs_dir,
                data,
                [DetectorId(detector.value)],
                policy,
                commit,
                exploratory_source_clock,
            )
        typer.echo(json.dumps({"run": run}))


def score_model(
    run: Annotated[str, typer.Option(help="Frozen trained run identifier.")],
    data_dir: DataRoot = Path("data"),
    runs_dir: RunRoot = DEFAULT_RUNS,
    device: Annotated[
        DeviceChoice, typer.Option(help="Explicit neural execution device.")
    ] = DeviceChoice.CPU,
) -> None:
    """Score the untouched test partition with the frozen run."""
    from machinarch.learning.pipeline import Data
    from machinarch.learning.protocol import frozen_protocol
    from machinarch.learning.runs import read_run, run_dir, score

    with operation():
        if (run_dir(runs_dir, run) / "neural.json").is_file():
            from machinarch.neural import runs as neural_runs
            from machinarch.neural.protocol import experiment

            _, record = neural_runs.read_run(runs_dir, run)
            base = frozen_protocol()
            data = Data.open(record.dataset, base, record.resources, data_dir)
            typer.echo(
                neural_runs.score(
                    runs_dir, run, data, experiment(base), device.value
                ).model_dump_json(indent=2)
            )
            return
        if device is not DeviceChoice.CPU:
            raise DatasetError("device selection only applies to neural runs")
        _, classical_record = read_run(runs_dir, run)
        data = Data.open(
            classical_record.dataset, frozen_protocol(), classical_record.resources, data_dir
        )
        typer.echo(score(runs_dir, run, data).model_dump_json(indent=2))


def evaluate_run(
    run: Annotated[str, typer.Option(help="Previously scored run identifier.")],
    runs_dir: RunRoot = DEFAULT_RUNS,
) -> None:
    """Publish held-out coverage, alarms, and supported evaluation measures."""
    from machinarch.learning.runs import evaluate, run_dir

    with operation():
        if (run_dir(runs_dir, run) / "neural.json").is_file():
            from machinarch.neural.runs import evaluate as evaluate_neural

            typer.echo(evaluate_neural(runs_dir, run).model_dump_json(indent=2))
            return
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
    neural: Annotated[
        bool, typer.Option(help="Run the three frozen neural seeds and compare with M2.")
    ] = False,
    classical_run: Annotated[str | None, typer.Option(help="Completed M2 baseline run ID.")] = None,
    fresh_holdout: Annotated[
        bool, typer.Option(help="Also score synthetic holdout seed 91027.")
    ] = False,
    device: Annotated[
        DeviceChoice, typer.Option(help="Explicit neural execution device.")
    ] = DeviceChoice.CPU,
    experiment_version: Annotated[
        ExperimentChoice, typer.Option("--experiment")
    ] = ExperimentChoice.V1,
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
        if neural:
            from machinarch.neural.comparison import benchmark as compare
            from machinarch.neural.protocol import experiment

            if classical_run is None or policy != protocol.alarm:
                raise DatasetError(
                    "neural comparison requires a completed classical run and default alarm policy"
                )
            result = compare(
                runs_dir,
                data,
                experiment(protocol),
                classical_run,
                commit,
                device.value,
                exploratory_source_clock,
                fresh_holdout,
            )
            typer.echo(result.model_dump_json(indent=2))
            return
        if fresh_holdout or classical_run is not None or device is not DeviceChoice.CPU:
            raise DatasetError("comparison arguments require --neural")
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
            if (entry / "neural.json").is_file():
                from machinarch.neural.runs import read_run as read_neural

                folder, neural_record = read_neural(root, entry.name)
                details = {
                    "run": neural_record.run,
                    "dataset": neural_record.dataset,
                    "detector": "tcn-autoencoder",
                    "seed": neural_record.training_seed,
                }
            else:
                folder, record = read_run(root, entry.name)
                details = {"run": record.run, "dataset": record.dataset}
            stage = (
                "evaluated"
                if (folder / "evaluation" / "integrity.json").is_file()
                else ("scored" if (folder / "scored" / "score.json").is_file() else "calibrated")
            )
            results.append({**details, "stage": stage})
            if len(results) == limit:
                break
        typer.echo(json.dumps(results, indent=2))


@runs_app.command("inspect")
def runs_inspect(run: str, runs_dir: RunRoot = DEFAULT_RUNS) -> None:
    """Print run metadata, calibration and available evaluation reports."""
    from machinarch.learning.runs import read_run, report_bundle, run_dir

    with operation():
        if (run_dir(runs_dir, run) / "neural.json").is_file():
            from machinarch.neural.runs import inspect

            typer.echo(json.dumps(inspect(runs_dir, run), indent=2))
            return
        folder, record = read_run(runs_dir, run)
        typer.echo(json.dumps(report_bundle(folder, record), indent=2))
