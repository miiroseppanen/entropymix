# Calibration research: telling faults apart with few GPS-free points

Separate from the app: nothing here is imported by `entropymix/`. Pure Python 3 (no numpy) plus
Node for running the app's own calibration code.

**Question.** With a handful of phone arrival measurements, can we tell a wrong speaker place,
crossed outputs, a speaker's own delay and a misread arrival apart – and know when to ask for one
more point, when to accept the setup and when to refuse to suggest a fix?

## Files
| File | What |
|---|---|
| `Vertailukoe.py`, `Lahtotaso.csv` | The baseline experiment from the brief, unchanged. `OmaAjo.csv` = our run (identical to Lahtotaso.csv). |
| `sim.py` | World model, the baselines, and the new **hypothesis comparison** (`m_hypotheses`) with next-point choice. |
| `orig_suite.py` | The brief's experiment with the same random draws, fed to every method (+ levels from a separate stream). |
| `experiment.py` | Harder suite: 5 layouts × 9 faults (also wrong scale, silent output, noisy output). |
| `prod_adapter.js` | Cuts `fitLayout`, `solveRig`, `rigCalls` out of `entropymix/static/index.html` and runs them – the real app code, not a port. |
| `results/` | Every run. `orig-*`, `o2…o5-*` are tuning rounds on seeds 0–19; `fresh-*` are seeds 100–119 after tuning; `safer-*` and `swap-*` test two app fixes. |
| `LOCK-*.txt` | Hashes of the code before the hard suite was first run, and after the last change. |
| `Kokeet.csv` | Decision log. |

## Run
```bash
python3 Vertailukoe.py NEW.csv                                   # the brief's baseline
python3 orig_suite.py NEW.csv --budget 5 --adaptive --seed0 100    # all methods, brief's draws
python3 experiment.py NEW.csv --suite hard --budget 8 --adaptive --seed0 100
EM_INDEX=/path/to/index.html python3 experiment.py …            # test another app version
```
Output files are never overwritten.

## Method (hypothesis comparison)
Fit each simple explanation to the points – nothing wrong; one output late; one speaker elsewhere;
both; two outputs crossed; map scale – with a robust loss (one misread arrival can't dominate) and
a per-point clock offset removed by a robust centre. Score = misfit + a BIC-style price per free
number. Fixes too small to matter (< 1 ms, < 0.6 m) count as "nothing wrong". Then:
* **accept** when the best explanation beats every explanation with a *different action* by a margin;
* **one check, no walk** when "late" and "further away" tie for the same output – from the audience
  they sound the same, so the user checks the speaker's own delay setting first;
* **ask for a point** (where the two leading explanations disagree most per metre walked) when two
  different actions tie;
* **refuse** when even the best explanation doesn't fit, or one output's readings scatter.

## Results (fresh seeds 100–119)
| Suite, points | Method | Right | Partly | Wrong | Abstain | P90 (median over cases) |
|---|---|---:|---:|---:|---:|---:|
| Brief, 8 | entropymix now | 18 % | 0 % | 82 % | 0 % | 2.40 ms |
| Brief, 8 | median offset | 50 % | 0 % | 17 % | 33 % | 1.67 ms |
| Brief, 8 | hypotheses | 95 % | 5 % | 0 % | 0 % | 0.87 ms |
| Brief, 5 | hypotheses | 93 % | 6 % | 1 % | 0 % | 0.87 ms |
| Hard, 8 | entropymix now | 26 % | 0 % | 63 % | 11 % | 3.55 ms |
| Hard, 8 | median offset | 43 % | 0 % | 39 % | 18 % | 1.08 ms |
| Hard, 8 | hypotheses | 67 % | 17 % | 11 % | 5 % | 0.93 ms |

Where it fails: a speaker that is both closer than the map and late (the two cancel for
listeners inside the area; 65 % called "OK" – the timing prediction is still right, the panning
position is not), and an output with interference (34 % wrong).

**Limits.** 2-D free field: no reflections, no height, no wrong-peak picking, no phone DSP.
The new method shares the simulator's physics, which flatters it. Not tried on real data yet.
