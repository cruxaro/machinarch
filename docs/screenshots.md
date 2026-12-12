# Workstation screenshots

These desktop captures come from the implemented Chromium workstation. Operations, Incidents, Evaluation and Experiments use synthetic process telemetry or verified saved synthetic evidence.

## Operations

![Synthetic recorded replay and synchronized plots](images/operations.png)

## Telemetry

![A bounded historical MetroPT-3 query and analog and digital plots](images/telemetry.png)

The plotted readings are from *MetroPT-3 Dataset* by Narjes Davari, Bruno Veloso, Rita Ribeiro and Joao Gama, UCI Machine Learning Repository, DOI 10.24432/C5VW3R. Machinarch normalized the data, selected a short interval and a subset of channels, and plotted the resulting readings. Source timestamps remain unzoned. [Source dataset](https://archive.ics.uci.edu/dataset/791/metropt+3+dataset) · [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/)

## Incidents

![Retained synthetic replay incident and evidence controls](images/incidents.png)

### Saved review after restart

![Verified synthetic incident review with revision and expanded evidence identity](images/incident-review.png)

The service restarted after the handoff. The workstation reopened the local bundle and read revision 2 without an active replay. The manifest identity ties the displayed note to the exported evidence.

## Evaluation

![Verified fresh synthetic holdout and event comparison](images/evaluation.png)

## Experiments

![Saved synthetic runs and verified model metadata](images/experiments.png)


## Incoming telemetry

The Telemetry page shows a synthetic local collector, the finalized watermark, a pressure trace and quality for the captured values. The missing and range-rejected readings remain gaps. The screenshot was produced by the running local API and Chromium from the intake acceptance fixture.

![Incoming telemetry with a synthetic device, one pressure trace and a quality table.](images/incoming-telemetry.png)
