# Detector evaluation

## Planned detectors

| Detector | Planned scoring method |
| --- | --- |
| Regime-conditioned robust MAD | Fit medians and scaled median absolute deviations per operating regime using eligible training observations. Define minimum support and a zero-MAD policy. Mark unsupported regimes unscorable. |
| EWMA | Update state from past valid observations only. Score the current deviation against the prior state using a fixed warm-up and gap policy. |
| PCA reconstruction error | Fit scaling and components on training data. Score residual energy in the fixed feature space. |
| Isolation Forest | Fit seeded trees on causal training features. Orient scores so larger values indicate more unusual behavior. |
| Temporal convolutional autoencoder | Fit one compact causal model on trailing windows. Report reconstruction error, with fixed capacity, seed, and a clear scoring alignment. |

Use identical input eligibility and split definitions when comparing detectors. Measure deep learning and classical baselines under the same protocol. Their relative performance is an empirical question.

## Split and leakage controls

- Freeze chronological train, validation, and test boundaries before inspecting test performance. Assign events wholly to a partition or document exclusions for boundary events.
- Fit scaling, imputation, regime rules and feature parameters on training data only. If training uses unlabeled data, document potential contamination.
- Extract each feature from telemetry available at its scoring timestamp. Avoid centered windows, look-ahead interpolation, and future-derived regime labels.
- Apply a temporal embargo when windows, smoothing state, label horizons, or dependence cross split boundaries. Set its duration from the maximum dependency and record embargoed coverage.
- Select model settings and alarm thresholds on validation only. Freeze event matching, gap and cooldown policies before evaluating the untouched test split. Report all test exclusions and keep detector outputs reproducible.

## Reporting

- Report detected and missed documented events, event-level recall, and alarm counts outside documented intervals. Use event-level precision only where target labels support it. An outside-interval alarm on MetroPT-3 has unknown truth status.
- Measure latency as first matched alarm time minus the documented interval start. Report misses and intervals that could not be scored separately. Record clock resolution and interval uncertainty.
- Report coverage as scored and unscorable counts and their denominators, with breakdowns by gaps, sensor faults, warm-up, embargo and unsupported regimes. Keep missing scores absent.
- Report VUS-PR only after pinning a reference implementation and verifying it against supplied reference outputs and independently checked small cases. Record the exact version, score orientation, buffers, timeline and label mask. When unknown labels or unscorable gaps prevent a defensible calculation, report it as unavailable with the reason. Keep gaps from becoming adjacent after masking. [VUS reference implementation](https://github.com/TheDatumOrg/VUS)
- Point-adjusted F1 is prohibited as a headline metric. Keep synthetic checks separate from real benchmark evidence.

M0 has no detector scores or benchmark results.
