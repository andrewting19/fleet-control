"""Replay an account history through the projection and report the error of the projected pool "% left".
Usage: python3 tools/backtest_projection.py data/account-history.json [old_accounts.py]
The optional second file is an older fleetctl/accounts.py (for example from git show) to compare with."""
import sys, os, json, bisect, collections, importlib.util
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
from fleetctl import accounts as new
old = None
if len(sys.argv) > 2:
    src = open(sys.argv[2]).read().replace("from .util", "from fleetctl.util")
    spec = importlib.util.spec_from_loader("old_accounts", loader=None); old = importlib.util.module_from_spec(spec)
    exec(compile(src, sys.argv[2], "exec"), old.__dict__)
from fleetctl.config import PROVIDERS
hist = json.load(open(sys.argv[1]))
hist = [x for x in hist if x[3] is not None and x[4]]
hist.sort()
T = [x[0] for x in hist]
ids = sorted({(x[1], x[2]) for x in hist})
# Plan of each account id, for the pool weights (the history has no plans). Edit for your accounts.
plans = {'__main__': 'promax'}
WEEK = 7 * 86400
def state(t):
    j = bisect.bisect_right(T, t)
    h = hist[max(0, j - 8 * 24 * 30 * 8):j]
    last = {}
    for x in h: last[(x[1], x[2])] = x
    accs = []
    for (p, i), x in last.items():
        if t - x[0] > 3 * 3600: continue
        u, r = x[3], x[4]
        while r <= t: u, r = 0, r + WEEK
        accs.append({'provider': p, 'id': i, 'label': i, 'plan': plans.get(i, 'max_20x' if p == 'anthropic' else 'plus'),
                     'weekly_used': u, 'weekly_reset': r, 'status': 'ok', 'active': False, 'resets': None, 'credits': None,
                     'short_used': None, 'short_reset': None, 'status_text': None, 'source': 's'})
    return h, accs
def left_at(t, p):
    _, accs = state(t)
    acc = [a for a in accs if a['provider'] == p]
    pw = PROVIDERS[p]['plan_weights']
    W = {a['id']: float(pw.get(a['plan'], 1)) for a in acc}
    tot = sum(W.values())
    if len(acc) < len([1 for q, i in ids if q == p]): return None
    return sum(W[a['id']] * (100 - min(100, a['weekly_used'])) / tot for a in acc)
def manual(p, t0, t1):
    # an account's use falls with no natural reset in between, or its reset time jumps while the old one is ahead
    by = collections.defaultdict(list)
    for x in hist:
        if x[1] == p and t0 <= x[0] <= t1: by[x[2]].append(x)
    for xs in by.values():
        for a, b in zip(xs, xs[1:]):
            if b[3] < a[3] - 3 and not (a[4] <= b[0] + 600): return True
    return False
def proj(mod, t, p, H):
    h, accs = state(t)
    class St: pass
    St.accounts = accs; St.acct_hist = h
    av = mod.view(St, t)
    prov = {p: PROVIDERS[p]}
    pl = mod.pools(av, prov, t, h) if mod is new else mod.pools(av, prov, t)
    if p not in pl: return None
    P = pl[p]; ts = P['times']; k = min(range(len(ts)), key=lambda k: abs(ts[k] - (t + H * 3600)))
    return P['total'][k]
t0, t1 = T[0] + 36 * 3600, T[-1]
for p in ('openai', 'anthropic', 'google'):
    for H in (6, 24, 72):
        eo = []; en = []; bo = []; bn = []
        t = t0
        while t + H * 3600 <= t1:
            act = left_at(t + H * 3600, p)
            if act is not None and not manual(p, t, t + H * 3600):
                a, b = (proj(old, t, p, H) if old else 0), proj(new, t, p, H)
                if a is not None and b is not None:
                    eo.append(abs(a - act)); en.append(abs(b - act)); bo.append(a - act); bn.append(b - act)
            t += 3 * 3600
        if eo:
            o = '  old: mean error %5.1f pts (bias %+5.1f)' % (sum(eo)/len(eo), sum(bo)/len(bo)) if old else ''
            print('%-9s H=%2dh n=%3d%s  current: mean error %5.1f pts (bias %+5.1f)' % (p, H, len(eo), o, sum(en)/len(en), sum(bn)/len(bn)))
