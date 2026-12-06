"""PR VUS from aeon v1.5.0, commit e5c37bb0a54950b552df33546c47510fffa0752b.

BSD-3-Clause. See LICENSE.aeon.txt in this package. The wrapper validates
the input locally. The range construction, sampled thresholds and integral
follow aeon without importing its other modules.
"""

import numpy as np
from numpy.typing import NDArray

Array = NDArray[np.float64]


def _anomaly_bounds(y_true: Array) -> tuple[Array, Array]:
    # convert to boolean/binary
    labels = y_true > 0
    # deal with start and end of time series
    labels = np.diff(np.r_[0, labels, 0])
    # extract begin and end of anomalous regions
    index = np.arange(0, labels.shape[0])
    starts = index[labels == 1]
    ends = index[labels == -1]
    return starts, ends


def _extend_anomaly_labels(y_true: Array, buffer_size: int | None = None) -> tuple[Array, Array]:
    starts, ends = _anomaly_bounds(y_true)

    if buffer_size is None:
        # per default: set buffer size as median anomaly length:
        buffer_size = int(np.median(ends - starts))

    if buffer_size <= 1:
        anomalies = np.array(list(zip(starts, ends - 1, strict=True)))
        return y_true.astype(np.float64), anomalies

    y_true_cont = y_true.astype(np.float64)
    slope_length = buffer_size // 2
    length = y_true_cont.shape[0]
    for s, e in zip(starts, ends, strict=True):
        e -= 1
        x1 = np.arange(e, min(e + slope_length, length))
        y_true_cont[x1] += np.sqrt(1 - (x1 - e) / buffer_size)
        x2 = np.arange(max(s - slope_length, 0), s)
        y_true_cont[x2] += np.sqrt(1 - (s - x2) / buffer_size)
    y_true_cont = np.clip(y_true_cont, 0, 1)
    starts, ends = _anomaly_bounds(y_true_cont)
    anomalies = np.array(list(zip(starts, ends - 1, strict=True)))

    return y_true_cont, anomalies


def _uniform_threshold_sampling(y_score: Array) -> Array:
    # magic number from original implementation
    n_samples = 250
    thresholds = np.sort(y_score)[::-1]
    thresholds = thresholds[np.linspace(0, thresholds.shape[0] - 1, n_samples, dtype=np.int_)]
    return thresholds


def range_pr_roc_auc_support(
    y_true: Array,
    y_score: Array,
    buffer_size: int | None = None,
) -> tuple[float, float]:
    y_true_cont, anomalies = _extend_anomaly_labels(y_true, buffer_size)
    thresholds = _uniform_threshold_sampling(y_score)
    p = np.average([np.sum(y_true), np.sum(y_true_cont)])

    recalls = np.zeros(thresholds.shape[0] + 2)  # tprs
    fprs = np.zeros(thresholds.shape[0] + 2)
    precisions = np.ones(thresholds.shape[0] + 1)

    for i, t in enumerate(thresholds):
        y_pred = y_score >= t
        product = y_true_cont * y_pred
        tp = np.sum(product)
        # fp = np.dot((np.ones_like(y_pred) - y_true_cont).T, y_pred)
        fp = np.sum(y_pred) - tp
        n = len(y_pred) - p

        existence_reward = [np.sum(product[s : e + 1]) > 0 for s, e in anomalies]
        existence_reward = np.sum(existence_reward) / anomalies.shape[0]

        recall = min(tp / p, 1) * existence_reward  # = tpr
        fpr = min(fp / n, 1)
        precision = tp / np.sum(y_pred)

        recalls[i + 1] = recall
        fprs[i + 1] = fpr
        precisions[i + 1] = precision

    recalls[-1] = 1
    fprs[-1] = 1

    range_pr_auc = np.sum((recalls[1:-1] - recalls[:-2]) * (precisions[1:] + precisions[:-1]) / 2)
    range_roc_auc = np.sum((fprs[1:] - fprs[:-1]) * (recalls[1:] + recalls[:-1]) / 2)
    return float(range_pr_auc), float(range_roc_auc)


def range_pr_vus(y_true: Array, y_score: Array, max_buffer_size: int) -> float:
    if (
        y_score.ndim != 1
        or y_true.shape != y_score.shape
        or not 2 <= len(y_score) <= 20_000
        or not 0 <= max_buffer_size <= 500
        or not np.isfinite(y_score).all()
        or set(np.unique(y_true)) != {0.0, 1.0}
    ):
        raise ValueError("VUS requires bounded finite scores and both labels on a regular timeline")
    if np.unique(y_score).shape[0] == 1:
        return 0.0
    prs = np.zeros(max_buffer_size + 1)
    for buffer_size in range(max_buffer_size + 1):
        prs[buffer_size], _ = range_pr_roc_auc_support(y_true, y_score, buffer_size=buffer_size)
    return float(np.sum(prs) / (max_buffer_size + 1))
