"""Calibration study: tell a wrong speaker place, crossed outputs, a speaker's own delay and a
bad phone reading apart with few GPS-free points. Pure Python (no numpy), so it runs anywhere.

Model (what the phone sees): t_ij = |s_i - p_j| / c + d_i + b_j + noise
  s_i true speaker place, p_j true phone place (the user marks m_j = p_j + marking noise),
  d_i the output's own extra delay, b_j an unknown per-recording offset (removed by centring).
Everything is in metres and milliseconds. Field units (map) = metres / (size / 2).
"""
from __future__ import annotations
import math, random, itertools, json

C = 343.0                      # m/s
MS = 1000.0 / C                # ms per metre


# ----------------------------------------------------------------------------- geometry
def ring(n, r, phase=0.0):
    return [(r * math.cos(phase + 2 * math.pi * k / n), r * math.sin(phase + 2 * math.pi * k / n)) for k in range(n)]


def dist(a, b):
    return max(0.2, math.hypot(a[0] - b[0], a[1] - b[1]))


def beam_db(spk, p, aim=None, beam=90.0):
    """entropymix's beam model: 0 dB inside the beam, down to -12 dB straight behind."""
    if aim is None:
        aim = math.pi / 2 if math.hypot(*spk) < 1e-3 else math.atan2(-spk[1], -spk[0])
    dx, dy = p[0] - spk[0], p[1] - spk[1]
    if dx * dx + dy * dy < 1e-12:
        return 0.0
    half = beam * math.pi / 360
    off = abs(((math.atan2(dy, dx) - aim) % (2 * math.pi) + 3 * math.pi) % (2 * math.pi) - math.pi)
    return 0.0 if off <= half else -12.0 * min(1.0, (off - half) / max(0.3, math.pi - half))


# ----------------------------------------------------------------------------- scenarios
class World:
    """The truth behind one trial, and how to measure in it."""

    def __init__(self, map_spk, rng, mark_sd=0.12, t_sd=0.10, db_sd=2.0):
        self.map = list(map_spk)                  # what the map says
        self.true = list(map_spk)                 # where the speakers really are (by output)
        self.delay = [0.0] * len(map_spk)         # each output's own delay (ms)
        self.dead = set()                         # outputs that play nothing
        self.bad_obs = {}                         # (point index, output) -> ms added (a misread arrival)
        self.noisy_out = {}                       # output -> sd of extra timing noise (interference)
        self.rng, self.mark_sd, self.t_sd, self.db_sd = rng, mark_sd, t_sd, db_sd
        self.n_meas = 0

    def measure(self, spot):
        """The user stands at spot (marks it there). Returns the marked place and per-output readings."""
        rng = self.rng
        true_p = (spot[0] + rng.gauss(0, self.mark_sd), spot[1] + rng.gauss(0, self.mark_sd))
        b = rng.uniform(-50, 50)
        obs = {}
        for i, s in enumerate(self.true):
            if i in self.dead:
                continue
            d = dist(s, true_p)
            t = d * MS + self.delay[i] + b + rng.gauss(0, self.t_sd)
            if i in self.noisy_out:
                t += rng.gauss(0, self.noisy_out[i])
            t += self.bad_obs.get((self.n_meas, i), 0.0)
            lv = -20 * math.log10(d) + beam_db(s, true_p) + rng.gauss(0, self.db_sd)
            obs[i] = (t, lv)
        self.n_meas += 1
        return {"at": spot, "true_at": true_p, "obs": obs}

    def true_pairs(self, p):
        """True relative arrivals at a true place p (for scoring predictions)."""
        return [None if i in self.dead else dist(s, p) * MS + self.delay[i] for i, s in enumerate(self.true)]


# ----------------------------------------------------------------------------- the model and fitting
def predict(spk, delay, p):
    return [dist(s, p) * MS + d for s, d in zip(spk, delay)]


def residuals(points, spk, delay):
    """Per point, observed minus predicted, centred over the outputs heard there (b_j drops out)."""
    out = []
    for m in points:
        pr = predict(spk, delay, m["at"])
        r = [(i, m["obs"][i][0] - pr[i]) for i in m["obs"]]
        if len(r) < 2:
            continue
        mu = median([v for _, v in r])          # start from the median, then the mean of the inliers
        for _ in range(2):                      # recentre without readings far off (a misread arrival
            keep = [v for _, v in r if abs(v - mu) <= 4 * SD]   # must not drag the others with it)
            if len(keep) >= 2:
                mu = sum(keep) / len(keep)
        out.append([(i, v - mu) for i, v in r])
    return out


def rho(x, c=4.0):
    """Truncated quadratic: one wild reading costs at most c²."""
    return min(x * x, c * c)


def cost(points, spk, delay, sd):
    return sum(rho(v / sd) for pt in residuals(points, spk, delay) for _, v in pt)


def n_obs(points):
    return sum(len(m["obs"]) - 1 for m in points if len(m["obs"]) >= 2)


def solve_ls(f, x0, iters=30):
    """Small robust Gauss-Newton (numeric Jacobian, LM damping). f(x) -> residual list."""
    x = list(x0)
    lam = 1e-2

    def c_of(x):                                        # Huber while solving (keeps a gradient);
        return sum(v * v if abs(v) <= 2 else 4 * abs(v) - 4 for v in f(x))   # scoring uses rho

    cur = c_of(x)
    for _ in range(iters):
        r0 = f(x)
        w = [1.0 if abs(v) <= 2 else 2.0 / abs(v) for v in r0]     # IRLS for Huber
        J = []
        for j in range(len(x)):
            h = 1e-4
            xx = list(x); xx[j] += h
            r1 = f(xx)
            J.append([(a - b) / h for a, b in zip(r1, r0)])
        n = len(x)
        A = [[sum(w[k] * J[a][k] * J[b][k] for k in range(len(r0))) for b in range(n)] for a in range(n)]
        g = [sum(w[k] * J[a][k] * r0[k] for k in range(len(r0))) for a in range(n)]
        ok = False
        for _t in range(6):
            M = [[A[a][b] + (lam * (A[a][a] + 1e-9) if a == b else 0) for b in range(n)] for a in range(n)]
            dx = gauss(M, [-v for v in g])
            if dx is None:
                lam *= 10
                continue
            xn = [a + b for a, b in zip(x, dx)]
            cn = c_of(xn)
            if cn < cur:
                x, cur, lam, ok = xn, cn, max(1e-6, lam / 3), True
                break
            lam *= 10
        if not ok:
            break
    return x, cur


def gauss(M, b):
    n = len(b)
    A = [row[:] + [b[i]] for i, row in enumerate(M)]
    for c in range(n):
        piv = max(range(c, n), key=lambda r: abs(A[r][c]))
        if abs(A[piv][c]) < 1e-12:
            return None
        A[c], A[piv] = A[piv], A[c]
        for r in range(n):
            if r != c and A[r][c]:
                f = A[r][c] / A[c][c]
                for k in range(c, n + 1):
                    A[r][k] -= f * A[c][k]
    return [A[i][n] / A[i][i] for i in range(n)]


def flat_res(points, spk, delay, sd):
    return [v / sd for pt in residuals(points, spk, delay) for _, v in pt]


# ----------------------------------------------------------------------------- methods
# A method gets the map and the fitting points and returns
#   {"call": diagnosis, "spk": places, "delay": delays}
# diagnosis: ("ok",) ("delay", i) ("place", i) ("placedelay", i) ("swap", i, k) ("scale",)
#            ("badobs",) ("dead", i) ("unsure", reason) ("refuse", reason)

def m_map_only(mp, pts):
    return {"call": ("ok",), "spk": mp, "delay": [0.0] * len(mp)}


def _const_offsets(mp, pts, agg):
    n = len(mp)
    per = [[] for _ in range(n)]
    for pt in residuals(pts, mp, [0.0] * n):
        for i, v in pt:
            per[i].append(v)
    d = [agg(v) if v else 0.0 for v in per]
    lo = min(d)
    return [v - lo for v in d], per


def mean(v):
    return sum(v) / len(v)


def median(v):
    s = sorted(v)
    k = len(s)
    return s[k // 2] if k % 2 else 0.5 * (s[k // 2 - 1] + s[k // 2])


def _calls_from_delay(d, thr=1.0):
    late = [i for i, v in enumerate(d) if v > thr]
    if not late:
        return ("ok",)
    return ("delay", late[0]) if len(late) == 1 else ("unsure", "several late")


def m_mean(mp, pts):
    d, _ = _const_offsets(mp, pts, mean)
    return {"call": _calls_from_delay(d), "spk": mp, "delay": d}


def m_median(mp, pts):
    d, _ = _const_offsets(mp, pts, median)
    return {"call": _calls_from_delay(d), "spk": mp, "delay": d}


def m_median_consistent(mp, pts, spread_ms=1.0):
    """The brief's first rule: no constant delay fix when the offset changes with the place."""
    d, per = _const_offsets(mp, pts, median)
    base = min(range(len(d)), key=lambda i: d[i])
    keep = []
    for i, v in enumerate(per):
        mad = median([abs(x - median(v)) for x in v]) if len(v) >= 3 else 99
        keep.append(1.4826 * mad < spread_ms or d[i] <= 1.0)   # robust sd of the offset over places
    if all(keep):
        return {"call": _calls_from_delay(d), "spk": mp, "delay": d}
    bad = [i for i, k in enumerate(keep) if not k]
    return {"call": ("refuse", "offset depends on place: output %s" % bad), "spk": mp, "delay": [0.0] * len(mp)}


SD = 0.4          # ms: timing + the marking error seen as time (0.12 m ≈ 0.35 ms)


def hypotheses(mp, pts, scale=True):
    """Every simple explanation, fitted. Returns [(score, k, name, spk, delay, chi)]."""
    n = len(mp)
    nobs = max(1, n_obs(pts))
    pen = math.log(nobs) + 2.0              # BIC-like price per free number
    zero = [0.0] * n
    H = []

    def add(name, k, spk, delay):
        c = cost(pts, spk, delay, SD)
        H.append((c + k * pen, k, name, spk, delay, c))

    add(("ok",), 0, mp, zero)
    off = [[] for _ in range(n)]                # each output's offset from the map, per point (a start value)
    for pt in residuals(pts, mp, zero):
        for i, v in pt:
            off[i].append(v)
    for i in range(n):
        f = lambda x, i=i: flat_res(pts, mp, [x[0] if j == i else 0.0 for j in range(n)], SD)
        x, _ = solve_ls(f, [median(off[i]) if off[i] else 0.0])
        add(("delay", i), 1, mp, [x[0] if j == i else 0.0 for j in range(n)])
        def fp(x, i=i):
            spk = [(x[0], x[1]) if j == i else s for j, s in enumerate(mp)]
            return flat_res(pts, spk, zero, SD)
        best_x, best_c = None, None
        for dx, dy in ((0, 0), (2, 0), (-2, 0), (0, 2), (0, -2)):     # a few starts: the fit has local minima
            x, c = solve_ls(fp, [mp[i][0] + dx, mp[i][1] + dy])
            if best_c is None or c < best_c:
                best_x, best_c = x, c
        x = best_x
        spk_p = [(x[0], x[1]) if j == i else s for j, s in enumerate(mp)]
        add(("place", i), 2, spk_p, zero)
        def fpd(x, i=i):
            spk = [(x[0], x[1]) if j == i else s for j, s in enumerate(mp)]
            return flat_res(pts, spk, [x[2] if j == i else 0.0 for j in range(n)], SD)
        x, _ = solve_ls(fpd, [spk_p[i][0], spk_p[i][1], 0.0])
        x2, _ = solve_ls(fpd, [mp[i][0], mp[i][1], median(off[i]) if off[i] else 0.0])
        if cost(pts, [(x2[0], x2[1]) if j == i else s for j, s in enumerate(mp)], [x2[2] if j == i else 0.0 for j in range(n)], SD) < \
           cost(pts, [(x[0], x[1]) if j == i else s for j, s in enumerate(mp)], [x[2] if j == i else 0.0 for j in range(n)], SD):
            x = x2
        add(("placedelay", i), 3, [(x[0], x[1]) if j == i else s for j, s in enumerate(mp)],
            [x[2] if j == i else 0.0 for j in range(n)])
    for i, k in itertools.combinations(range(n), 2):
        spk = list(mp); spk[i], spk[k] = mp[k], mp[i]
        add(("swap", i, k), 0, spk, zero)
    if scale:
        f = lambda x: flat_res(pts, [(s[0] * x[0], s[1] * x[0]) for s in mp], zero, SD)
        x, _ = solve_ls(f, [1.0])
        add(("scale",), 1, [(s[0] * x[0], s[1] * x[0]) for s in mp], zero)
    # a negative delay is not an output's own delay: it means another explanation
    def plausible(h):
        if min(h[4]) < -0.6 or max(h[4]) > 20:          # an output's own delay: 0..20 ms
            return False
        return all(math.hypot(a[0] - b[0], a[1] - b[1]) <= 5.0 for a, b in zip(h[3], mp)) or h[2][0] in ("swap", "scale")
    H = [h for h in H if plausible(h)]
    H.sort(key=lambda h: h[0])
    return H


MIN_DELAY = 1.0     # ms: smaller own delays are not worth a fix (and are within the noise)
MIN_MOVE = 0.6      # m: smaller map corrections are not worth a fix


def effective(h, mp):
    """What a fitted explanation tells the user to do, after dropping fixes too small to matter."""
    name, spk, delay = h[2], h[3], h[4]
    if name[0] in ("delay", "place", "placedelay"):
        i = name[1]
        moved = math.hypot(spk[i][0] - mp[i][0], spk[i][1] - mp[i][1]) >= MIN_MOVE
        late = delay[i] >= MIN_DELAY
        if moved and late:
            return ("placedelay", i)
        if moved:
            return ("place", i)
        if late:
            return ("delay", i)
        return ("ok",)
    if name[0] == "scale":
        k = math.hypot(*spk[0]) / max(1e-9, math.hypot(*mp[0]))
        return ("scale",) if abs(math.log(k)) > math.log(1.08) else ("ok",)
    return name


def m_hypotheses(mp, pts, margin=6.0, refuse_chi=4.0):
    """Compare simple explanations; act only when one clearly wins and explains the data.
    margin: how much better (2 × log-likelihood) the winner must be than the best explanation
    that calls for a different action. refuse_chi: mean cost per observation above which even
    the best explanation doesn't fit (then no correction is proposed)."""
    n = len(mp)
    heard = set(i for m in pts for i in m["obs"])
    dead = [i for i in range(n) if i not in heard]
    if dead:
        return {"call": ("dead", dead[0]), "spk": mp, "delay": [0.0] * n}
    H = hypotheses(mp, pts)
    best = H[0]
    call = effective(best, mp)
    nobs = max(1, n_obs(pts))
    res = flat_res(pts, best[3], best[4], SD)
    wild = sum(1 for v in res if abs(v) > 8)
    note = "a reading left out" if wild == 1 else None
    if best[5] / nobs > refuse_chi:
        return {"call": ("refuse", "nothing simple explains it"), "spk": mp, "delay": [0.0] * n, "H": H[:3]}
    # one output whose readings jump around (interference, a phone mishearing it): don't fit it
    sc = scatter(pts, best[3], best[4])
    if sc:
        i, v = max(sc.items(), key=lambda kv: kv[1])
        others = sorted(x for j, x in sc.items() if j != i)
        if v > 3 * SD and v > 2.5 * (others[len(others) // 2] if others else SD):
            return {"call": ("unsure", ("scatter", i)), "spk": mp, "delay": [0.0] * n, "H": H[:3]}
    rival = next((h for h in H[1:] if action(effective(h, mp)) != action(call)), None)
    # a late output or one further away than the map says: from where people stand these sound the
    # same. One step decides it without walking: check the speaker's own delay setting first.
    if rival and rival[0] - best[0] < margin:
        a, b = effective(best, mp), effective(rival, mp)
        same = {a[0], b[0]} <= {"delay", "place", "placedelay"} and a[1] == b[1]
        if same:
            i = a[1]
            dh = next(h for h in H if effective(h, mp) in (("delay", i),) or h[2] == ("delay", i))
            return {"call": ("check", i), "spk": mp, "delay": dh[4], "H": H[:3], "rival": rival, "best": best}
    if rival and rival[0] - best[0] < margin:
        return {"call": ("unsure", (call, effective(rival, mp))), "spk": best[3], "delay": best[4], "H": H[:3],
                "rival": rival, "best": best}
    if call == ("ok",):
        return {"call": call, "spk": mp, "delay": [0.0] * n, "H": H[:3], "note": note}
    return {"call": call, "spk": best[3], "delay": best[4], "H": H[:3], "note": note}


def scatter(pts, spk, delay):
    """Robust spread (ms) of each output's residuals under a fit."""
    per = {}
    for pt in residuals(pts, spk, delay):
        for i, v in pt:
            per.setdefault(i, []).append(v)
    return {i: 1.4826 * median([abs(x - median(v)) for x in v]) for i, v in per.items() if len(v) >= 4}


def action(call):
    """What the user would be told to do first (placedelay: fix the map first, then check the delay)."""
    if call[0] == "placedelay":
        return ("place", call[1])
    return call


# ----------------------------------------------------------------------------- next point (adaptive)
def next_spot(mp, pts, res, cands, here, walk_w=0.05):
    """The candidate spot where the two leading explanations disagree most, per metre walked."""
    if "rival" not in res:
        return None
    a = (res["best"][3], res["best"][4])
    b = (res["rival"][3], res["rival"][4])
    best, bs = None, -1
    for c in cands:
        pa, pb = predict(*a, c), predict(*b, c)
        da = [x - mean(pa) for x in pa]
        db = [x - mean(pb) for x in pb]
        sep = math.sqrt(sum((x - y) ** 2 for x, y in zip(da, db)))
        s = sep / (1 + walk_w * dist(here, c))
        if s > bs:
            best, bs = c, s
    return best
