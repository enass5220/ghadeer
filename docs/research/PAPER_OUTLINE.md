# Paper outline

**Working title:** Free data and citizen reports for road-flood early warning in a
data-poor coastal city: a storm-held-out evaluation in Misrata, Libya

Target: ~8,000 words for a journal (NHESS / IJDRR), or a 6–8 page short paper (ISCRAM /
workshop) with sections 4–6 condensed. Numbers in brackets are placeholders to fill from
`evaluate_storms.py` results; do not write them before the storms are scored.

## Abstract (~250 words)
Problem (road floods in data-poor North African cities; no drainage maps or flood records)
→ approach (a $0 system: Open-Meteo, free DEMs, OpenStreetMap, driver and community
reports as labels, gradient-boosted trees) → evaluation (N storms, storm-held-out, baselines
and ablations) → key results (PR-AUC vs baselines; share of reported floods terrain-only
missed; value of crowd labels; median warning lead time) → implication (crowd reports are
the missing flood inventory; terrain-only maps are not enough on flat coastal ground).

## 1. Introduction
- Urban road flooding in North African coastal cities; Misrata as a case (WMO Dec 2024
  event; recurring street flooding).
- The data gap: no drainage network data, no inventories, paid services unaffordable.
- Terrain-only susceptibility is the usual fallback; the Coastal Highway example (90 m
  scores 24 and 9, flooded for days) as the motivating failure.
- Contributions (the four from the research plan, stated as findings once measured).

## 2. Related work
2.1 Citizen observations and crowdsourced labels in flood modelling (Assumpção et al. 2018;
Yuan et al. 2023; Washington, D.C. ensemble study).
2.2 Data-driven urban flood susceptibility and its limits (2025 reviews; transferability).
2.3 Free global DEMs and their errors in cities (GLO-30 is a surface model; FABDEM).
2.4 Floods in Libya and coastal groundwater/sabkha flooding (Derna 2023 studies; Zliten
groundwater upsurge).
2.5 Gap: no storm-held-out evaluation of a free, crowd-assisted warning system in a
data-poor Arab/North African city.

## 3. Study area and data
3.1 Misrata: climate, coastal plain, sabkha and lowland, road network (OSM coverage).
3.2 Weather: Open-Meteo current, forecast and history (15-minute polls, 24 h forecast).
3.3 Terrain: 90 m elevation vs GLO-30 (and FABDEM if used); derived basin, catchment,
underpass/ford, coast distance, sabkha proximity.
3.4 Reports: driver reports (app), Mawasim community reports, operator field checks;
counts per storm (Table 1).
3.5 Storms studied: dates, rain totals, reports (Table 2).

## 4. System and model
4.1 Architecture (citizen PWA, operator dashboard, FastAPI + PostGIS, $0 hosting) — one
figure, kept short; the paper is about the evaluation, not the app.
4.2 Labels: how reports become training labels (confidence from votes, operator override,
hard negatives, synthetic bootstrap and its weight).
4.3 Model: XGBoost features, regularisation for tiny data, calibration, terrain-similarity
raise for roads that look like confirmed floods.
4.4 Live scoring and the forecast; how predictions are logged (storm snapshots).

## 5. Evaluation design
5.1 Unit, storm definition, labels (50 m snap, 72 h linger, operator override).
5.2 Protocols: prospective live predictions; leave-one-storm-out retraining.
5.3 Baselines: rain only, elevation only, basin score, persistence (known spot).
5.4 Ablations: without crowd labels; without coastal/sabkha features; 90 m vs GLO-30.
5.5 Metrics: PR-AUC (primary), ROC-AUC, R-precision, recall in top 5%, F1/Brier at 0.5,
warning lead time; per storm and pooled; bootstrap intervals.

## 6. Results
6.1 RQ1: model vs baselines (Table 3: storms × scores, PR-AUC with base rate; Fig.: PR
curves pooled).
6.2 RQ2: what terrain-only misses (share of reported floods outside the top 5%; map figure of
missed spots, e.g. Coastal Highway).
6.3 RQ3–RQ5: ablations (Table 4: full / no crowd / no coastal / 90 m vs GLO-30).
6.4 RQ6: warning lead time (Fig.: histogram of hours from first alert to first report).
6.5 RQ7: persistence vs model, and results on roads with no flood history.

## 7. Discussion
- What the crowd reports capture that terrain cannot (blocked drains, lingering water on
  flat coastal ground, sabkha seepage).
- When persistence is enough and when the model adds value.
- Reporting bias and coverage; the feedback loop of showing risk to drivers.
- Transfer to other coastal North African/Middle Eastern cities: what must change (local
  community feeds, OSM completeness), what transfers (free data stack, protocol).
- Limitations (few storms, report-based labels, one city).

## 8. Conclusion
Two or three sentences on each contribution, and the release.

## Statements
Data availability (per-storm segment-level CSVs and code; raw reports withheld for privacy);
ethics and permissions (Mawasim written permission; ethics review outcome); licences
(Open-Meteo CC BY 4.0, OSM ODbL, Copernicus DEM); competing interests; author contributions.

## Figures and tables (planned)
- Fig. 1: study area map (roads, coast, sabkha, reported flood spots).
- Fig. 2: system and logging pipeline.
- Fig. 3: PR curves, pooled held-out storms.
- Fig. 4: map of floods missed by terrain-only ranking.
- Fig. 5: warning lead times.
- Table 1: data sources, resolution, cost (all $0).
- Table 2: storms (dates, rain, reports by source, field checks).
- Table 3: metrics per storm and pooled, model vs baselines.
- Table 4: ablations.
