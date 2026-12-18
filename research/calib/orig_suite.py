"""The package's baseline experiment (Vertailukoe.py), with the same random draws, fed to every
method: the three baselines, entropymix's current code and the new hypothesis comparison.
Levels (dB) are added from a separate random stream, so the arrival times are exactly the
package's. usage: python3 orig_suite.py OUT.csv [--budget 8] [--adaptive]"""
from __future__ import annotations
import math, random, statistics, sys, os, argparse, itertools
import sim, experiment as E

C = 343.0
S = [(-9, 8), (9, 8), (11, -1), (7, -9), (-8, -8), (-10, 1)]
P = [(-6, 6), (6, 6), (8, 0), (5, -6), (-6, -5), (-7, 1), (0, 0), (4, 3), (-4, -2), (0, -5), (-3, 4), (5, -2)]
CASES = ("puhdas", "viive", "sijainti", "vaihto", "poikkeama", "yhdistelma")
TRUTH = {"puhdas": ("ok",), "viive": ("delay", 2), "sijainti": ("place", 2), "vaihto": ("swap", 1, 4),
         "poikkeama": ("delay", 2), "yhdistelma": ("placedelay", 2)}


def rel(a):
    return [x - min(a) for x in a]


def times(s, p, d):
    return rel([1000 * math.dist(x, p) / C + y for x, y in zip(s, d)])


def truth_world(case):
    s = S.copy(); d = [0.0] * 6
    if case in ("viive", "yhdistelma", "poikkeama"): d[2] = 3.8
    if case in ("sijainti", "yhdistelma"): s[2] = (9.5, -2)
    if case == "vaihto": s[1], s[4] = s[4], s[1]
    return s, d


def example(case, seed, extra_spots=()):
    """Same draws as Vertailukoe.example; extra_spots (adaptive points) come after, from their own stream."""
    rng = random.Random(seed)
    lv_rng = random.Random(10_000 + seed)
    s, d = truth_world(case)
    obs = []
    for j, p in enumerate(P):
        q = tuple(x + rng.gauss(0, 0.12) for x in p)
        t = [x + rng.gauss(0, 0.10) for x in times(s, q, d)]
        if case == "poikkeama" and j == 2: t[4] += 12
        obs.append(_pt(p, q, t, s, lv_rng))
    ex_rng = random.Random(20_000 + seed)
    extra = []
    for p in extra_spots:
        q = tuple(x + ex_rng.gauss(0, 0.12) for x in p)
        t = [x + ex_rng.gauss(0, 0.10) for x in times(s, q, d)]
        extra.append(_pt(p, q, t, s, lv_rng))
    return obs, extra


def _pt(p, q, t, s, lv_rng):
    o = {}
    for i, (ti, si) in enumerate(zip(t, s)):
        dd = max(0.2, math.dist(si, q))
        o[i] = (ti, -20 * math.log10(dd) + sim.beam_db(si, q) + lv_rng.gauss(0, 2.0))
    return {"at": p, "obs": o}


def score(pred_spk, pred_delay, chk):
    """Vertailukoe.score: |error difference| over all 15 pairs at each check point."""
    out = []
    for m in chk:
        pr = sim.predict(pred_spk, pred_delay, m["at"])
        act = [m["obs"][i][0] for i in range(6)]
        e = [x - y for x, y in zip(pr, act)]
        out += [abs(x - y) for i, x in enumerate(e) for y in e[:i]]
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("out"); ap.add_argument("--budget", type=int, default=8); ap.add_argument("--adaptive", action="store_true")
    ap.add_argument("--seeds", type=int, default=20)
    ap.add_argument("--seed0", type=int, default=0)
    a = ap.parse_args()
    if os.path.exists(a.out):
        sys.exit("refusing to overwrite " + a.out)
    rows = []
    cand = [(x, y) for x in range(-8, 9, 2) for y in range(-8, 9, 2) if math.hypot(x, y) <= 8.5]
    for case in CASES:
        truth = TRUTH[case]
        per = {k: ([], {"right": 0, "partly": 0, "wrong": 0, "abstain": 0}) for k in list(E.METHODS) + ["entropymix now"]}
        prod_in, kept, extras = [], [], 0
        for seed in range(a.seed0, a.seed0 + a.seeds):
            obs, _ = example(case, seed)
            fit, chk = obs[:a.budget], obs[8:]
            res_h = sim.m_hypotheses(S, fit)
            if a.adaptive:
                spots = []
                here = fit[-1]["at"]
                while res_h["call"][0] == "unsure" and "rival" in res_h and len(spots) < 3:
                    nxt = sim.next_spot(S, fit, res_h, [c for c in cand if c not in spots], here)
                    if nxt is None: break
                    spots.append(nxt); here = nxt
                    _, ex = example(case, seed, spots)
                    res_h = sim.m_hypotheses(S, fit + ex)
                extras += len(spots)
                if spots:
                    fit = fit + example(case, seed, spots)[1]
            prod_in.append((S, fit, 24.0)); kept.append((fit, chk, res_h))
        prod = E.prod_trials(prod_in)
        for t, (fit, chk, res_h) in enumerate(kept):
            for k in per:
                res = prod[t] if k == "entropymix now" else res_h if k == "hypotheses" else E.METHODS[k](S, fit)
                per[k][0].extend(score(res["spk"], res["delay"], chk))
                per[k][1][E.verdict(res["call"], truth)] += 1
        for k, (errs, tally) in per.items():
            rows.append([case, k, a.budget, round(extras / a.seeds, 2) if k == "hypotheses" else 0, len(errs),
                         round(statistics.median(errs), 3), round(statistics.quantiles(errs, n=100, method="inclusive")[89], 3),
                         tally["right"], tally["partly"], tally["wrong"], tally["abstain"]])
    with open(a.out, "x", encoding="utf-8") as f:
        f.write("tapaus;menetelma;pisteet;lisapisteet;parivirheita;mediaani_ms;p90_ms;oikein;osittain;vaarin;pidattaytyy\n")
        for r in rows:
            f.write(";".join(str(x) for x in r) + "\n")
    print(open(a.out).read())


if __name__ == "__main__":
    main()
