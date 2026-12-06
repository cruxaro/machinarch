"""M3 metrics added alongside the unchanged M2 evaluation definitions."""

import numpy as np
from pydantic import JsonValue
from sklearn.metrics import average_precision_score  # type: ignore[import-untyped]

from machinarch.learning import metrics
from machinarch.learning.metrics import Incident, Timeline
from machinarch.learning.synthetic import Event


def event_timing(
    timeline: Timeline, alarms: list[Incident], events: tuple[Event, ...]
) -> dict[str, JsonValue]:
    scored = np.isfinite(timeline.scores)
    details: list[JsonValue] = []
    counts = {"new_post_onset": 0, "preexisting_only": 0, "missed": 0, "unscorable": 0}
    overlapping = new_confirmations = 0
    for event in events:
        between = (timeline.clocks >= event.start) & (timeline.clocks < event.end)
        observed, eligible = int(between.sum()), int((between & scored).sum())
        pre: list[JsonValue] = [
            alarm.start - event.start for alarm in alarms if alarm.start < event.start <= alarm.end
        ]
        after: list[JsonValue] = [
            alarm.start - event.start for alarm in alarms if event.start <= alarm.start < event.end
        ]
        overlapping += len(pre)
        new_confirmations += len(after)
        if not eligible:
            state = "unscorable"
        elif after:
            state = "new_post_onset"
        elif pre:
            state = "preexisting_only"
        else:
            state = "missed"
        counts[state] += 1
        details.append(
            {
                "event": event.label,
                "start_clock_s": event.start,
                "end_exclusive_clock_s": event.end,
                "observed_rows": observed,
                "scored_rows": eligible,
                "score_coverage": eligible / observed if observed else None,
                "status": state,
                "preexisting_signed_seconds": pre,
                "new_confirmation_signed_seconds": after,
                "first_new_confirmation_seconds": after[0] if after else None,
            }
        )
    scorable = len(events) - counts["unscorable"]
    return {
        "events": details,
        "event_counts": {key: value for key, value in counts.items()},
        "scorable_events": scorable,
        "new_post_onset_confirmations": new_confirmations,
        "preexisting_overlapping_alarms": overlapping,
        "new_confirmation_event_recall": counts["new_post_onset"] / scorable if scorable else None,
        "legacy_overlap": metrics.match_events(alarms, events),
    }


def synthetic_metrics(
    timeline: Timeline,
    alarms: list[Incident],
    events: tuple[Event, ...],
    vus_slice: tuple[int, int],
    vus_buffer: int,
) -> dict[str, JsonValue]:
    report = event_timing(timeline, alarms, events)
    labels = np.zeros(len(timeline.scores), dtype=np.int8)
    for event in events:
        labels[(timeline.clocks >= event.start) & (timeline.clocks < event.end)] = 1
    valid = np.isfinite(timeline.scores)
    target = labels[valid]
    positives = int(target.sum())
    pointwise = metrics.reliable_metrics(timeline, alarms, events, vus_slice, vus_buffer)
    keys = {
        "pointwise_precision",
        "pointwise_recall",
        "pointwise_pr_auc",
        "pointwise_positive_scored_rows",
        "pointwise_positive_unscored_rows",
        "vus_pr",
        "vus_pr_reason",
        "vus_pr_frozen_slice",
        "vus_pr_max_buffer_rows",
        "vus_pr_slice",
        "vus_pr_slice_reason",
    }
    report.update({key: pointwise[key] for key in keys})
    report.update(
        {
            "average_precision": float(average_precision_score(target, timeline.scores[valid]))
            if 0 < positives < len(target)
            else None,
            "positive_prevalence_among_scored_rows": positives / len(target)
            if len(target)
            else None,
            "positive_prevalence_all_observed_rows": float(labels.mean()) if len(labels) else None,
            "trapezoidal_pr_auc": pointwise["pointwise_pr_auc"],
        }
    )
    return report
