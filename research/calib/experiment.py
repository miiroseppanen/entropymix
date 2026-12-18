"""Baseline experiment (rebuilt from the brief's description) + current production code + new methods.
usage: python3 experiment.py out.csv [--seeds 20] [--budget 8] [--suite base|hard] [--adaptive]"""
from __future__ import annotations
import sys, math, random, json, subprocess, os, argparse, itertools
import sim
from sim import World, ring, MS

HERE = os.path.dirname(os.path.abspath(__file__))
INDEX = os.environ.get("EM_INDEX", os.path.join(HERE, "..", "..", "entropymix", "static", "index.html"))


def disk_spots(rng, k, r, centre=(0.0, 0.0), stretch=(1.0, 1.0)):
    out = []
    while len(out) < k:
        x, y = rng.uniform(-r, r), rng.uniform(-r, r)
        if x * x + y * y <= r * r:
            out.append((centre[0] + x * stretch[0], centre[1] + y * stretch[1]))
    return out


# ----------------------------------------------------------------------------- cases
def case_world(case, layout, seed, mark_sd=0.12):
    rng = random.Random(seed * 7919 + hash(case) % 1000)
    mp = layout["spk"]
    w = World(mp, rng, mark_sd=mark_sd)
    n = len(mp)
    i = seed % n
    k = (i + 2) % n
    truth = ("ok",)
    if case == "none":
        pass
    elif case == "delay":
        w.delay[i] = 3.8; truth = ("delay", i)
    elif case == "place":
        a = rng.uniform(0, 2 * math.pi)
        w.true[i] = (mp[i][0] + 2.5 * math.cos(a), mp[i][1] + 2.5 * math.sin(a)); truth = ("place", i)
    elif case == "crossed":
        w.true[i], w.true[k] = mp[k], mp[i]; truth = ("swap", min(i, k), max(i, k))
    elif case == "delay+bad":
        w.delay[i] = 3.8; w.bad_obs[(rng.randrange(layout["fit"]), (i + 1) % n)] = 12.0; truth = ("delay", i)
    elif case == "place+delay":
        r = math.hypot(*mp[i])
        w.true[i] = (mp[i][0] * (r - 1.3) / r, mp[i][1] * (r - 1.3) / r); w.delay[i] = 3.8; truth = ("placedelay", i)
    elif case == "scale":                       # the map is 1.3× too big
        w.true = [(x / 1.3, y / 1.3) for x, y in mp]; truth = ("scale",)
    elif case == "dead":
        w.dead.add(i); truth = ("dead", i)
    elif case == "noisy-ref":                    # interference on one output (e.g. near a generator)
        w.noisy_out[i] = 1.5; truth = ("ok",)
    else:
        raise ValueError(case)
    return w, truth


def layouts(name):
    if name == "base6":
        return {"spk": ring(6, 8.0), "size": 24.0, "aud": ((0, 0), 6.0, (1, 1)), "fit": 8}
    if name == "quad-asym":
        return {"spk": [(-7, 6), (6.5, 7.5), (8, -4), (-5, -8.5)], "size": 24.0, "aud": ((0, 0), 5.5, (1, 1)), "fit": 8}
    if name == "long6":
        return {"spk": [(-3, 10), (3, 10), (-3, 0), (3, 0), (-3, -10), (3, -10)], "size": 24.0,
                "aud": ((0, 0), 9.0, (0.25, 1)), "fit": 8}
    if name == "ring8":
        return {"spk": ring(8, 9.0, 0.2), "size": 24.0, "aud": ((0, 0), 7.0, (1, 1)), "fit": 8}
    if name == "offside":                        # audience off to one side of the ring
        return {"spk": ring(6, 8.0), "size": 24.0, "aud": ((3.0, 2.0), 3.0, (1, 1)), "fit": 8}
    if name == "collinear":                      # all points close to one line
        return {"spk": ring(6, 8.0), "size": 24.0, "aud": ((0, 0), 6.0, (1, 0.04)), "fit": 8}
    raise ValueError(name)


# ----------------------------------------------------------------------------- production adapter
def prod_trials(trials):
    """trials: list of (map, fit_points, size). Runs entropymix's own fitLayout + solveRig."""
    js = []
    for mp, pts, size in trials:
        mu = size / 2
        spk = [{"bus": b + 1, "name": "S%d" % (b + 1), "x": x / mu, "y": y / mu, "trim": 0} for b, (x, y) in enumerate(mp)]
        P = []
        for m in pts:
            P.append({"at": {"x": m["at"][0] / mu, "y": m["at"][1] / mu},
                      "spk": {str(i + 1): {"ms": t, "db": lv, "pol": 1, "jit": 0.02} for i, (t, lv) in m["obs"].items()}})
        js.append({"spk": spk, "pts": P, "size": size})
    r = subprocess.run(["node", os.path.join(HERE, "prod_adapter.js"), INDEX], input=json.dumps(js),
                       capture_output=True, text=True, check=True)
    out = []
    for (mp, pts, size), res in zip(trials, json.loads(r.stdout)):
        mu = size / 2
        n = len(mp)
        if res["moved"]:
            perm = res["perm"]
            moved = [a for a in range(n) if perm[a] != a]
            call = ("swap", moved[0], moved[1]) if len(moved) == 2 else ("multi", tuple(moved))
            spk = [mp[perm[a]] for a in range(n)]
            out.append({"call": call, "spk": spk, "delay": [0.0] * n})
            continue
        if res["size"] is not None:
            out.append({"call": ("scale",), "spk": [(x * res["size"] / size, y * res["size"] / size) for x, y in mp],
                        "delay": [0.0] * n})
            continue
        calls = {c["bus"] - 1: c for c in res["calls"]}
        if not calls:
            out.append({"call": ("unsure", "no solve"), "spk": mp, "delay": [0.0] * n}); continue
        mv = [i for i, c in calls.items() if c["moveIt"]]
        lt = [i for i, c in calls.items() if c["late"]]
        if not mv and not lt:
            call = ("ok",)
        elif len(mv) == 1 and not lt:
            call = ("place", mv[0])
        elif len(lt) == 1 and not mv:
            call = ("delay", lt[0])
        elif mv == lt and len(mv) == 1:
            call = ("placedelay", mv[0])
        else:
            call = ("multi", tuple(sorted(set(mv + lt))))
        heard = set(i for m in pts for i in m["obs"])
        if len(heard) < n:                       # the page says "Not confirmed yet: measure close to X"
            call = ("unsure", "not every output heard")
        spk = [(calls[i]["x"] * mu, calls[i]["y"] * mu) if calls[i]["moveIt"] else mp[i] for i in range(n)]
        delay = [calls[i]["delay"] if calls[i]["late"] else 0.0 for i in range(n)]
        out.append({"call": call, "spk": spk, "delay": delay})
    return out


# ----------------------------------------------------------------------------- scoring
def pair_errors(w, res, checks):
    errs = []
    for m in checks:
        pr = sim.predict(res["spk"], res["delay"], m["at"])
        o = m["obs"]
        for a, b in itertools.combinations(sorted(o), 2):
            errs.append(abs((pr[a] - pr[b]) - (o[a][0] - o[b][0])))
    return errs


def verdict(call, truth):
    if call[0] in ("unsure", "refuse"):
        return "abstain"
    if call[0] == "check":                       # "check its delay setting, else move it on the map"
        return "partly" if truth[0] in ("delay", "place", "placedelay") and truth[1] == call[1] else "wrong"
    if call[0] == "dead" and truth[0] == "dead":
        return "right" if call == truth else "wrong"
    if call == truth:
        return "right"
    if truth[0] == "placedelay" and call == ("place", truth[1]):
        return "partly"                          # right speaker, the map fix comes first
    return "wrong"


def p90(v):
    s = sorted(v)
    return s[min(len(s) - 1, int(math.ceil(0.9 * len(s))) - 1)] if s else float("nan")


METHODS = {
    "map only": sim.m_map_only,
    "mean": sim.m_mean,
    "median": sim.m_median,
    "median + consistency rule": sim.m_median_consistent,
    "hypotheses": sim.m_hypotheses,
}


def run(layout_name, cases, seeds, budget, adaptive, mark_sd=0.12, seed0=0):
    L = layouts(layout_name)
    rows = []
    for case in cases:
        trials, worlds = [], []
        for seed in range(seed0, seed0 + seeds):
            w, truth = case_world(case, L, seed, mark_sd)
            rng = random.Random(1000 + seed)
            c, r, st = L["aud"]
            spots = disk_spots(rng, L["fit"], r, c, st)
            check_spots = disk_spots(rng, 4, r, c, st)
            fit = [w.measure(s) for s in spots[:budget]]
            chk = [w.measure(s) for s in check_spots]
            res_h = sim.m_hypotheses(L["spk"], fit)
            extra = 0
            if adaptive:                         # spend up to 3 extra points where the explanations disagree
                cands = disk_spots(random.Random(5000 + seed), 30, r, c, st)
                here = fit[-1]["at"]
                while res_h["call"][0] == "unsure" and "rival" in res_h and extra < 3:
                    nxt = sim.next_spot(L["spk"], fit, res_h, cands, here)
                    if nxt is None:
                        break
                    fit.append(w.measure(nxt)); extra += 1; here = nxt
                    res_h = sim.m_hypotheses(L["spk"], fit)
            worlds.append((w, truth, fit, chk, res_h, extra))
            trials.append((L["spk"], fit, L["size"]))
        prod = prod_trials(trials)
        for name in list(METHODS) + ["entropymix now"]:
            errs, tally, extras = [], {"right": 0, "partly": 0, "wrong": 0, "abstain": 0}, 0
            for t, (w, truth, fit, chk, res_h, extra) in enumerate(worlds):
                if name == "entropymix now":
                    res = prod[t]
                elif name == "hypotheses":
                    res = res_h; extras += extra
                else:
                    res = METHODS[name](L["spk"], fit)
                errs += pair_errors(w, res, chk)
                tally[verdict(res["call"], truth)] += 1
            rows.append({"layout": layout_name, "case": case, "method": name, "budget": budget,
                         "adaptive": int(adaptive and name == "hypotheses"), "extra_pts": round(extras / seeds, 2),
                         "p90_ms": round(p90(errs), 3), "n_err": len(errs), **tally})
    return rows


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("out")
    ap.add_argument("--seeds", type=int, default=20)
    ap.add_argument("--budget", type=int, default=8)
    ap.add_argument("--suite", default="base")
    ap.add_argument("--adaptive", action="store_true")
    ap.add_argument("--mark", type=float, default=0.12)
    ap.add_argument("--seed0", type=int, default=0)
    a = ap.parse_args()
    if os.path.exists(a.out):
        sys.exit("refusing to overwrite " + a.out)
    if a.suite == "base":
        plan = [("base6", ["none", "delay", "place", "crossed", "delay+bad", "place+delay"])]
    else:
        allc = ["none", "delay", "place", "crossed", "delay+bad", "place+delay", "scale", "dead", "noisy-ref"]
        plan = [(l, allc) for l in ("quad-asym", "long6", "ring8", "offside", "collinear")]
    rows = []
    for lay, cases in plan:
        rows += run(lay, cases, a.seeds, a.budget, a.adaptive, a.mark, a.seed0)
    keys = list(rows[0])
    with open(a.out, "w") as f:
        f.write(";".join(keys) + "\n")
        for r in rows:
            f.write(";".join(str(r[k]) for k in keys) + "\n")
    print(open(a.out).read())
