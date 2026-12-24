#!/usr/bin/env python3
"""Fleet Control agent-usage scan. Reads Codex rollouts (~/.codex/sessions and archived_sessions), Claude Code
transcripts (~/.claude/projects) and Antigravity CLI transcripts (Gemini; ~/.gemini/antigravity-cli and the
Antigravity provider folders of T3 Code) and prints token use per session in time buckets: 5 minutes for the
last FINE seconds, then one hour (older 5-minute buckets merge into their hour, so the output stays small).
It is incremental: it keeps a byte offset per file in ~/.cache/fleet-control/scan-state.json,
so later runs read only new lines. Bucket values: [uncached_in, cache_read, cache_write, out, requests, cache_write_1h]
(cache_write_1h is the part of cache_write that went to the 1-hour cache).
A request with a large prompt is counted under "<model>@L<k>" (for example gpt-6.1-sol@L272): its whole input
(uncached + cache read + cache write) was over k thousand tokens. Some models cost more per token above such a size."""
import datetime, glob, json, os, re, sqlite3, sys, time, urllib.parse

KEEP = 8 * 86400
STEP = 300  # bucket size for recent use
FINE = 26 * 3600  # keep 5-minute buckets this long, so the 1h and 24h windows are exact
STATE = os.path.expanduser("~/.cache/fleet-control/scan-state.json")
HOME = os.path.expanduser("~")


def ts_of(s):
    try:
        return datetime.datetime.fromisoformat(s.replace("Z", "+00:00")).timestamp()
    except Exception:
        return None


def load_state():
    try:
        with open(STATE) as f:
            st = json.load(f)
        if st.get("v") == 5:
            return st
    except Exception:
        pass
    return {"v": 5, "files": {}}


def save_state(st):
    os.makedirs(os.path.dirname(STATE), exist_ok=True)
    tmp = STATE + ".tmp"
    with open(tmp, "w") as f:
        json.dump(st, f, separators=(",", ":"))
    os.replace(tmp, STATE)


LONG = (272, 200, 100)  # prompt sizes (thousand tokens) where providers start a higher price tier


def add(bk, t, model, unc, cr, cw, out, cw1h=0):
    size = unc + cr + cw
    for k in LONG:
        if size > k * 1000:
            model = "%s@L%d" % (model, k)
            break
    h = bk.setdefault(str(int(t // STEP) * STEP), {})
    v = h.setdefault(model, [0, 0, 0, 0, 0, 0])
    v[0] += unc; v[1] += cr; v[2] += cw; v[3] += out; v[4] += 1; v[5] += cw1h


def compact(bk, fine):
    """Merge 5-minute buckets older than fine into their hour bucket."""
    for k in [k for k in bk if int(k) % 3600 and int(k) < fine]:
        hour = bk.setdefault(str(int(k) // 3600 * 3600), {})
        for m, v in bk.pop(k).items():
            w = hour.setdefault(m, [0] * len(v))
            w.extend([0] * (len(v) - len(w)))
            for i, x in enumerate(v):
                w[i] += x


def text_of(content):
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        for c in content:
            if isinstance(c, dict) and c.get("type") in ("text", "input_text") and c.get("text"):
                return c["text"]
    return ""


def read_new(path, fs):
    size = os.path.getsize(path)
    off = fs.get("off", 0)
    if size < off:
        off = 0
        for k in ("cum", "bk", "seen", "step"):
            fs.pop(k, None)
    if size == off:
        return []
    with open(path, "rb") as f:
        f.seek(off)
        data = f.read(size - off)
    end = data.rfind(b"\n")
    if end < 0:
        return []
    fs["off"] = off + end + 1
    return data[:end].split(b"\n")


def scan_codex(path, fs):
    bk = fs.setdefault("bk", {})
    for raw in read_new(path, fs):
        if b'"token_count"' in raw:
            try:
                o = json.loads(raw)
            except Exception:
                continue
            info = (o.get("payload") or {}).get("info") or {}
            tot = info.get("total_token_usage") or {}
            last = info.get("last_token_usage") or {}
            t = ts_of(o.get("timestamp", ""))
            if not t or not tot:
                continue
            cum = fs.get("cum")
            cur = [tot.get("input_tokens", 0), tot.get("cached_input_tokens", 0), tot.get("output_tokens", 0)]
            if cum and cur[0] >= cum[0] and cur[2] >= cum[2]:
                d = [cur[0] - cum[0], cur[1] - cum[1], cur[2] - cum[2]]
            elif cum:
                d = [last.get("input_tokens", 0), last.get("cached_input_tokens", 0), last.get("output_tokens", 0)]
            else:
                # The first event of a forked or continued thread holds the total of its parent.
                d = [last.get("input_tokens", 0), last.get("cached_input_tokens", 0), last.get("output_tokens", 0)] if last else cur
            fs["cum"] = cur
            if d[0] + d[2] <= 0:
                continue
            cached = max(0, min(d[1], d[0]))
            add(bk, t, fs.get("model") or "unknown", d[0] - cached, cached, 0, d[2])
            fs["last"] = t
            fs.setdefault("first", t)
        elif b'"turn_context"' in raw[:120]:
            try:
                p = json.loads(raw).get("payload") or {}
            except Exception:
                continue
            if p.get("model"):
                fs["model"] = p["model"]
            if p.get("cwd"):
                fs["cwd"] = p["cwd"]
        elif b'"session_meta"' in raw[:120]:
            try:
                p = json.loads(raw).get("payload") or {}
            except Exception:
                continue
            fs["sid"] = p.get("id") or fs.get("sid")
            fs["cwd"] = p.get("cwd") or fs.get("cwd")
            fs["orig"] = p.get("originator") or ""
            src = p.get("source")
            if isinstance(src, dict):
                sub = src.get("subagent")
                if isinstance(sub, dict):
                    sp = sub.get("thread_spawn") or {}
                    fs["parent"] = sp.get("parent_thread_id") or fs.get("parent")
                    fs["role"] = sp.get("agent_nickname") or sp.get("agent_role") or "subagent"
                elif sub:
                    fs["role"] = str(sub)[:40]
        elif "title" not in fs and b'"user_message"' in raw[:200]:
            try:
                p = json.loads(raw).get("payload") or {}
            except Exception:
                continue
            if p.get("type") == "user_message":
                tx = (p.get("message") or "").strip()
                if tx and not tx.startswith(("#", "<")):
                    fs["title"] = tx.replace("\n", " ")[:120]
        elif "title" not in fs and b'"role":"user"' in raw[:300] and b'"response_item"' in raw[:120]:
            try:
                p = json.loads(raw).get("payload") or {}
            except Exception:
                continue
            tx = text_of(p.get("content")).strip()
            if tx and not tx.startswith(("#", "<")):
                fs["title"] = tx.replace("\n", " ")[:120]


def scan_claude(path, fs):
    bk = fs.setdefault("bk", {})
    seen = fs.setdefault("seen", [])
    seen_set = set(seen)
    for raw in read_new(path, fs):
        if b'"usage"' in raw and b'"assistant"' in raw:
            try:
                o = json.loads(raw)
            except Exception:
                continue
            m = o.get("message") or {}
            u = m.get("usage") or {}
            model = m.get("model") or ""
            if not u or model.startswith("<"):
                continue
            key = (m.get("id") or "") + ":" + (o.get("requestId") or "")
            if key in seen_set:
                continue
            seen_set.add(key)
            seen.append(key)
            t = ts_of(o.get("timestamp", ""))
            if not t:
                continue
            if o.get("cwd"):
                fs["cwd"] = o["cwd"]
            fs["sid"] = o.get("sessionId") or fs.get("sid")
            fs["model"] = model
            cw = u.get("cache_creation_input_tokens", 0) or 0
            cw1h = min(cw, ((u.get("cache_creation") or {}).get("ephemeral_1h_input_tokens") or 0))
            add(bk, t, model, u.get("input_tokens", 0) or 0, u.get("cache_read_input_tokens", 0) or 0,
                cw, u.get("output_tokens", 0) or 0, cw1h)
            fs["last"] = t
            fs.setdefault("first", t)
        elif b'"type":"summary"' in raw[:60]:
            try:
                fs["title"] = (json.loads(raw).get("summary") or "")[:120]
            except Exception:
                pass
        elif "title" not in fs and b'"type":"user"' in raw:
            try:
                o = json.loads(raw)
            except Exception:
                continue
            if o.get("type") == "user" and not o.get("isMeta"):
                tx = text_of((o.get("message") or {}).get("content")).strip()
                if tx and not tx.startswith("<"):
                    fs["title"] = tx.replace("\n", " ")[:120]
                if o.get("cwd"):
                    fs["cwd"] = o["cwd"]
    if len(seen) > 4000:
        del seen[:-3000]


# Antigravity CLI (agy) app-data folders: the CLI's own, and one per T3 Code Antigravity provider instance.
AGY_ROOTS = (".gemini/antigravity-cli", ".t3/userdata/providers/antigravity/*/*")
_agy_meta = {}


def agy_meta(app_dir):
    """Title, workspace and parent of each conversation, from the summaries database of one agy app-data folder."""
    if app_dir not in _agy_meta:
        out = {}
        try:
            db = sqlite3.connect("file:%s?mode=ro" % urllib.parse.quote(os.path.join(app_dir, "conversation_summaries.db")), uri=True, timeout=3)
            try:
                for cid, title, uris, parent in db.execute(
                        "select conversation_id, title, workspace_uris, parent_conversation_id from conversation_summaries"):
                    try:
                        ws = json.loads(uris or "[]")
                    except ValueError:
                        ws = []
                    cwd = urllib.parse.unquote(ws[0][7:]) if ws and str(ws[0]).startswith("file://") else ""
                    out[cid] = (title or "", cwd, parent or None)
            finally:
                db.close()
        except Exception:
            pass
        _agy_meta[app_dir] = out
    return _agy_meta[app_dir]


def scan_agy(path, fs):
    """One line per step. A model step has input_tokens (not from the cache), cache_read_tokens and output_tokens."""
    bk = fs.setdefault("bk", {})
    brain = os.path.dirname(os.path.dirname(os.path.dirname(path)))
    fs["sid"] = os.path.basename(brain)
    fs["orig"] = "T3 Code" if "/.t3/" in path else "Antigravity"
    meta = agy_meta(os.path.dirname(os.path.dirname(brain))).get(fs["sid"])
    if meta:
        fs["title"], fs["cwd"] = meta[0][:120] or fs.get("title", ""), meta[1] or fs.get("cwd", "")
        if meta[2]:
            fs["parent"], fs["role"] = meta[2], "subagent"
    for raw in read_new(path, fs):
        if b'"input_tokens"' not in raw:
            continue
        try:
            o = json.loads(raw)
        except Exception:
            continue
        t, step = ts_of(o.get("created_at") or ""), o.get("step_index")
        if not t or not isinstance(o.get("input_tokens"), int) or (isinstance(step, int) and step <= fs.get("step", -1)):
            continue
        if isinstance(step, int):
            fs["step"] = step
        # agy adds the reasoning effort to the model name (gemini-4-neon-high).
        fs["model"] = re.sub(r"-(?:minimal|low|medium|high|xhigh|max)$", "", o.get("model") or fs.get("model") or "gemini")
        add(bk, t, fs["model"], o["input_tokens"], o.get("cache_read_tokens") or 0, 0, o.get("output_tokens") or 0)
        fs["last"] = t
        fs.setdefault("first", t)


def candidates(now):
    # Account pools link the same transcripts into one folder per account, so each real file counts one time.
    out = [("agy", p) for p in sorted({os.path.realpath(p) for pat in AGY_ROOTS for p in glob.glob(
        os.path.join(HOME, pat, "brain", "*", ".system_generated", "logs", "transcript.jsonl"))})]
    # Codex homes: ~/.codex and others such as ~/.codex-work. An archived thread moves to archived_sessions.
    for home in [os.path.join(HOME, ".codex")] + sorted(glob.glob(os.path.join(HOME, ".codex-*"))):
        out.extend(("codex", p) for p in glob.glob(os.path.join(home, "archived_sessions", "*.jsonl")))
        root = os.path.join(home, "sessions")
        for y in sorted(os.listdir(root))[-2:] if os.path.isdir(root) else []:
            for dp in glob.glob(os.path.join(root, y, "*", "*")):
                try:
                    if now - os.path.getmtime(dp) <= 60 * 86400:
                        out.extend(("codex", os.path.join(dp, fn)) for fn in os.listdir(dp) if fn.endswith(".jsonl"))
                except OSError:
                    pass
    croot = os.path.join(HOME, ".claude", "projects")
    if os.path.isdir(croot):
        for p in glob.glob(os.path.join(croot, "*", "*.jsonl")) + glob.glob(os.path.join(croot, "*", "*", "subagents", "*.jsonl")):
            out.append(("claude", p))
    return out


def codex_titles(codex_dir=None):
    """Thread names that Codex saves in ~/.codex/session_index.jsonl."""
    out = {}
    try:
        with open(os.path.join(codex_dir or os.path.join(HOME, ".codex"), "session_index.jsonl"), errors="ignore") as f:
            for ln in f:
                try:
                    o = json.loads(ln)
                except ValueError:
                    continue
                if o.get("thread_name") and o.get("id"):
                    out[o["id"]] = {"title": o["thread_name"]}
    except OSError:
        pass
    return out


def t3_titles(path=None, only=None):
    """Thread names from T3 Code, by native session id. A session of a delegated or forked thread joins its root thread
    ("group"). only: a set of session ids to keep."""
    path = path or os.path.join(HOME, ".t3", "userdata", "statev2.sqlite")
    if not os.path.exists(path):
        return {}
    db = sqlite3.connect("file:%s?mode=ro" % path, uri=True, timeout=5)
    try:
        threads = {tid: (title, parent) for tid, title, parent in db.execute(
            "select thread_id, title, json_extract(payload_json,'$.lineage.parentThreadId') from orchestration_v2_projection_threads")}
        out = {}
        # The native id is in the row id for Codex and Claude. Other drivers (Antigravity) keep it only in the payload.
        for ptid, tid, nid in db.execute("select provider_thread_id, thread_id, json_extract(payload_json,'$.nativeThreadRef.nativeId') "
                                         "from orchestration_v2_projection_provider_threads"):
            if not tid or ("native-thread:" not in ptid and not nid):
                continue
            native = ptid.split("native-thread:", 1)[-1]
            if native.startswith("pending"):
                if not nid:
                    continue
                native = nid
            if only is not None and native not in only:
                continue
            root, hops = tid, 0
            while threads.get(root, (None, None))[1] and hops < 10:
                root, hops = threads[root][1], hops + 1
            out[native] = {"title": threads.get(tid, ("",))[0], "group": "t3:" + root,
                           "group_title": threads.get(root, ("",))[0], "client": "T3 Code"}
        return out
    finally:
        db.close()


def main():
    now = time.time()
    st = load_state()
    files = st["files"]
    live = set()
    for kind, path in candidates(now):
        try:
            mt = os.path.getmtime(path)
            size = os.path.getsize(path)
        except OSError:
            continue
        if now - mt > KEEP:
            continue
        live.add(path)
        fs = files.get(path)
        if fs is None:
            fs = files[path] = {"k": kind}
        if fs.get("off") == size:
            continue
        try:
            {"codex": scan_codex, "agy": scan_agy}.get(kind, scan_claude)(path, fs)
        except Exception as e:
            fs["err"] = str(e)[:200]
        if kind == "claude" and "/subagents/" in path:
            fs["parent"] = os.path.basename(os.path.dirname(os.path.dirname(path)))
            fs["role"] = "subagent"
    cutoff = int((now - KEEP) // 3600) * 3600
    fine = now - FINE
    for p in list(files):
        if p not in live:
            del files[p]
            continue
        bk = files[p].get("bk") or {}
        for h in [h for h in bk if int(h) < cutoff]:
            del bk[h]
        compact(bk, fine)
    save_state(st)
    sessions = []
    for p, fs in files.items():
        if not fs.get("bk"):
            continue
        sessions.append({"src": fs["k"], "sid": fs.get("sid") or os.path.basename(p)[:-6], "cwd": fs.get("cwd") or "",
                         "title": fs.get("title") or "", "orig": fs.get("orig") or "", "parent": fs.get("parent"),
                         "role": fs.get("role"), "model": fs.get("model"), "first": fs.get("first"), "last": fs.get("last"),
                         "bk": fs["bk"]})
    # Names of these sessions from the apps on this host, so a central server gets names from every host.
    sids = {s["sid"] for s in sessions}
    titles = {k: v for k, v in codex_titles().items() if k in sids}
    try:
        titles.update(t3_titles(only=sids))
    except Exception:
        pass
    print(json.dumps({"ok": True, "home": HOME, "ts": now, "scan_ms": int((time.time() - now) * 1000), "sessions": sessions,
                      "titles": titles},
                     separators=(",", ":")))


if __name__ == "__main__":
    main()
