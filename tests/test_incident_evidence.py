"""Offline controls for replay interval evidence using seeded, model-local telemetry."""

import hashlib
import json
import shutil
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path
from threading import Event
from typing import Any

import pytest
from test_streaming import loaded as loaded
from test_streaming import model_states as model_states

from machinarch.learning.features import Observation
from machinarch.learning.pipeline import Data
from machinarch.learning.protocol import Partition
from machinarch.streaming.controller import OpenSession, Session
from machinarch.streaming.evidence import ReplayMetadata, export, verify, verify_with_digest
from machinarch.streaming.registry import Loaded
from machinarch.telemetry.acquire import DatasetError


def run_export(root: Path, sample: Loaded) -> tuple[ReplayMetadata, Path]:
    with ThreadPoolExecutor(max_workers=1) as worker:
        session = Session(sample, OpenSession("synthetic"), None, worker, Event())
        try:
            for _ in range(181):
                assert session.playback.advance() is not None
            alarm = next(iter(session.playback.incidents.values()))
            item = export(root, session, alarm, session.generation, 181)
        finally:
            session.playback.cursor.close()
    assert item.rows > 2
    bundle = root / "exports" / item.id
    assert verify(bundle) == item
    return item, bundle


def test_export_keeps_acquisition_ordinals_in_replay_order(
    tmp_path: Path, loaded: Loaded, monkeypatch: pytest.MonkeyPatch
) -> None:
    original = Data.partition

    def spaced(self: Data, phase: Partition) -> Iterator[Observation]:
        for observation in original(self, phase):
            yield replace(observation, source_row=2 * observation.source_row)

    monkeypatch.setattr(Data, "partition", spaced)
    item, bundle = run_export(tmp_path, loaded)
    assert item.incident.last_row - item.incident.first_row > item.rows - 1
    rows = [json.loads(line) for line in (bundle / "telemetry.jsonl").read_bytes().splitlines()]
    assert [row["position"] for row in rows] == list(
        range(item.first_position, item.last_position + 1)
    )
    assert rows[0]["source_row"] == item.incident.first_row
    assert rows[-1]["source_row"] == item.incident.last_row
    assert verify_with_digest(bundle) == (
        item,
        hashlib.sha256((bundle / "manifest.json").read_bytes()).hexdigest(),
    )


def refresh(bundle: Path, legacy: bool = False) -> None:
    path = bundle / "manifest.json"
    inventory = json.loads(path.read_text())
    if legacy:
        inventory["version"] = 1
    for name in inventory["files"]:
        raw = (bundle / name).read_bytes()
        inventory["files"][name] = {"bytes": len(raw), "sha256": hashlib.sha256(raw).hexdigest()}
    path.write_text(json.dumps(inventory))


def test_rehashed_incomplete_or_inconsistent_evidence(tmp_path: Path, loaded: Loaded) -> None:
    _, original = run_export(tmp_path, loaded)
    for kind in (
        "missing-first",
        "missing-middle",
        "model",
        "detector",
        "clock",
        "quality",
        "duplicate",
        "legacy",
    ):
        bundle = tmp_path / kind / original.name
        shutil.copytree(original, bundle)
        path, metadata = bundle / "telemetry.jsonl", bundle / "incident.json"
        rows: list[dict[str, Any]] = [json.loads(line) for line in path.read_bytes().splitlines()]
        details = json.loads(metadata.read_bytes())
        if kind in ("missing-first", "missing-middle"):
            del rows[0 if kind == "missing-first" else 1]
            details["rows"] -= 1
        elif kind == "model":
            rows[0]["model_artifact_sha256"] = "f" * 64
        elif kind == "detector":
            rows[0]["detector"] = "another"
        elif kind == "clock":
            rows[0]["source_timestamp"] = "2000-01-01T00:00:00+00:00"
        elif kind == "quality":
            rows[0]["quality_codes"]["tp2"] = 1
        elif kind == "legacy":
            details["version"] = 1
            del details["first_position"], details["last_position"]
        raw = "".join(json.dumps(row) + "\n" for row in rows)
        if kind == "duplicate":
            raw = '{"position":0,' + raw[1:]
        path.write_text(raw)
        metadata.write_text(json.dumps(details))
        refresh(bundle, legacy=kind == "legacy")
        if kind == "legacy":
            assert verify(bundle).version == 1
        else:
            with pytest.raises(DatasetError):
                verify(bundle)
