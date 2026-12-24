"""Public token counter: send anonymous totals to a small web page (see public/).

Only numbers, model names that match a known provider, and made-up project names leave this machine. The payload is
built field by field, and it is not sent when it contains a project, host, account or folder name of this setup."""
import datetime
import json
import os
import re
import string
import time
import urllib.request

from . import usage
from .models import norm

STEP = 300
FIELDS = {"v", "at", "live", "hours", "end", "step", "by", "p", "tok", "cost", "spans", "24h", "7d", "30d", "days", "models", "model_rows",
          "all", "in", "cached", "out", "req", "providers", "name", "color", "left"}


class Leak(Exception):
    pass


def aliases(cfg, history, models):
    """Real project -> public name. The biggest projects get "Project A", "Project B"...; the letters are kept in the
    data folder, so a project keeps its letter. [public.projects] gives a real name to projects that may show it."""
    path = os.path.join(cfg["data_dir"], "public-names.json")
    try:
        with open(path) as f:
            names = json.load(f)
    except (OSError, ValueError):
        names = {}
    show = cfg["public"]["projects"]
    cost = {}
    for hv in history.days.values():
        for projs in hv.values():
            for p, mv in projs.items():
                cost[p] = cost.get(p, 0) + sum(models.cost(m, v) for m, v in mv.items())
    letters = [c for c in string.ascii_uppercase if "Project " + c not in names.values()]
    for p in sorted(cost, key=lambda x: -cost[x]):
        if len(names) >= cfg["public"]["max_projects"]:
            break
        if p not in names and p not in show and p not in ("system", "other"):
            names[p] = "Project " + letters.pop(0)
    tmp = path + ".tmp"
    with open(tmp, "w") as f:
        json.dump(names, f)
    os.replace(tmp, path)
    return {**names, **show}


def payload(cfg, store, history, models, projects, left, now):
    prov_ok = cfg["providers"]

    def model(m):
        n, p = norm(m), models.provider(m)
        return (n, p) if p in prov_ok and re.fullmatch(r"(gpt|claude|gemini|grok)[a-z0-9.-]*", n) else ("other", "other")

    names = aliases(cfg, history, models)
    alias = lambda p: names.get(p, "Other")
    r2 = lambda o: {k: {"p": x["p"], "tok": x["tok"], "cost": [round(c, 2) for c in x["cost"]]} for k, x in o.items()}
    # 24 hours in 5-minute steps, for the running counter and the 24-hour chart
    end = int(now // STEP) * STEP + STEP
    n = 86400 // STEP
    live = {}
    for sc in store.scans.values():
        for s in sc.get("sessions", []):
            for t, mv in s["bk"].items():
                i = n - (end - int(t)) // STEP
                if 0 <= i < n:
                    for m, v in mv.items():
                        name, prov = model(m)
                        x = live.setdefault(name, {"p": prov, "tok": [0] * n, "cost": [0.0] * n})
                        x["tok"][i] += sum(v[:4])
                        x["cost"][i] += models.cost(m, v)
    # 7 days in hours, and the projects of both windows
    uv = usage.view(store, models, projects, {}, now)
    hours = {}
    for m, x in uv["model_series"].items():
        name, prov = model(m)
        h = hours.setdefault(name, {"p": prov, "tok": [0] * 168, "cost": [0.0] * 168})
        for i in range(168):
            h["tok"][i] += x["tok"][i]
            h["cost"][i] += x["cost"][i]
    recent = {}
    for wn in ("24h", "7d"):
        agg = {}
        for proj, pv in uv["proj_win"].get(wn, {}).items():
            for prov, x in pv.items():
                r = agg.setdefault((alias(proj), prov if prov in prov_ok else "other"), [0, 0.0])
                r[0] += x["tok"]
                r[1] += x["cost"]
        recent[wn] = [[a, prov, tok, round(c, 2)] for (a, prov), (tok, c) in agg.items()]
    # Every day by model. Projects get only a total per time span: daily numbers per project could be matched with the
    # dates of public commits, which would show the name behind a letter.
    days, mods, mrows = sorted(history.days), [], []
    first30 = (datetime.date.fromisoformat(days[-1]) - datetime.timedelta(days=29)).isoformat() if days else ""
    spans = {"30d": {}, "all": {}}
    tot = {"in": 0, "cached": 0, "out": 0, "req": 0}
    for di, d in enumerate(days):
        dm = {}
        for hv in history.days[d].values():
            for p, mv in hv.items():
                a = alias(p)
                for m, v in mv.items():
                    c, tok, mk = models.cost(m, v), sum(v[:4]), model(m)
                    for k, agg in ((mk, dm), ((a, mk[1]), spans["all"]), ((a, mk[1]), spans["30d"] if d >= first30 else {})):
                        r = agg.setdefault(k, [0, 0.0])
                        r[0] += tok
                        r[1] += c
                    tot["in"] += v[0] + v[2]
                    tot["cached"] += v[1]
                    tot["out"] += v[3]
                    tot["req"] += v[4]
        for k, (tok, c) in dm.items():
            if k not in mods:
                mods.append(k)
            mrows.append([di, mods.index(k), tok, round(c, 2)])
    for wn, agg in spans.items():
        recent[wn] = [[a, prov, tok, round(c, 2)] for (a, prov), (tok, c) in agg.items()]
    used = {p for _, p in mods}
    return {"v": 1, "at": int(now), "live": {"end": end, "step": STEP, "by": r2(live)},
            "hours": {"end": uv["hours"][-1] + 3600, "by": r2(hours)}, "spans": recent,
            "days": days, "models": mods, "model_rows": mrows, "all": tot,
            "providers": {k: {f: v[f] for f in ("name", "color")} | ({"left": round(left[k])} if left.get(k) is not None else {})
                          for k, v in prov_ok.items() if k in used}}


def strings(x):
    """Every text in the payload. Dictionary keys count too, except the field names that payload() writes."""
    if isinstance(x, str):
        yield x
    elif isinstance(x, list):
        for y in x:
            yield from strings(y)
    elif isinstance(x, dict):
        for k, y in x.items():
            if k not in FIELDS:
                yield k
            yield from strings(y)


def check(data, cfg, history):
    """Raise when a private name is in the payload: a project, host, account, or the user name."""
    text = "\n".join(strings(data)).lower()
    show = {v.lower() for v in cfg["public"]["projects"].values()}
    private = {p for hv in history.days.values() for projs in hv.values() for p in projs}
    private |= {h["name"] for h in cfg["hosts"]} | {h for hv in history.days.values() for h in hv}
    private.add(os.path.basename(os.path.expanduser("~")))
    for w in {w.lower() for w in private} - show - {"other"}:
        if len(w) > 2 and re.search(r"(?<![a-z0-9])%s(?![a-z0-9])" % re.escape(w), text):
            raise Leak("the public data contains the private name %r" % w)
    if "@" in text or "/" in text:
        raise Leak("the public data contains an address or a path")


def quota(cfg):
    """Percent of the weekly quota left per provider, from a running Fleet Control."""
    url = cfg["public"]["state_url"]
    if not url:
        return {}
    try:
        with urllib.request.urlopen(url, timeout=20) as r:
            return {k: v.get("left_now") for k, v in json.load(r)["pools"].items()}
    except (OSError, ValueError, KeyError):
        return {}


def send(cfg, data):
    with open(os.path.expanduser(cfg["public"]["token_file"])) as f:
        token = f.read().strip()
    req = urllib.request.Request(cfg["public"]["url"], json.dumps(data, separators=(",", ":")).encode(), method="POST",
                                 headers={"Authorization": "Bearer " + token, "Content-Type": "application/json", "User-Agent": "fleet-control"})
    with urllib.request.urlopen(req, timeout=30) as r:
        return r.status
