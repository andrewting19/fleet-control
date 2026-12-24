"""Model accounts: collect them from the account sources, compute pace and run-out time for each,
and pool all accounts of one provider into one chart with a 7-day projection."""
import bisect
import time

from .util import WEEK, rel, ts

PAST_STEP = 600  # seconds between graph points before now
# Projected demand: a weighted average of the pool's hourly use in which each hour counts half as much as the hour
# 24 hours later. A backtest on 4 months of request logs and 8 days of quota samples (see docs/projection.md) found
# this close to the best predictor of the next 6 hours to 7 days; the old rule (the larger of the last ~6 hours and
# the week average) predicted about 40% too much.
HALF_LIFE = 24 * 3600
RECENT = 2 * 3600  # the pace line compares the use of this many seconds with the steady rates

FIELDS = ("provider", "id", "label", "plan", "weekly_used", "weekly_reset", "short_used", "short_reset", "status",
          "status_text", "active", "resets", "credits")


def normalize(a, source):
    """Check one account from a source and convert times to epoch seconds. See docs/plugins.md for the fields."""
    if not a.get("provider") or not a.get("id"):
        raise ValueError("account needs provider and id: %r" % {k: a.get(k) for k in ("provider", "id", "label")})
    out = {k: a.get(k) for k in FIELDS}
    out["label"] = out["label"] or out["id"]
    out["status"] = out["status"] or "ok"
    out["active"] = bool(out["active"])
    for k in ("weekly_reset", "short_reset"):
        out[k] = ts(out[k])
    for k in ("weekly_used", "short_used"):
        out[k] = None if out[k] is None else float(out[k])
    if out["resets"] is not None:
        out["resets"] = [{"label": r.get("label") or "reset", "expires": ts(r.get("expires")), "weekly": r.get("weekly", True),
                          "usable": r.get("usable", True)} for r in out["resets"]]
    out["source"] = source
    return out


def collect(store, sources, refresh):
    accounts, issues = [], []
    for name, src in sources:
        try:
            res = src.collect(refresh)
            accounts += [normalize(a, name) for a in res.get("accounts", [])]
            issues += res.get("issues", [])
            store.set_error("accounts:" + name, None)
        except Exception as e:
            store.set_error("accounts:" + name, e)
            with store.lock:
                accounts += [a for a in store.accounts if a["source"] == name]
                issues += [i for i in store.source_issues if i.get("source") == name]
            continue
    now = time.time()
    with store.lock:
        store.accounts = accounts
        store.source_issues = issues
        store.updated["accounts"] = now
        for a in accounts:
            if a["weekly_used"] is not None:
                store.acct_hist.append([int(now), a["provider"], a["id"], a["weekly_used"], a["weekly_reset"]])
        store.acct_hist = [x for x in store.acct_hist if x[0] > now - 8 * 86400]
    store.save_history()


def view(store, now):
    out = []
    for a in store.accounts:
        v = dict(a)
        if a["weekly_used"] is None or not a["weekly_reset"]:
            # No quota report now (signed out, or the provider gave no data). Use the last known sample, so that the
            # account stays in the pool graph. Each reset that has passed since then puts the use back to 0.
            last = max((x for x in store.acct_hist if x[2] == a["id"] and x[3] is not None and x[4]),
                       key=lambda x: x[0], default=None)
            if last:
                used, reset = last[3], last[4]
                while reset <= now:
                    used, reset = 0, reset + WEEK
                v.update(weekly_used=used, weekly_reset=reset, quota_stale=int(last[0]))
                a = v
        used, reset = a["weekly_used"], a["weekly_reset"]
        if used is not None and reset:
            # The run-out time comes from the pool projection (pools), so it agrees with the dotted line.
            v["eta"] = now if used >= 100 else None
            v["runs_out_before_reset"] = False
            v["past"] = _past(store.acct_hist, a, now)
        out.append(v)
    return out


def plan_steps(changes, accounts, providers, now):
    """Plan changes per account from [[plan_changes]] in the config: {id: [(time, weight before, weight after, plan)]}.
    An entry matches an account by id or label (case is ignored). A future change that the provider already shows
    (the account has the new plan now) is skipped. The weight before a past change comes from "from"."""
    out = {}
    for c in changes or ():
        key = str(c["account"]).lower()
        for a in accounts:
            if key not in (str(a["id"]).lower(), str(a.get("label") or "").lower()):
                continue
            if c.get("provider") and c["provider"] != a["provider"]:
                continue
            pw = providers.get(a["provider"], {}).get("plan_weights") or {}
            w = lambda p: float(pw.get((p or "").lower(), 1))
            if c["t"] > now:
                if (a.get("plan") or "").lower() == str(c["plan"]).lower():
                    continue
                out.setdefault(a["id"], []).append((c["t"], w(a.get("plan")), w(c["plan"]), c["plan"]))
            else:
                out.setdefault(a["id"], []).append((c["t"], w(c.get("from") or a.get("plan")), w(c["plan"]), c["plan"]))
    for v in out.values():
        v.sort()
    return out


def _wat(W, steps):
    """Weight of an account at a time, from its weight now and its plan changes."""
    def f(i, t):
        st = steps.get(i)
        if not st:
            return W[i]
        w = st[0][1]
        for t1, _, after, _ in st:
            if t >= t1:
                w = after
        return w
    return f


def _hourly(hist, ids, W, wat=None):
    """Pool use per hour ago (plan units), keyed by full hours before now, and the time of the first sample.
    Use of one account is the change of its weekly %; after a reset, the % that it shows. wat(id, time) gives the
    weight at a time when an account changed plans."""
    by = {}
    for t, _, i, u, r in hist:
        if i in ids and u is not None and r:
            by.setdefault(i, []).append((t, u, r))
    first = min((xs[0][0] for xs in by.values() if xs), default=None)
    acct = {}
    for i, xs in by.items():
        xs.sort()
        for (_, ua, ra), (tb, ub, rb) in zip(xs, xs[1:]):
            # Net change, so a % that goes down a little (some providers count a rolling window) cancels the rises.
            # A new reset time or a large drop is a reset: the use after it is the % shown.
            d = ub - ua if abs(rb - ra) < 3600 and ub >= ua - 10 else ub
            if d:
                acct[(i, tb)] = acct.get((i, tb), 0.0) + (wat(i, tb) if wat else W[i]) * d / 100
    return acct, first


def _bucket(acct, now):
    hourly, per = {}, {}
    for (i, tb), d in acct.items():
        k = int((now - tb) // 3600)
        per[(i, k)] = per.get((i, k), 0.0) + d
    for (i, k), d in per.items():
        hourly[k] = hourly.get(k, 0.0) + max(0.0, d)  # an account's net fall in one hour is not negative use
    return hourly


def demand(hist, ids, W, now, wat=None):
    """Pool use per hour (plan units) to project: a weighted average of the hourly use in the history, newest
    hours first (HALF_LIFE). None if the history covers less than 12 hours."""
    acct, first = _hourly(hist, ids, W, wat)
    if first is None or now - first < 12 * 3600:
        return None
    hourly = _bucket(acct, now)
    hours = int((now - first) // 3600)  # full hours only: the oldest, partial hour would count as low use
    num = den = 0.0
    for k in range(hours):
        w = 0.5 ** (k * 3600 / HALF_LIFE)
        num += w * hourly.get(k, 0.0)
        den += w
    return max(0.0, num / den)


def recent(hist, ids, W, now, span=RECENT, wat=None):
    """Pool use per hour (plan units) over the last span seconds. None if the history is shorter than span."""
    acct, first = _hourly(hist, ids, W, wat)
    if first is None or now - first < span:
        return None
    per = {}
    for (i, tb), d in acct.items():
        if now - tb < span:
            per[i] = per.get(i, 0.0) + d
    return sum(max(0.0, d) for d in per.values()) * 3600 / span


def _due(e, nxt, cw, chg):
    """When the quota of an account stops being usable: its reset, or an earlier downgrade (the part of the quota
    above the new plan is lost then)."""
    return min([nxt[e]] + [t for t, i, after in chg if i == e and after < cw[e]])


def _apply_changes(chg, t, left, cw):
    """Apply the plan changes up to time t: the account keeps the same fraction of its quota, at the new size.
    Returns the applied changes as (time, id, units lost) and the changes still to come."""
    done = [(t1, i, left[i] * (1 - after / cw[i])) for t1, i, after in chg if t1 <= t]
    for t1, i, after in chg:
        if t1 <= t:
            left[i] *= after / cw[i]
            cw[i] = after
    return done, [c for c in chg if c[0] > t]


def _steady(acc, W, usable, now, rate, hours=168, chg=()):
    """Drain the pool at a constant rate (plan units per hour), reset-first, for hours.
    Returns (ran_dry, unused units lost at resets and downgrades). chg: future plan changes (time, id, new weight)."""
    left = {a["id"]: W[a["id"]] * (100 - min(100, a["weekly_used"])) / 100 for a in acc}
    nxt = {a["id"]: a["weekly_reset"] for a in acc}
    cw, chg = dict(W), sorted(chg)
    h0 = int(now // 3600) * 3600
    prev, lost, dry = now, 0.0, False
    for i in range(1, hours + 1):
        t = h0 + 3600 * i
        need = rate * (t - prev) / 3600
        for e in sorted(usable, key=lambda e: _due(e, nxt, cw, chg)):
            take = min(left[e], need)
            left[e] -= take
            need -= take
        if need > 1e-6:
            dry = True
        done, chg = _apply_changes(chg, t, left, cw)
        lost += sum(x[2] for x in done if x[1] in usable)
        for e in left:
            while nxt[e] <= t:
                if e in usable:
                    lost += left[e]
                left[e] = cw[e]
                nxt[e] += WEEK
        prev = t
    return dry, lost


def pace(acc, W, usable, now, tot, chg=()):
    """Steady rates, in % of the pool per day: "max" is the highest rate that does not run the pool dry in the
    next 7 days; "min" is the lowest rate that leaves no more than 1% of the pool unused at the resets."""
    if not usable:
        return None
    top = 2 * tot  # 200% of the pool per hour: more than any pool can supply
    lo, hi = 0.0, top
    for _ in range(40):
        m = (lo + hi) / 2
        lo, hi = (lo, m) if _steady(acc, W, usable, now, m, chg=chg)[0] else (m, hi)
    mx = lo
    lo, hi = 0.0, top
    for _ in range(40):
        m = (lo + hi) / 2
        lo, hi = (lo, m) if _steady(acc, W, usable, now, m, chg=chg)[1] <= 0.01 * tot else (m, hi)
    mn = hi
    day = lambda r: round(100 * r * 24 / tot, 1)
    return {"max": day(mx), "min": day(mn)}


def _past(hist, a, now):
    """Weekly % used over the last 7 days. Inserts the drop to 0 at each reset."""
    lo = now - WEEK
    pts = sorted((x for x in hist if x[2] == a["id"] and x[3] is not None and x[4] and x[0] >= lo), key=lambda x: x[0])
    groups = []
    for x in pts:
        if groups and abs(groups[-1][0] - x[4]) < 3600:
            groups[-1][1].append([x[0], x[3]])
        else:
            groups.append([x[4], [[x[0], x[3]]]])
    if not groups or abs(groups[-1][0] - a["weekly_reset"]) >= 3600:
        groups.append([a["weekly_reset"], []])
    groups[-1][1].append([now, a["weekly_used"]])
    past = []
    for i, (r, gp) in enumerate(groups):
        start = r - WEEK
        # Before the first real sample of a week, assume use started at 0 at the week start. Keep this point even
        # when the week started before the window, so the line still reaches the left edge.
        if gp[0][0] > start:
            gp.insert(0, [start, 0])
        if past and gp[0][0] > past[-1][0]:
            past.append([gp[0][0], past[-1][1]])
        past.extend(gp)
        if i + 1 < len(groups) and r < groups[i + 1][1][0][0]:
            past.append([r, past[-1][1]])
    first = next((k for k, (t, _) in enumerate(past) if t >= lo), len(past))
    return [[int(t), round(u, 1)] for t, u in past[max(0, first - 1):]]


def interp(pts, t):
    if not pts or t < pts[0][0] or t > pts[-1][0]:
        return None
    j = max(1, bisect.bisect_left(pts, t, key=lambda p: p[0]))
    if j >= len(pts):
        return pts[-1][1]
    a, b = pts[j - 1], pts[j]
    return b[1] if b[0] == a[0] else a[1] + (b[1] - a[1]) * (t - a[0]) / (b[0] - a[0])


def pools(accounts, providers, now, hist=(), changes=()):
    """One pool per provider. Values are % of the whole pool left. Each account is a band sized by its plan weight.
    Projection: the pool drains at its projected demand (see demand), from the account with the closest reset
    first, as a router that burns the soonest-resetting quota first. A signed-out account or one without quota data
    is not drained. A reset puts back that account's share. Sets each account's run-out time ("eta") from the same
    projection.
    changes: [[plan_changes]] from the config. Each point uses the plan weights at its time, so 100% is the size of
    the pool at that time. A downgrade keeps the account's fraction left at the new, smaller size; an account with a
    downgrade before its reset is drained first, because the quota above the new plan is lost at the downgrade."""
    out = {}
    for prov, meta in providers.items():
        acc = [a for a in accounts if a["provider"] == prov and a.get("weekly_used") is not None and a.get("weekly_reset")]
        if not acc:
            continue
        pw = meta.get("plan_weights") or {}
        W = {a["id"]: float(pw.get((a.get("plan") or "").lower(), 1)) for a in acc}
        tot = sum(W.values())
        steps = plan_steps(changes, acc, {prov: meta}, now)
        wat = _wat(W, steps)
        tat = lambda t: sum(wat(e, t) for e in W)
        chg = sorted((t1, e, after) for e, st in steps.items() for t1, _, after, _ in st if t1 > now)
        h0 = int(now // 3600) * 3600
        # The past uses a 10-minute grid up to now, so a fast drain or a manual reset inside one hour shows on the graph.
        s0 = int(now // PAST_STEP) * PAST_STEP
        times = [t for t in (s0 - PAST_STEP * i for i in range(WEEK // PAST_STEP, -1, -1)) if t < now] + [int(now)]
        ni = len(times) - 1
        bands = {a["id"]: [] for a in acc}
        # An account joins the pool at its first data point (for example a plan bought today). Before that the pool is
        # the accounts that have data, so a new account does not hide the history of the others.
        for t in times:
            us = {a["id"]: interp(a.get("past"), t) for a in acc}
            tt = sum(wat(e, t) for e, u in us.items() if u is not None)
            for e, u in us.items():
                bands[e].append(None if u is None else round(wat(e, t) * (100 - min(100, u)) / tt, 2))
        dem = demand(hist, set(W), W, now, wat)
        if dem is None:  # little history: this week's average
            dem = 0.0
            for a in acc:
                el = (now - (a["weekly_reset"] - WEEK)) / 3600
                if el > 12:
                    dem += W[a["id"]] * min(100, a["weekly_used"]) / el / 100
        usable = {a["id"] for a in acc if a.get("status") != "signed_out" and not a.get("quota_stale")}
        byid = {a["id"]: a for a in acc}
        left = {a["id"]: W[a["id"]] * (100 - min(100, a["weekly_used"])) / 100 for a in acc}
        nxt = {a["id"]: a["weekly_reset"] for a in acc}
        for e, st in steps.items():
            fut = [x for x in st if x[0] > now]
            if fut:
                byid[e]["plan_change"] = {"at": int(fut[0][0]), "plan": fut[0][3], "before_reset": fut[0][0] < byid[e]["weekly_reset"]}
        cw, pend = dict(W), list(chg)
        resets, changed, prev = [], [], now
        for i in range(1, 169):
            t = h0 + 3600 * i
            need = dem * (t - prev) / 3600
            for e in sorted(usable, key=lambda e: _due(e, nxt, cw, pend)):
                take = min(left[e], need)
                left[e] -= take
                need -= take
                if left[e] <= 1e-9 and take > 0 and byid[e].get("eta") is None and t < byid[e]["weekly_reset"]:
                    # Ran out in this hour: interpolate inside the hour.
                    byid[e]["eta"] = int(t - need / dem * 3600) if dem else t
                    byid[e]["runs_out_before_reset"] = True
            done, pend = _apply_changes(pend, t, left, cw)
            changed += [[int(t1), e, round(100 * lost / tat(t1), 1)] for t1, e, lost in done]
            for e in left:
                while nxt[e] <= t:
                    resets.append([int(nxt[e]), e, round(100 * cw[e] / tat(nxt[e]), 1)])
                    left[e] = cw[e]
                    nxt[e] += WEEK
            times.append(t)
            tt = tat(t)
            for e in left:
                bands[e].append(round(100 * left[e] / tt, 2))
            prev = t
        total = []
        for k in range(len(times)):
            vs = [bands[e][k] for e in bands if bands[e][k] is not None]
            total.append(round(sum(vs), 2) if vs else None)
        dry, start = [], None
        for k in range(ni, len(times)):
            if total[k] is not None and total[k] < 0.5:
                start = start or times[k]
            elif start:
                dry.append([start, times[k]])
                start = None
        if start:
            dry.append([start, None])
        rec = recent(hist, set(W), W, now, wat=wat)
        out[prov] = {"times": times, "now_idx": ni, "bands": bands, "total": total, "weights": W, "units": tot,
                     "demand_pct_day": round(100 * dem * 24 / tot, 1),
                     "recent_pct_day": None if rec is None else round(100 * rec * 24 / tot, 1),
                     "pace": pace(acc, W, usable, now, tot, chg), "resets": resets, "dry": dry, "left_now": total[ni],
                     # Plan changes: [time, id, weight before, weight after, plan], so the page can size each band at a time.
                     "plan_steps": [[int(t1), e, b, a, p] for e, st in steps.items() for t1, b, a, p in st],
                     "downgrades": changed}
    return out


def issues(accounts, providers, source_issues, now, add, pools=None):
    for a in accounts:
        name = "%s %s" % (providers.get(a["provider"], {}).get("name", a["provider"]), a["label"])
        if a["status"] == "signed_out":
            add("crit", "account", "%s is signed out%s" % (name, ": " + a["status_text"] if a.get("status_text") else ""))
        elif a["status"] == "error":
            add("warn", "account", "%s: %s" % (name, a.get("status_text") or "error"))
        elif a["status"] == "no_quota":
            add("warn", "account", "%s: quota read failed" % name)
        if a.get("weekly_used") is not None and a["weekly_used"] >= 100:
            add("info", "account", "%s is at its weekly limit" % name)
        elif a.get("runs_out_before_reset") and a.get("eta"):
            # With reset-first routing, one account running out before its reset is the plan. The pool warning below
            # is the one that matters.
            add("info", "account", "%s will run out %s, before its reset %s" % (name, rel(a["eta"] - now), rel(a["weekly_reset"] - now)))
        for r in a.get("resets") or []:
            if r.get("expires") and 0 < r["expires"] - now < 3 * 86400:
                add("info", "account", "%s: a reset expires %s" % (name, rel(r["expires"] - now)))
        pc = a.get("plan_change")
        if pc:
            plan = pc["plan"].replace("_", " ")
            if pc["before_reset"]:
                # The last week before a downgrade: what is not used by then is lost.
                left = 100 - min(100, a.get("weekly_used") or 0)
                lvl = "warn" if left >= 20 and pc["at"] - now < 3 * 86400 else "info"
                add(lvl, "account", "%s moves to %s %s, before its weekly reset. Use its %d%% left first; the part above %s is lost then"
                    % (name, plan, rel(pc["at"] - now), left, plan))
            elif pc["at"] - now < 14 * 86400:
                add("info", "account", "%s moves to %s %s" % (name, plan, rel(pc["at"] - now)))
    for prov, P in (pools or {}).items():
        if P.get("dry"):
            start, end = P["dry"][0]
            lvl = "warn" if start - now < 2 * 86400 else "info"
            add(lvl, "account", "%s pool will be empty %s%s, at the current pace" % (
                providers.get(prov, {}).get("name", prov), rel(start - now), ", until a reset " + rel(end - now) if end else ""))
    for i in source_issues:
        add(i.get("level", "warn"), i.get("area", "account"), i["text"], i.get("who"), i.get("fix"))
