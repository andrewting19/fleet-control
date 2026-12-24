"""Daily token use, kept for good (data/usage-daily.json), for the 30-day and all-time views.
The agent scans cover 8 days; each build writes their full days here. "fleet.py history import" adds older days
from tools/usage_history.py. Token counts are stored, not dollars, so a price change also applies to the past."""
import json
import os
import time

from .models import norm


def day_start(t):
    x = time.localtime(t)
    return int(time.mktime((x.tm_year, x.tm_mon, x.tm_mday, 0, 0, 0, 0, 0, -1)))


def _size(projs):
    return sum(sum(v[:4]) for mv in projs.values() for v in mv.values())


class History:
    def __init__(self, data_dir):
        self.path = os.path.join(data_dir, "usage-daily.json")
        self.days = {}   # "2026-12-24" -> host -> project -> model -> [6 values, as in agent_scan]
        self.saved = 0
        self.version = 0
        try:
            with open(self.path) as f:
                self.days = json.load(f)["days"]
        except (OSError, ValueError, KeyError):
            pass

    def save(self):
        tmp = "%s.%d.tmp" % (self.path, os.getpid())
        with open(tmp, "w") as f:
            json.dump({"v": 1, "days": self.days}, f, separators=(",", ":"))
        os.replace(tmp, self.path)
        self.saved = time.time()

    def update(self, scans, projects, now):
        """Write today and the 7 days before it from the scans. A day only grows: a transcript that is deleted later
        does not take its use away."""
        first = day_start(day_start(now) - 6.5 * 86400)
        new = {}
        names = {}
        for host, sc in scans.items():
            for s in sc.get("sessions", []):
                proj = projects(s.get("cwd"))[0]
                for h, mv in s["bk"].items():
                    h = int(h)
                    if h < first:
                        continue
                    k = h // 3600
                    if k not in names:
                        names[k] = time.strftime("%Y-%m-%d", time.localtime(h))
                    pm = new.setdefault(names[k], {}).setdefault(host, {}).setdefault(proj, {})
                    for m, v in mv.items():
                        w = pm.setdefault(m, [0] * 6)
                        for i, x in enumerate(v):
                            w[i] += x
        changed = False
        for d, hv in new.items():
            for host, projs in hv.items():
                old = self.days.get(d, {}).get(host)
                if old != projs and (old is None or _size(projs) >= _size(old)):
                    self.days.setdefault(d, {})[host] = projs
                    changed = True
        if changed:
            self.version += 1
            if now - self.saved > 300:
                self.save()

    def load_rows(self, rows, projects, before):
        """Rows of tools/usage_history.py. They replace every day before the given day ("2026-12-17")."""
        new = {}
        for d, host, cwd, model, v in rows:
            if d < before:
                w = new.setdefault(d, {}).setdefault(host, {}).setdefault(projects(cwd)[0], {}).setdefault(model, [0] * 6)
                for i, x in enumerate(v):
                    w[i] += x
        self.days = {**{d: v for d, v in self.days.items() if d >= before}, **new}
        self.version += 1
        self.save()
        return len(new)

    def view(self, models):
        """Compact table for the page: rows of [day, project, model, cost, tokens, uncached, cache read, cache write,
        output, requests], where day, project and model are positions in the lists."""
        days, projs, mods, rows = sorted(self.days), {}, {}, []
        prov = []
        for di, d in enumerate(days):
            agg = {}
            for hv in self.days[d].values():
                for p, mv in hv.items():
                    for m, v in mv.items():
                        n = norm(m)
                        if n not in mods:
                            mods[n] = len(mods)
                            prov.append(models.provider(m))
                        r = agg.setdefault((projs.setdefault(p, len(projs)), mods[n]), [0.0, 0, 0, 0, 0, 0, 0])
                        r[0] += models.cost(m, v)
                        r[1] += sum(v[:4])
                        for i in range(5):
                            r[2 + i] += v[i]
            rows.extend([di, p, m, round(r[0], 4), *r[1:]] for (p, m), r in agg.items())
        ts = [int(time.mktime(time.strptime(d, "%Y-%m-%d"))) for d in days]
        return {"days": ts, "projects": list(projs), "models": list(mods), "provs": prov, "rows": rows}
