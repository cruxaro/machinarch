"""Wire schemas for replay sessions, incidents and asynchronous stream events."""

from typing import Annotated, Literal

from pydantic import Field, JsonValue

from machinarch.learning.protocol import DatasetKind
from machinarch.neural.protocol import Device
from machinarch.streaming.alarms import AlarmState, IncidentPhase
from machinarch.streaming.controller import Status
from machinarch.streaming.engine import GapPolicy, PlaybackSpeed
from machinarch.streaming.registry import PartitionName
from machinarch.telemetry.acquire import Manifest
from machinarch.telemetry.metropt import Regime

Identity = Annotated[str, Field(pattern=r"^[0-9a-f]{32}$")]
Finite = Annotated[float, Field(allow_inf_nan=False)]


class TelemetryFrame(Manifest):
    session_id: Identity
    sequence: int
    position: int
    generation: int
    source_row: int
    source_timestamp: str
    clock_s: int
    clock_basis: Literal["source_local", "synthetic_utc"]
    acquisition_clock_regression: bool
    measurements: dict[str, Finite | None]
    quality_codes: dict[str, int]
    measurement_reason: str | None
    feature_reason: str | None
    regime: Regime
    delta_seconds: int | None
    gap: bool
    flatline_mask: int
    detector: str
    model_run: Identity
    model_artifact_sha256: str
    score: Finite | None
    score_unavailable_reason: str | None
    threshold: Finite | None
    attribution: dict[str, Finite] | None
    incident_state: AlarmState


class IncidentRecord(Manifest):
    id: int
    state: IncidentPhase
    start: int
    end: int
    segment: int
    first_row: int
    last_row: int


class IncidentUpdate(IncidentRecord):
    generation: int


class SessionState(Manifest):
    id: Identity
    dataset: DatasetKind
    run: Identity
    detector: str
    partition: PartitionName
    device: Device
    speed: PlaybackSpeed
    gap_policy: GapPolicy
    status: Status
    position: int
    generation: int
    sequence: int
    clock_s: int | None
    error: str | None
    frame: TelemetryFrame | None
    event_cursor: int
    earliest_event_cursor: int
    scenario: dict[str, JsonValue] | None
    diagnostics: dict[str, JsonValue]


class IncidentPage(Manifest):
    generation: int
    total_retained: int
    items: list[IncidentRecord]


class ExportReceipt(Manifest):
    bundle: Identity
    rows: int
    version: Literal[1]


class EventEnvelope(Manifest):
    version: Literal[1]
    session_id: Identity
    type: Literal[
        "session_status",
        "telemetry",
        "anomaly_score",
        "incident",
        "incident_finalized",
        "data_quality",
        "drift",
        "replay_completion",
        "error",
        "heartbeat",
    ]
    data: dict[str, JsonValue]
