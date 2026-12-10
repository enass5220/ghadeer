# FloodGuard roadmap: $0 improvements

Free improvements, best value first. We work through them one at a time and tick each
item off here when it lands on `main`.

Status: `[x]` done · `[~]` in progress · `[ ]` not started

## Accuracy

1. [~] **Sharper elevation.** Swap Open-Meteo's 90 m DEM (Copernicus GLO-90, whole-metre
   heights) for Copernicus GLO-30: free, 30 m squares, decimal heights. Biggest fix for
   small dips such as the Coastal Highway spots. *Code done (migration 013); takes effect
   after the next road import + terrain run, then a retrain.*
2. [ ] **Satellite flood maps.** Sentinel-1 radar is free and sees standing water through
   clouds. After each storm it can mark which roads were actually flooded, so the model
   gets real examples even where nobody reported.
3. [ ] **Land cover.** ESA WorldCover (free) shows paved areas versus bare soil and sand.
   Paved areas shed water faster, so the model can tell where runoff collects.
4. [ ] **A better rain record.** NASA's free GPM satellite rainfall adds past storms to the
   training data, so the model learns from years of storms instead of a few weeks.
5. [ ] **More trusted reports.** Let drivers add a quick photo or a water-depth pick
   (ankle, knee, door). Reports with that detail are better training examples.
6. [ ] **Honest testing.** Score each new model on a storm it never saw before it goes
   live, and keep it only if it beats the old one.

## Efficiency

1. [x] **Compute road facts once.** Elevation, coast distance, sabkha and catchment don't
   change, so work them out on import and store them, not on every run. *Done: all stored
   on road_segments at import (length too, since migration 013); scoring only reads them.*
2. [x] **Skip dry days.** When no rain is forecast for 24 hours and none fell recently,
   keep the last scores instead of rescoring every road. *Done: dry forecasts never run
   the model, and roads already at 0 are not rewritten.*
3. [ ] **Score only the roads that matter.** Rescore roads near rain, known spots or recent
   reports first, and the rest less often.
4. [ ] **Lighter map data.** Send the apps only the roads above the alert threshold plus
   nearby spots, which saves drivers' data and battery.
5. [ ] **Retrain only with new data.** Retrain only when enough new checked examples have
   come in, rather than after every storm.
