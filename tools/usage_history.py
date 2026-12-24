#!/usr/bin/env python3
"""Daily token use from every transcript that still exists, for the 30-day and all-time views.

  python3 tools/usage_history.py mac=/Users/me server=/backup/server/home/me > history.json
  python3 fleet.py history import history.json

Each argument is HOST=HOME, a home folder (or a copy of one). It reads Codex rollouts, Claude Code, Antigravity,
OpenClaw and pi transcripts below it. Every request counts one time, also when a forked or resumed thread, an archive
folder or a backup holds a copy of it: files are read in the order of their start time, and a request that was seen
before is skipped. Output: {"rows": [[day, host, folder, model, [6 token values + requests]]], ...}; the day is
local time. Files that end in .zst are read through the zstd program."""
import argparse, collections, datetime, glob, json, os, re, sqlite3, subprocess, sys, time, urllib.parse

LONG = (272, 200, 100)  # the same prompt sizes as probes/agent_scan.py
AGG = collections.defaultdict(lambda: [0] * 6)
SEEN = set()
FIRST = {}
STAT = collections.Counter()
_day = {}


def day_of(t):
    h = int(t // 3600)
    if h not in _day:
        _day[h] = time.strftime("%Y-%m-%d", time.localtime(h * 3600))
    return _day[h]


def ts_of(s):
    try:
        return datetime.datetime.fromisoformat(s.replace("Z", "+00:00")).timestamp()
    except Exception:
        return None


def add(src, host, cwd, model, t, unc, cr, cw, out, cw1h=0):
    size = unc + cr + cw
    for k in LONG:
        if size > k * 1000:
            model = "%s@L%d" % (model, k)
            break
    v = AGG[(day_of(t), host, cwd or "", model)]
    for i, x in enumerate((unc, cr, cw, out, 1, cw1h)):
        v[i] += x
    STAT[src + " requests"] += 1
    STAT[src + " tokens"] += size + out
    FIRST[src] = min(FIRST.get(src, t), t)


def new(*key):
    k = hash(key)
    if k in SEEN:
        STAT["copies skipped"] += 1
        return False
    SEEN.add(k)
    return True


def lines(path):
    if path.endswith(".zst"):
        p = subprocess.Popen(["zstd", "-dcq", path], stdout=subprocess.PIPE, stdin=subprocess.DEVNULL)
        yield from p.stdout
        p.wait()
    else:
        with open(path, "rb") as f:
            yield from f


def codex(host, path, src="codex"):
    cum, model, cwd = None, "unknown", ""
    for raw in lines(path):
        if b'"token_count"' in raw:
            try:
                o = json.loads(raw)
            except ValueError:
                continue
            info = (o.get("payload") or {}).get("info") or {}
            tot, last = info.get("total_token_usage") or {}, info.get("last_token_usage") or {}
            t = ts_of(o.get("timestamp") or "")
            if not t or not tot:
                continue
            f = lambda d: [d.get("input_tokens") or 0, d.get("cached_input_tokens") or 0, d.get("output_tokens") or 0]
            cur, l = f(tot), f(last)
            if cum and cur[0] >= cum[0] and cur[2] >= cum[2]:
                d = [a - b for a, b in zip(cur, cum)]
            elif last:
                d = l  # the first event of a forked thread holds the total of its parent
            else:
                d = cur
            same, cum = cum == cur, cur
            if same or d[0] + d[2] <= 0:
                continue
            # The running total identifies a request: a copy in a fork has the same one.
            if not new("cx", *cur, *l):
                continue
            c = max(0, min(d[1], d[0]))
            add(src, host, cwd, model, t, d[0] - c, c, 0, d[2])
        elif b'"turn_context"' in raw[:120] or b'"session_meta"' in raw[:120]:
            try:
                p = json.loads(raw).get("payload") or {}
            except ValueError:
                continue
            model, cwd = p.get("model") or model, p.get("cwd") or cwd


def claude(host, path):
    cwd = ""
    for raw in lines(path):
        if b'"usage"' not in raw or b'"assistant"' not in raw:
            continue
        try:
            o = json.loads(raw)
        except ValueError:
            continue
        m = o.get("message") or {}
        if not isinstance(m, dict):
            continue
        u, model = m.get("usage") or {}, m.get("model") or ""
        t = ts_of(o.get("timestamp") or o.get("_audit_timestamp") or "")
        if not u or not t or model.startswith("<"):
            continue
        cwd = o.get("cwd") or cwd
        if not new("cl", m.get("id"), o.get("requestId") if m.get("id") is None else ""):
            continue
        cw = u.get("cache_creation_input_tokens") or 0
        add("claude", host, cwd, model, t, u.get("input_tokens") or 0, u.get("cache_read_input_tokens") or 0, cw,
            u.get("output_tokens") or 0, min(cw, (u.get("cache_creation") or {}).get("ephemeral_1h_input_tokens") or 0))


def pi(host, path):
    """pi and OpenClaw sessions share one format. OpenClaw runs through the Codex harness have their own rollouts."""
    cwd, src = "", "openclaw" if "/.openclaw/" in path else "pi"
    m0 = re.search(r"/agents/([^/]+)/sessions", path)
    for raw in lines(path):
        if b'"session"' in raw[:40]:
            try:
                cwd = json.loads(raw).get("cwd") or cwd
            except ValueError:
                pass
        if b'"usage"' not in raw or b'"assistant"' not in raw:
            continue
        try:
            o = json.loads(raw)
        except ValueError:
            continue
        m = o.get("message")
        if not isinstance(m, dict) or m.get("role") != "assistant":
            continue
        u, t = m.get("usage") or {}, ts_of(o.get("timestamp") or "")
        n = [u.get(k) or 0 for k in ("input", "cacheRead", "cacheWrite", "output")]
        STAT["%s api %s" % (src, m.get("api"))] += 1
        if not t or not sum(n) or "codex-app-server" in str(m.get("api")) or m.get("provider") == "codex":
            continue
        if not new("pi", m.get("responseId") or o.get("id"), t):
            continue
        add(src, host, cwd or ("/openclaw/" + m0.group(1) if m0 else ""), m.get("responseModel") or m.get("model") or "unknown", t, n[0], n[1], n[2], n[3])


META = {}


def agy(host, path):
    step, cid = -1, path.split("/brain/")[1].split("/")[0]
    cwd = META.get(cid, "")
    for raw in lines(path):
        if b'"input_tokens"' not in raw:
            continue
        try:
            o = json.loads(raw)
        except ValueError:
            continue
        t, s = ts_of(o.get("created_at") or ""), o.get("step_index")
        if not t or not isinstance(o.get("input_tokens"), int) or (isinstance(s, int) and s <= step):
            continue
        step = s if isinstance(s, int) else step
        if not new("ag", cid, s, t):
            continue
        model = re.sub(r"-(?:minimal|low|medium|high|xhigh|max)$", "", o.get("model") or "gemini")
        add("antigravity", host, cwd, model, t, o["input_tokens"], o.get("cache_read_tokens") or 0, 0, o.get("output_tokens") or 0)


def start_of(kind, path):
    """Start time of a file, so that an original is read before its copies."""
    m = re.search(r"rollout-(d{4})-(dd)-(dd)T(dd)-(dd)-(dd)", path)
    if m:
        return "".join(m.groups())
    try:
        for raw in lines(path):
            m = re.search(rb'"(?:timestamp|created_at|_audit_timestamp)":s*"(d{4})-(dd)-(dd)T(dd):(dd):(dd)', raw)
            if m:
                return b"".join(m.groups()).decode()
    except OSError:
        pass
    return "9"


def find(home):
    for root, dirs, files in os.walk(home):
        dirs[:] = [d for d in dirs if d not in ("node_modules", ".git", ".sqlite-snapshots", "tool-results")]
        for f in files:
            p = os.path.join(root, f)
            if f.startswith("rollout-") and ".jsonl" in f:
                yield "codex", p
            elif f == "transcript.jsonl" and "/brain/" in p:
                yield "agy", p
            elif ".jsonl" not in f:
                continue
            elif "/.claude/projects/" in p or "local-agent-mode-sessions" in p:
                yield "claude", p
            elif "/.openclaw/" in p or "/.pi/" in p:
                yield "pi", p


def main():
    a = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    a.add_argument("home", nargs="+", help="HOST=HOME")
    a.add_argument("--agy-db", action="append", default=[], help="conversation_summaries.db with the folders of Antigravity threads (glob)")
    args = a.parse_args()
    for pat in args.agy_db:
        for f in glob.glob(os.path.expanduser(pat)):
            try:
                db = sqlite3.connect("file:%s?mode=ro" % urllib.parse.quote(f), uri=True, timeout=10)
                for cid, uris in db.execute("select conversation_id, workspace_uris from conversation_summaries"):
                    ws = json.loads(uris or "[]")
                    if ws and str(ws[0]).startswith("file://"):
                        META[cid] = urllib.parse.unquote(ws[0][7:])
                db.close()
            except (sqlite3.Error, ValueError) as e:
                print("agy db", f, e, file=sys.stderr)
    todo = []
    for spec in args.home:
        host, home = spec.split("=", 1)
        n = 0
        for kind, p in find(home):
            todo.append((start_of(kind, p), kind, host, p))
            n += 1
        print(host, home, n, "files", file=sys.stderr, flush=True)
    todo.sort()
    t0 = time.time()
    for i, (_, kind, host, p) in enumerate(todo):
        try:
            {"codex": codex, "claude": claude, "pi": pi, "agy": agy}[kind](host, p)
        except OSError as e:
            print("skip", p, e, file=sys.stderr)
        if i % 5000 == 0:
            print("%d / %d files, %d s" % (i, len(todo), time.time() - t0), file=sys.stderr, flush=True)
    for k in sorted(STAT):
        print("%-34s %d" % (k, STAT[k]), file=sys.stderr)
    first = {k: day_of(t) for k, t in FIRST.items()}
    print("first day", first, file=sys.stderr)
    json.dump({"v": 1, "made": int(time.time()), "first": first,
               "rows": [[*k, v] for k, v in sorted(AGG.items())]}, sys.stdout, separators=(",", ":"))


if __name__ == "__main__":
    main()
