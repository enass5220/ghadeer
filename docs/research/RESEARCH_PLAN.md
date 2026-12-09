# Research plan: a $0 crowd-assisted flood early-warning system for coastal North African cities

Working title: *Free data and citizen reports for road-flood early warning in a data-poor
coastal city: a storm-held-out evaluation in Misrata, Libya.*

Status: plan, December 2026. Data collection runs from now on (see "Storm protocol").

## 1. Motivation and claimed contributions

Misrata has no public drainage maps, no official flood inventory and no paid data feeds,
yet its roads flood after most heavy storms and the water often stays for days. FloodGuard
already runs on free data only (Open-Meteo weather, Open-Meteo/Copernicus elevation,
OpenStreetMap roads and coastal features) plus driver reports and the Mawasim community
site. The paper claims four contributions, each of which needs the evaluation in section 5:

1. **A working $0 early-warning system in a data-poor city**, and an honest measure of how
   well it warns before and during storms it never trained on.
2. **Evidence that terrain-only models miss urban road floods.** The motivating case: two
   Coastal Highway spots scored 24 and 9 on the 90 m terrain score, yet stayed flooded for
   days. We measure how many reported floods a terrain-only ranking misses, and whether
   finer elevation (GLO-30) closes the gap.
3. **Crowd and community reports as training labels** in an Arab/North African city, where
   such labels are almost unstudied, and how much they add over terrain and rain alone.
4. **Coastal sabkha and lowland flooding**: whether proximity to sabkha and low wet ground
   explains the long-lasting floods that elevation alone does not.

## 2. Research questions and hypotheses

| | Question | Hypothesis (tested in section 5) |
|---|---|---|
| RQ1 | How well does the model rank roads that people report flooded, on storms it never saw? | H1: the model beats every single-signal baseline (rain only, elevation only, basin score) on PR-AUC, pooled over held-out storms. |
| RQ2 | How often do terrain-only scores miss reported floods? | H2: a large share of reported flooded roads fall outside the top 5% of a terrain-only ranking (to be quantified; no threshold fixed in advance beyond "report the share with a confidence interval"). |
| RQ3 | Do crowd and Mawasim labels improve a model trained on terrain and rain? | H3: retraining without crowd/Mawasim labels lowers PR-AUC on held-out storms. |
| RQ4 | Does GLO-30 (30 m) beat the 90 m elevation for this task? | H4: GLO-30 features raise PR-AUC and lower the terrain-only miss rate in RQ2. |
| RQ5 | Do sabkha / lowland features help with coastal floods? | H5: dropping coastal/sabkha features lowers recall on coastal segments (within 2 km of the coast). |
| RQ6 | How much warning does the forecast give? | H6: for warned floods, the first forecast alert comes hours before the first report (report the median and spread). |
| RQ7 | Does "flooded before, floods again" (persistence) already do the job? | H7 (null we must take seriously): the persistence baseline is strong; the model must add to it, especially on roads with no flood history. |

RQ7 matters: if persistence wins, the honest finding is that the community memory is the
signal, and the paper should say so.

## 3. Related work (verified citations; extend before writing)

Every entry below was located during planning; check the final version of each before
citing numbers from it.

**Citizen observations and crowdsourced labels for floods**
- Assumpção, T. H., Popescu, I., Jonoski, A., Solomatine, D. P. (2018). Citizen observations
  contributing to flood modelling: opportunities and challenges. *Hydrology and Earth System
  Sciences* 22, 1473–1489. https://doi.org/10.5194/hess-22-1473-2018
- Yuan, F., Lee, C.-C., Mobley, W., Farahmand, H., Xu, Y., Blessing, R., Dong, S.,
  Mostafavi, A., Brody, S. D. (2023). Predicting road flooding risk with crowdsourced
  reports and fine-grained traffic data. *Computational Urban Science* 3, 15.
  https://doi.org/10.1007/s43762-023-00082-1 — closest prior work: Waze reports as labels
  for road inundation in Houston, with traffic speed; storm-by-storm testing (Harvey,
  Imelda). Our setting differs: no Waze/INRIX, a data-poor city, free data only.
- Ensemble learning for road-network flood prediction from crowd-sourced data, Washington,
  D.C.: https://www.ncbi.nlm.nih.gov/pmc/articles/PMC12546731/ (get the full citation).
- Reporting bias in 3-1-1 and Waze flood reports (under-reporting in some neighbourhoods):
  found in the same search; locate the exact paper (Yuan et al. group, NSF PAR
  https://par.nsf.gov/biblio/10481377) before citing.

**Data-driven urban flood susceptibility and its limits**
- Critical review of ML for flood modelling, *Journal of Flood Risk Management* (2025):
  https://publikationen.bibliothek.kit.edu/1000182092/160644299 (ML cannot capture flood
  physics; limited input data).
- Systematic review of urban flood susceptibility mapping, *Remote Sensing* 17(3), 524
  (2025): https://mdpi.com/2072-4292/17/3/524
- Seleem, O. (2023). PhD dissertation, University of Potsdam, on data-driven urban pluvial
  flood mapping and transferability: https://publishup.uni-potsdam.de/files/59813/seleem_diss.pdf

**Free global elevation models**
- Hawker, L., Uhe, P., Paulo, L., Sosa, J., Savage, J., Sampson, C., Neal, J. (2022).
  A 30 m global map of elevation with forests and buildings removed (FABDEM).
  *Environmental Research Letters* 17, 024016. https://doi.org/10.1088/1748-9326/ac4d4f
  — reports lower vertical error than Copernicus GLO-30 in built-up areas; a candidate
  third DEM for RQ4 (licence: check, it is free for research but not all uses).
- Vertical accuracy of free global DEMs (FABDEM, Copernicus, NASADEM, AW3D30, SRTM) in
  flood-prone environments, *International Journal of Digital Earth* (2024):
  https://doi.org/10.1080/17538947.2024.2308734
- Copernicus DEM product page (GLO-30 is a surface model: buildings included):
  https://dataspace.copernicus.eu/explore-data/data-collections/copernicus-contributing-missions/collections-description/COP-DEM

**Libya and the region**
- Armon, M., Shmilovitz, Y., Dente, E. (2025). Anatomy of a foreseeable disaster: lessons
  from the 2023 dam-breaching flood in Derna, Libya. *Science Advances*.
  https://www.ncbi.nlm.nih.gov/pmc/articles/PMC11952095/
- Nemnem et al. (2025), *Nature Communications*, on the Derna flood (hydrology, ML,
  eyewitness accounts): locate the full citation.
- Nazeer, M., et al. (2025). Emerging from the depth: preliminary clues on
  groundwater upsurge in the coastal city of Zliten, Libya. *Geomatics, Natural Hazards and
  Risk* 16. https://research.polyu.edu.hk/en/publications/emerging-from-the-depth-preliminary-clues-on-groundwater-upsurge-/
  — Zliten is ~60 km from Misrata; groundwater flooding of low coastal ground is directly
  relevant to RQ5 (check the full author list).
- WMO (2024). The northwestern regions of Libya affected by severe weather event on 5 & 6
  December 2024 (129 mm at Tamina, Misrata): https://wmo.int/node/25022
- Groundwater convergence and salinisation around sabkhas, Bahira plain, Morocco:
  https://epic2-clone.awi.de/id/eprint/30602 (sabkha hydrology background).

**Methods**
- Roberts, D. R., et al. (2017). Cross-validation strategies for data with temporal,
  spatial, hierarchical, or phylogenetic structure. *Ecography* 40(8), 913–929.
  https://doi.org/10.1111/ecog.02881 — justifies blocked (storm-held-out) testing.
- Zippenfenig, P. (2023). Open-Meteo.com Weather API [software]. Zenodo.
  https://doi.org/10.5281/zenodo.7970649 (Open-Meteo asks to be cited; data CC BY 4.0).
- XGBoost: Chen, T., Guestrin, C. (2016), KDD — standard citation, add the DOI when writing.

**Still to search** (do not cite until found): flood early-warning systems in MENA cities;
citizen flood reporting in Arabic social media; Mediterranean medicanes and Libyan rainfall
climatology; OpenStreetMap completeness in Libya.

## 4. Data and methods

**Unit of analysis.** One road segment (OpenStreetMap way piece) per storm.

**Storm.** A period of rain at the city centre separated from the next by at least 24 dry
hours. Start and end come from `weather_observations` (Open-Meteo, 15-minute polls).

**Labels (ground truth).** A segment is flooded in a storm if, between the storm start and
72 hours after its end (water lingers), any of these lies within 50 m of it:
- a driver report in the app (`crowd_report`);
- a Mawasim report of water on a road (`external_feed`, not drainage complaints);
- an operator field check that found water (`ai_field_verifications`, true).
An operator check that found it dry overrides reports. All other segments are labelled 0
and marked `unreported`: they are "no one reported water", not "verified dry". This is the
main label-noise threat (section 6).

**Predictions.** Logged live by the backend (migration 012, `services/storm_log.py`): every
hour while rain is forecast (`forecast` phase, the 24 h forecast probability) and every hour
while it rains (`observed` phase), every segment's probability plus the model version and the
rain inputs. Because they are logged when made, the model cannot have seen the storm,
provided it was trained before the storm began; the evaluation script checks this.

**Features.** As in `ml-pipeline/floodml/features.py`: elevation (min, max, relief, slope),
basin sink score, upstream catchment, underpass/ford, distance to coast, near sabkha or
lowland, and rain (1 h, 3 h, 24 h, 72 h, intensity ratio) and soil moisture.

## 5. Evaluation design

**Held-out protocol.** Two complementary tests, both blocked by storm (Roberts et al. 2017):
1. *Prospective*: the live model's logged predictions on each new storm (no retraining).
2. *Leave-one-storm-out (LOSO) retraining*: for each storm, retrain on all labelled rows
   outside that storm's window (24 h before to 72 h after) and test on it. This is what the
   ablations use. Synthetic bootstrap rows stay in training; they carry no storm.

**Baselines** (all computed per segment per storm):
| Name | Score | What it tests |
|---|---|---|
| rain_only | storm peak 24 h rain, same for every road | does the storm alone explain floods (only skilful when pooling storms) |
| elevation_only | minus the lowest elevation | lowest-point heuristic |
| basin_only | topographic sink score | the 90 m terrain score that missed the Coastal Highway |
| known_spot | reported or confirmed flooded before the storm | persistence / community memory |
| model_forecast | max forecast probability in the 24 h before | early warning |
| model_observed | max live probability during the storm | nowcast |

**Ablations** (LOSO retraining, `evaluate_storms.py ablate`):
- full model;
- without crowd and Mawasim labels (operator checks and synthetic rows only) → RQ3;
- without coastal/sabkha features → RQ5;
- GLO-30 vs 90 m: export the same storms twice, once after enriching terrain with each
  elevation source, and compare the two runs → RQ4 (needs the GLO-30 enrichment from the
  parallel elevation work; FABDEM is an optional third arm).

**Metrics.** Floods are rare (a few dozen of thousands of segments), so:
- PR-AUC (average precision) as the primary metric, with the base rate reported beside it;
- ROC-AUC (secondary; flattering under imbalance);
- R-precision (precision in the top k, k = number of flooded roads) and recall in the top 5%
  of roads (what a field team could check);
- for the probability scores only: precision, recall, F1 at 0.5, and the Brier score;
- warning lead time: hours from the first forecast alert (≥ 0.5) to the first report, for
  warned floods (median and range);
- RQ2 miss rate: 1 − recall in the top 5% for each terrain-only ranking (elevation_only,
  basin_only).
Uncertainty: bootstrap over segments within a storm (to add at analysis time; the script
reports point estimates), and report every storm separately as
well as pooled; with few storms, avoid significance claims and show per-storm results.

**Minimum data.** Three storms with at least ~20 flooded segments each, at least one with
operator field checks. Fewer than that is a short paper / workshop paper.

## 6. Threats to validity

- **Labels are reports, not water.** Unreported roads may have flooded (false negatives),
  especially on roads few people drive or in neighbourhoods that report less (the reporting
  bias seen with Waze/3-1-1). Mitigation: report results on the verified subset too; compare
  report density with road traffic (telemetry pings) to show where coverage is thin.
- **Feedback loop.** The app shows predicted risk to drivers, which may steer where people
  look and report. Mitigation: compare reports on roads the app flagged vs did not; note it.
- **Persistence leakage.** Known flood spots enter training as positives; testing on the same
  roads in a later storm rewards memory. LOSO excludes only the held-out storm's own rows,
  so also report results on roads with no flood history (H7).
- **Terrain changes between runs.** Elevation enrichment can change between storms (GLO-30
  roll-out). The export freezes each storm's terrain into its CSV at export time; export each
  storm soon after it ends and keep the CSVs.
- **Few storms.** Misrata gets a handful of heavy storms a year; conclusions are per city
  and per season. Say so; do not generalise to "North Africa" beyond the method.
- **Model and threshold chosen on the same data.** Fix the 0.5 alert threshold and the
  metrics now (this document) before seeing the evaluation storms.
- **Snapping.** 50 m snapping can attach a report to the wrong road at junctions; check a
  sample by hand and report the error rate.

## 7. Ethics, data permission and reproducibility

- **Mawasim.** The site owner gave verbal permission to use the reports. Before submission,
  get it in writing (an email is enough) stating use for research and publication, and
  whether the site may be named. Publish only aggregated or segment-level labels, not the
  reports' text or photos.
- **Driver reports and telemetry.** No accounts are collected, but locations and times can
  still identify people. Release only segment-level labels per storm, never raw report
  points or telemetry traces. Check whether the university requires ethics review for
  secondary use of public reports (many treat it as exempt; ask, and record the answer).
- **Licences.** Open-Meteo data are CC BY 4.0 (cite Zippenfenig 2023); OpenStreetMap is
  ODbL (attribute "© OpenStreetMap contributors"; derived road labels are a derived
  database); Copernicus DEM has its own free licence (cite it); FABDEM's licence restricts
  some uses (check before using it).
- **Release.** Code is in this repository. Release the per-storm CSVs (segment id, OSM way
  id, features, labels, scores) and `results.json`, with the commit hash of the model used.
- **Safety.** The paper must say the system is advisory, may miss floods, and does not
  replace official warnings from the Libyan National Meteorological Centre.

## 8. Storm protocol (what to do each storm)

1. Before the season: deploy with migration 012 applied, so snapshots are logged
   automatically (check `storm_snapshot_runs` fills when rain is forecast).
2. Do not retrain the model by hand during a storm. Automatic retraining already waits until
   the rain is over; note each retrain time (it is in the model meta and snapshot runs).
3. During and just after the storm: operators log field checks on a sample of flagged and
   unflagged roads (both, so false alarms and misses are both measured).
4. About 4 days after the rain stops (after the 72 h linger window), freeze the storm:
   ```
   cd ml-pipeline
   python evaluate_storms.py export --name storm-YYYY-MM-DD --start <rain start, UTC> --end <rain end, UTC> --out ../research-data/storms
   ```
   Keep the CSVs out of the public repo until the release step in section 7.
5. Score all storms so far:
   ```
   python evaluate_storms.py score ../research-data/storms/*.csv --json ../research-data/results.json
   python evaluate_storms.py ablate --train data/training.csv ../research-data/storms/*.csv
   ```
   (`data/training.csv` comes from `build_dataset.py`.)
6. Write a short storm note: dates, rain totals, number of reports, Mawasim vs app reports,
   anything unusual (power cuts, app down, model retrained).

## 9. Candidate venues

Applied hazards and disaster-risk venues fit best; a top ML venue is unlikely.
- *Natural Hazards and Earth System Sciences* (NHESS, EGU, open access): strong fit for
  methods plus a case study.
- *International Journal of Disaster Risk Reduction* (Elsevier): fits the early-warning and
  community angle.
- *Natural Hazards* (Springer).
- *Journal of Flood Risk Management* (Wiley).
- *Computational Urban Science* (Springer, open access): where the closest prior work
  (Yuan et al. 2023) appeared.
- ISCRAM conference (crisis response and information systems): a good first venue for a
  short paper after one or two storms.
- Climate Change AI workshops at ML conferences: a short paper on the data-poor setting.
Check each venue's current deadlines and article-processing charges before choosing; a
conference or workshop paper first, then a journal paper with more storms, is a realistic
path.

## 10. Timeline (indicative)

- Dec 2026 – Mar 2027: winter storm season; log every storm (section 8).
- After 2 storms: ISCRAM/workshop short paper on RQ1, RQ2, RQ6.
- After 3+ storms with GLO-30 in place: journal paper with all RQs.
