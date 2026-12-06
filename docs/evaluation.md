# Classical detector evaluation

## Frozen protocol

[Protocol v1](../src/machinarch/learning/protocol-v1.json) was committed before detector scoring. MetroPT-3 uses half-open source-clock partitions. The first calendar month follows the provider's training guidance. The next three months give a separate validation partition containing the first two documented intervals. The remaining rows contain the later two intervals and form the held-out test partition. Those facts set the boundaries without inspecting detector performance. [UCI dataset and guidance](https://archive.ics.uci.edu/dataset/791/metropt+3+dataset)

| Partition | Inclusive boundary | Exclusive boundary | State begins |
| --- | --- | --- | --- |
| Train | 2020-02-01 00:00:00 | 2020-03-01 00:00:00 | At the first observation |
| Validation | 2020-03-01 00:00:00 | 2020-06-01 00:00:00 | 2020-03-01 00:04:00 |
| Test | 2020-06-01 00:00:00 | 2020-09-02 00:00:00 | 2020-06-01 00:04:00 |

A partition resets clock, buffer, valve, and alarm state. The 240 s embargo exceeds the longest scoring dependency of 12 prior samples at the maximum tolerated training-calibrated delta of 15 s for the measured 10 s cadence. A cadence requiring a longer dependency is rejected. The diagnostic flatline streak resets at every boundary and is excluded from scoring. The report records source ordinals, clock boundaries, logical input hashes, coverage, and per-reason exclusions.

The positive-delta mode is fitted exclusively from training clocks, with ties choosing the shorter interval. A feature gap is a positive delta greater than 1.5 times that cadence. M2 recomputes those boundaries, flatlines, duplicate and ordering checks, and valve regimes from its own chronological stream. The M1 whole-file gap, flatline, duplicate, regression and regime columns remain ingestion evidence. Only current measurements, their quality codes, timestamp and acquisition identity feed the model path. Validation and test observations cannot enter training reservoirs. Tests change the two future partitions and compare causal features, preprocessing samples, and the fitted numeric state of all four detectors.

Training uses eligible early data without assuming every unlabeled observation is healthy. Undocumented machine anomalies or gradual changes may contaminate training. Regime-specific reservoirs use seeded uniform sampling of up to 12,000 rows per regime. A regime needs at least 128 eligible training rows. Loaded and off or offloaded have separate parameters. Unknown and transition observations remain unscorable. Neither model hyperparameters nor regime rules are selected using test data. Protocol v1 fixes all model hyperparameters up front and calibrates alarm thresholds on validation.

## Features

The 34 ordered features comprise seven current analog measurements and their first differences, 12 trailing mean, population standard deviation, minimum and maximum values on TP3, oil temperature and motor current, three prior-history EWMA levels on the same channels, two pressure differentials (TP2 minus TP3 and TP3 minus reservoir pressure, both in bar), the two normalized valve bits and elapsed seconds since an observed unambiguous valve state change. Elapsed time saturates at the nominal 12-sample horizon. An unknown change time uses that saturation value.

The rolling window includes the current sample and the previous eleven observations. The score needs twelve prior observations for the finite-history EWMA. Its normalized weights are proportional to `(1 - α)^age` with `α = 0.25`. Current readings are scored before they enter that history. The ring buffer has fixed capacity. Gaps, malformed inputs, duplicate clocks, clock regressions and source-order reversals clear state. Missing or invalid essential inputs produce null scores with reasons. Values outside the purely numerical transform domain (absolute value above 10¹² in input units) are treated as unscorable. This is a computation guard. Analog flatline observations remain eligible when the other checks pass, with a separate suspicion bitmask. The same extractor gives equivalent incremental and batched vectors at absolute tolerance 10⁻¹².

## Detector scores

All scores increase with unusual behavior. Contributions indicate mathematical terms in a detector score. They supply no causal diagnoses or failure probabilities.

| Detector | Fit and score |
| --- | --- |
| Robust MAD | Fit coordinate medians and scales `max(1.4826 × MAD, 0.05 × training SD, 10⁻⁶)` per regime. Take the mean of the top quarter of absolute standardized deviations. Each coordinate deviation can be returned. |
| EWMA | Fit robust scale and center for prior-EWMA innovations on the seven analog channels. Take the top-quarter mean of the larger of absolute standardized innovation and half of the training-anchored analog level deviation. Finite history admits every eligible reading, including an alarming reading. The anchor can retain sensitivity when the recent history adapts to a sustained shift. |
| PCA | Center and scale on training, with a standard deviation floor of 10⁻⁶. Fit up to six full-SVD components per regime. Sum squared standardized reconstruction residuals, and expose the coordinate terms. |
| Isolation Forest | Fit 32 seeded trees per regime with up to 256 samples per tree, full feature sampling, and no bootstrap. Depth is bounded by the ceiling of log₂(sample count). The score is `2^(-mean path / c(sample count))` using scikit-learn's average path-length definition. Use float32 splits and numerical state only for inference. No native attribution is exposed. |
| Constant and seeded random | References use 0 and a seeded uniform score keyed by source ordinal. They share the model eligibility and alarm protocol. |

The Isolation Forest implementation compares its positive scores against negated scikit-learn scores at absolute tolerance 10⁻¹², including fixed-seed probes, zeros and sampled training values. Model export and reload are checked on the same probes. Feature or detector ineligibility produces a null score and a reason.

## Alarms and metrics

Validation scores define eight fixed quantile candidates. Choose the lowest candidate whose observed alarm rate meets the configured budget, 8 incidents per 24 hours of eligible observed exposure by default. Exposure counts nominal equally spaced samples and caps shorter observed intervals at their durations. Ineligible intervals and large gaps do not accrue wall-clock exposure. If no candidate fits, alarms are disabled and the run records the reason. The local test ledger binds a dataset and detector to the first frozen numeric model, threshold and alarm policy. A changed policy cannot be evaluated in the same registry after the test is claimed.

The default alarm needs at least three consecutive exceedances and 20 s of high-threshold dwell. Its start is the confirmation time. The lower hysteresis threshold is 85% of the high threshold. Within eligible continuous observations, merge incidents within 30 s and suppress separate incidents inside a 60 s cooldown. Gaps and unscorable rows break incidents and reset this state. Reports include each detector's score coverage, per-regime coverage and incident counts, and common-coverage comparisons with the original frozen thresholds. Validation reports list the candidate alarm rates and, where label semantics permit, conditional or synthetic event overlap.

MetroPT-3's published clock basis and interval endpoint semantics remain unresolved. Authoritative event metrics, conventional pointwise PR metrics, and VUS-PR are unavailable for MetroPT-3. Unlabeled intervals remain unknown. The explicitly optional `--exploratory-source-clock` uses `metropt3-same-source-civil-clock-inclusive-end-minute-v1`. It treats clocks as compatible civil readings and extends the published end minute by one minute into a half-open interval. All resulting event matches, misses, latencies and outside-interval alarm counts are conditional. An outside-interval alarm has unknown truth status. Original annotation metadata stays unchanged. [UCI failure reports](https://archive.ics.uci.edu/dataset/791/metropt+3+dataset)

The synthetic benchmark uses separate seeds 1701, 2867 and 4733, 4,800 observations per partition and a 10 s interval. Its simulated compressor changes valve regime normally and has coupled pressure, temperature and current. Synthetic validation and test include pressure deviation, relationship change, gradual degradation, and oscillation events. The feature engine never receives the event labels, scenario names or seeds. Reports use reliable labels to compute event recall and latency, pointwise precision and recall, and trapezoidal PR-AUC on scored rows. Matching is chronological and one-to-one. A short alarm confirmed after an event's end does not match it.

Full synthetic VUS-PR is unavailable across unscorable interruptions. The fixed test slice at indices 550 through 699 is contiguous and contains positive and negative truth labels. VUS-PR for that slice uses a maximum buffer of 12 rows. The BSD-3-Clause aeon v1.5.0 PR implementation is vendored at commit `e5c37bb0a54950b552df33546c47510fffa0752b`. It reproduces the upstream value 0.7493254559 to 10 decimal places and the perfect-ranking zero-buffer example. The wrapper enforces regular complete scoring, both labels and finite inputs. [aeon VUS-PR documentation](https://www.aeon-toolkit.org/en/v1.5.0/api_reference/auto_generated/aeon.benchmarking.metrics.anomaly_detection.range_pr_vus_score.html) · [Vendored license](../src/machinarch/learning/LICENSE.aeon.txt)

M2 reports observed alarm frequency and conditional or synthetic detection evidence. Point-adjusted F1 is excluded. No detector is guaranteed to outperform another.
