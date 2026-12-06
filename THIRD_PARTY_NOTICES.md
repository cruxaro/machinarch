# Third-party notices

Machinarch is licensed under Apache-2.0. The components below retain their own terms.

| Component | Terms | Distribution |
| --- | --- | --- |
| aeon range PR and VUS routines, upstream v1.5.0 | BSD-3-Clause | Copyright and full license in [LICENSE.aeon.txt](src/machinarch/learning/LICENSE.aeon.txt). Machinarch adapts the upstream implementation for its frozen metric wrapper. |
| Apache ECharts and zrender | Apache-2.0 and BSD-3-Clause, respectively | The built workstation includes both license texts and the Apache ECharts NOTICE file. |
| React, React DOM, Scheduler, React Router and React Router DOM | MIT | The built workstation includes original license and copyright text. |
| cookie, set-cookie-parser and tslib | MIT, MIT and 0BSD, respectively | Original texts are included in the built workstation notices. |
| Barlow Condensed, IBM Plex Sans and IBM Plex Mono | SIL Open Font License 1.1 | The built workstation includes the Latin WOFF2 subset from locked Fontsource packages and the original OFL texts. |

The production build assembles the exact locked frontend inventory, including conservative notices for runtime type packages, in `machinarch/workstation_dist/licenses/frontend-notices.txt` and includes the individual OFL files in that directory. The source distribution retains the notice generator and locked package versions. Python runtime dependencies install separately with their own notices.

MetroPT-3 is distributed by the UCI Machine Learning Repository under CC BY 4.0. Credit Narjes Davari, Bruno Veloso, Rita Ribeiro and Joao Gama, *MetroPT-3 Dataset*, DOI 10.24432/C5VW3R. The public Telemetry screenshot shows a small selection of normalized source readings plotted by Machinarch. See the [screenshot attribution](docs/screenshots.md) and [dataset terms](https://creativecommons.org/licenses/by/4.0/). Release distributions contain no raw industrial datasets or trained model weights.

Machinarch trademark clearance remains unverified. Third-party names identify their respective projects and packages.
