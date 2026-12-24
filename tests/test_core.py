"""Run: python3 -m unittest discover tests"""
import base64
import json
import os
import sys
import tempfile
import time
import types
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "probes"))

from fleetctl import accounts, config, hosts  # noqa: E402
from fleetctl.app import App  # noqa: E402
from fleetctl.hosts import thrash_level  # noqa: E402
from fleetctl.projects import Projects  # noqa: E402
from fleetctl.sources.codex import CodexSource  # noqa: E402
from fleetctl.sources.command import CommandSource  # noqa: E402
from fleetctl.sources.opencodex import OpencodexSource  # noqa: E402
from fleetctl.util import WEEK  # noqa: E402


def write_config(text):
    f = tempfile.NamedTemporaryFile("w", suffix=".toml", delete=False)
    f.write(text)
    f.close()
    return f.name


class ConfigTest(unittest.TestCase):
    def test_defaults_without_file(self):
        cfg = config.load("/nonexistent/config.toml")
        self.assertEqual(cfg["hosts"][0]["name"], "local")
        self.assertIn("openai", cfg["providers"])

    def test_bad_host(self):
        with self.assertRaises(config.ConfigError):
            config.load(write_config('[[hosts]]\nname = "x"\n'))

    def test_duplicate_host(self):
        with self.assertRaises(config.ConfigError):
            config.load(write_config('[[hosts]]\nname = "a"\nlocal = true\n[[hosts]]\nname = "a"\nssh = "a"\n'))

    def test_provider_override_merges(self):
        cfg = config.load(write_config('[providers.openai]\nname = "OpenAI"\n[providers.mistral]\ncolor = "#ff7000"\n'))
        self.assertEqual(cfg["providers"]["openai"]["name"], "OpenAI")
        self.assertEqual(cfg["providers"]["openai"]["color"], "#10a37f")
        self.assertEqual(cfg["providers"]["mistral"]["match"], ["mistral"])


class ProjectsTest(unittest.TestCase):
    def setUp(self):
        cfg = config.load("/nonexistent")
        self.p = Projects([{"match": r"/work/(?P<p>[^/]+)/(?P<s>[^/]+)"}, {"match": "train.py", "project": "ml", "cmd": True}] + cfg["projects"])

    def test_rules(self):
        self.assertEqual(self.p("/home/u/work/api/auth"), ("api", "auth"))
        self.assertEqual(self.p("/Users/me/code/web-app/src"), ("web-app", ""))
        self.assertEqual(self.p("/Users/me/.codex/worktrees/1a2b/web-app"), ("web-app", ""))
        self.assertEqual(self.p("/usr/lib"), ("system", ""))
        self.assertEqual(self.p("/", "python train.py"), ("ml", ""))
        self.assertEqual(self.p(""), ("system", ""))


class ThrashTest(unittest.TestCase):
    def test_levels(self):
        self.assertEqual(thrash_level("linux", 50, 0.0, {"some": 0.1, "full": 0}), "ok")
        self.assertEqual(thrash_level("linux", 5, 5.0, {"some": 24, "full": 1}), "warn")
        self.assertEqual(thrash_level("linux", 5, 5.0, {"some": 45, "full": 12}), "crit")
        self.assertEqual(thrash_level("macos", 20, 3.0), "warn")
        self.assertEqual(thrash_level("macos", 20, 0.1), "ok")
        self.assertEqual(thrash_level("windows", 40, 50.0), "ok")  # page reads with free memory are normal
        self.assertEqual(thrash_level("windows", 4, 30.0), "crit")


class ReachableTest(unittest.TestCase):
    def test_sleep_of_this_machine_does_not_count(self):
        host = {"cores": 4, "load": [1, 1, 1], "mem_total": 100, "mem_avail": 50, "os": "Linux"}
        now, mono = time.time(), time.monotonic()
        cfg = {"thresholds": config.DEFAULTS["thresholds"], "hosts": [{"name": "a", "ssh": "a"}]}
        for awake_age, want in ((10, True), (400, False)):  # the last reading is 2 h old by the wall clock in both cases
            st = types.SimpleNamespace(hosts={"a": dict(host, at=now - 7200, mono=mono - awake_age)}, tailscale={}, load_hist={})
            self.assertEqual(hosts.view(cfg, st, lambda *a: ("p", ""), now)[0]["reachable"], want)


class AccountsTest(unittest.TestCase):
    def test_normalize(self):
        a = accounts.normalize({"provider": "openai", "id": "x", "weekly_used": "40", "weekly_reset": "2030-01-01T00:00:00Z",
                                "resets": [{"expires": 1893456000000}]}, "src")
        self.assertEqual(a["label"], "x")
        self.assertEqual(a["weekly_used"], 40.0)
        self.assertEqual(a["weekly_reset"], 1893456000.0)
        self.assertEqual(a["resets"][0]["expires"], 1893456000.0)
        with self.assertRaises(ValueError):
            accounts.normalize({"provider": "openai"}, "src")

    def test_pool_drains_closest_reset_first(self):
        now = 1_800_000_000
        prov = {"openai": {"plan_weights": {"plus": 1, "pro": 5}}}
        soon = {"provider": "openai", "id": "soon", "plan": "plus", "weekly_used": 50, "weekly_reset": now + 10 * 3600, "rate": 1.0,
                "past": [[now - 3600, 49], [now, 50]]}
        late = {"provider": "openai", "id": "late", "plan": "pro", "weekly_used": 0, "weekly_reset": now + 6 * 86400, "rate": 0.0,
                "past": [[now - 3600, 0], [now, 0]]}
        p = accounts.pools([soon, late], prov, now)["openai"]
        self.assertEqual(p["weights"], {"soon": 1.0, "late": 5.0})
        self.assertAlmostEqual(p["left_now"], 100 * (0.5 + 5) / 6, places=1)
        k = p["times"].index(next(t for t in p["times"] if t > now + 3 * 3600))
        ni = p["now_idx"]
        self.assertEqual(p["times"][ni], now)
        self.assertLess(p["bands"]["soon"][k], p["bands"]["soon"][ni])  # soon drains
        self.assertAlmostEqual(p["bands"]["late"][k], p["bands"]["late"][ni], places=1)  # late untouched
        self.assertTrue(any(r[1] == "soon" for r in p["resets"]))

    def test_downgrade_is_drained_first_and_shrinks_the_pool(self):
        now = 1_800_000_000
        prov = {"anthropic": {"plan_weights": {"pro": 1, "max_20x": 10}}}
        # "big" downgrades to pro in 2 days, before its reset in 6 days; "small" resets in 3 days.
        big = {"provider": "anthropic", "id": "big", "label": "big@x", "plan": "max_20x", "weekly_used": 10, "weekly_reset": now + 6 * 86400,
               "past": [[now - 2 * 86400, 0], [now - 86400, 0], [now, 10]]}
        small = {"provider": "anthropic", "id": "small", "plan": "pro", "weekly_used": 0, "weekly_reset": now + 3 * 86400,
                 "past": [[now - 2 * 86400, 0], [now - 86400, 0], [now, 0]]}
        # "was" moved from max_20x to pro 1 day ago: before that, its band uses the max_20x size.
        was = {"provider": "anthropic", "id": "was", "plan": "pro", "weekly_used": 0, "weekly_reset": now + 4 * 86400,
               "past": [[now - 2 * 86400, 50], [now, 0]]}
        changes = [{"account": "BIG@x", "t": now + 2 * 86400, "plan": "pro"},
                   {"account": "was", "t": now - 86400, "plan": "pro", "from": "max_20x"}]
        p = accounts.pools([big, small, was], prov, now, (), changes)["anthropic"]
        T, ni = p["times"], p["now_idx"]
        at = lambda t: min(range(len(T)), key=lambda k: abs(T[k] - t))
        # Before the downgrade, only "big" is drained (its quota above pro is lost at the downgrade).
        k1 = at(now + 86400)
        self.assertLess(p["bands"]["big"][k1], p["bands"]["big"][ni])
        self.assertAlmostEqual(p["bands"]["small"][k1], 100 / 12, places=1)  # untouched, in a pool of 12 units
        # After it, "big" is a pro-sized band, and the pool is 3 pro plans: small and was hold about 1/3 each.
        k2 = at(now + 2 * 86400 + 3600)
        self.assertLess(p["bands"]["big"][k2], 100 / 3)
        self.assertAlmostEqual(p["bands"]["small"][k2], 100 / 3, delta=2)
        self.assertAlmostEqual(p["bands"]["was"][k2], 100 / 3, delta=0.1)
        self.assertEqual([d[1] for d in p["downgrades"]], ["big"])
        self.assertTrue(big["plan_change"]["before_reset"])
        # In the past, "was" had the max_20x size: 50% left of 10 units in a pool of 21 units.
        k0 = at(now - 2 * 86400)
        self.assertAlmostEqual(p["bands"]["was"][k0], 100 * 10 * 0.5 / 21, places=0)

    def test_new_account_does_not_hide_the_pool_history(self):
        # "new" was added 1 day ago. Before that the pool is "old" alone, so the pooled line is still drawn there.
        now = 1_800_000_000
        prov = {"google": {}}
        old = {"provider": "google", "id": "old", "plan": "ultra", "weekly_used": 40, "weekly_reset": now + 86400,
               "past": [[now - 6 * 86400, 0], [now - 3 * 86400, 20], [now, 40]]}
        new = {"provider": "google", "id": "new", "plan": "ultra", "weekly_used": 0, "weekly_reset": now + 6 * 86400,
               "past": [[now - 86400, 0], [now, 0]]}
        p = accounts.pools([old, new], prov, now)["google"]
        T = p["times"]
        at = lambda t: min(range(len(T)), key=lambda k: abs(T[k] - t))
        k = at(now - 3 * 86400)
        self.assertIsNone(p["bands"]["new"][k])
        self.assertAlmostEqual(p["total"][k], 80, places=0)  # old alone: 80% left
        self.assertAlmostEqual(p["total"][p["now_idx"]], 80, places=0)  # (60 + 100) / 2


class ProjectionTest(unittest.TestCase):
    def test_demand_and_run_out(self):
        # One plan unit of 2 accounts; "a" rises 1% per hour for 2 days, so the pool uses 0.5% of itself per hour.
        now = 1800000000
        hist = []
        for k in range(48 * 30, -1, -1):  # every 2 minutes
            t = now - 120 * k
            hist.append([t, "openai", "a", 40 - k * 120 / 3600, now + 3 * 86400])
            hist.append([t, "openai", "b", 0, now + 5 * 86400])
        d = accounts.demand(hist, {"a", "b"}, {"a": 1, "b": 1}, now)
        self.assertAlmostEqual(d, 0.01, places=4)  # plan units per hour
        a = {"provider": "openai", "id": "a", "weekly_used": 40, "weekly_reset": now + 3 * 86400, "eta": None, "past": [[now, 40]]}
        b = {"provider": "openai", "id": "b", "weekly_used": 0, "weekly_reset": now + 5 * 86400, "eta": None, "past": [[now, 0]]}
        p = accounts.pools([a, b], {"openai": {}}, now, hist)["openai"]
        self.assertEqual(p["demand_pct_day"], 12.0)
        # "a" has 60% left at 1% per hour: it runs out in about 60 hours, before its reset in 72 hours. "b" does not.
        self.assertAlmostEqual((a["eta"] - now) / 3600, 60, delta=1)
        self.assertTrue(a["runs_out_before_reset"])
        self.assertIsNone(b["eta"])

    def test_signed_out_account_is_not_drained(self):
        now = 1800000000
        hist = [[now - 3600 * k, "openai", i, 10 + (5 - k if i == "b" else 0), now + 86400] for k in range(30, -1, -1) for i in ("a", "b")]
        a = {"provider": "openai", "id": "a", "weekly_used": 10, "weekly_reset": now + 86400, "status": "signed_out", "eta": None, "past": [[now, 10]]}
        b = {"provider": "openai", "id": "b", "weekly_used": 15, "weekly_reset": now + 2 * 86400, "eta": None, "past": [[now, 15]]}
        p = accounts.pools([a, b], {"openai": {}}, now, hist)["openai"]
        k = p["times"].index(next(t for t in p["times"] if t > now + 6 * 3600))
        self.assertEqual(p["bands"]["a"][k], p["bands"]["a"][p["now_idx"]])
        self.assertLess(p["bands"]["b"][k], p["bands"]["b"][p["now_idx"]])


class SourcesTest(unittest.TestCase):
    def test_opencodex_reads_reset_credits_at_once_after_a_reset(self):
        src, used, reads = OpencodexSource({}, {}, None), {"v": 80}, []
        src.call = lambda *a, **k: {"accounts": [{"id": "a", "quota": {"weeklyPercent": used["v"]}}] if a[2] == "anthropic" else []}
        src.read_resets = lambda raw: (reads.append(1), setattr(src, "resets_at", time.time()))
        for v, want in ((80, 1), (85, 1), (0, 2), (0, 2)):  # first read, more use, reset used, no change
            used["v"] = v
            src.collect(False)
            self.assertEqual(len(reads), want)

    def test_account_without_quota_stays_in_pool(self):
        now = time.time()

        class Store:
            accounts = [accounts.normalize({"provider": "openai", "id": "a", "status": "signed_out"}, "s"),
                        accounts.normalize({"provider": "openai", "id": "b", "weekly_used": 10, "weekly_reset": now + 86400}, "s")]
            acct_hist = [[int(now - 7200), "openai", "a", 40, now + 3 * 86400], [int(now - 7200), "openai", "b", 9, now + 86400]]

        av = accounts.view(Store, now)
        self.assertEqual((av[0]["weekly_used"], av[0]["status"]), (40, "signed_out"))
        p = accounts.pools(av, {"openai": {}}, now)["openai"]
        self.assertEqual(sorted(p["bands"]), ["a", "b"])
        self.assertAlmostEqual(p["left_now"], (60 + 90) / 2, places=1)

    def test_command_source(self):
        out = json.dumps({"accounts": [{"provider": "anthropic", "id": "a", "weekly_used": 10}]})
        src = CommandSource({"command": [sys.executable, "-c", "print(%r)" % out]}, {}, None)
        self.assertEqual(src.collect(False)["accounts"][0]["id"], "a")

    def test_codex_source(self):
        home = tempfile.mkdtemp()
        claims = {"email": "me@example.com", "https://api.openai.com/auth": {"chatgpt_plan_type": "plus", "chatgpt_account_id": "acc1"}}
        jwt = "x." + base64.urlsafe_b64encode(json.dumps(claims).encode()).decode().rstrip("=") + ".y"
        with open(os.path.join(home, "auth.json"), "w") as f:
            json.dump({"tokens": {"id_token": jwt}}, f)
        os.makedirs(os.path.join(home, "sessions", "2030", "01", "01"))
        reset = time.time() + 86400
        ev = {"type": "event_msg", "payload": {"type": "token_count", "rate_limits": {
            "primary": {"used_percent": 30, "window_minutes": 300, "resets_at": reset - 80000},
            "secondary": {"used_percent": 61, "window_minutes": 10080, "resets_at": reset}}}}
        with open(os.path.join(home, "sessions", "2030", "01", "01", "r.jsonl"), "w") as f:
            f.write(json.dumps(ev) + "\n")
        a = CodexSource({"codex_home": home}, {}, None).collect(False)["accounts"][0]
        self.assertEqual((a["label"], a["plan"], a["weekly_used"], a["short_used"]), ("me@example.com", "plus", 61, 30))


class ScanTest(unittest.TestCase):
    def test_codex_and_claude_logs(self):
        import agent_scan
        home = tempfile.mkdtemp()
        agent_scan.HOME, agent_scan.STATE = home, os.path.join(home, "state.json")
        t = time.strftime("%Y-%m-%dT%H:%M:%S.000Z", time.gmtime())
        cdir = os.path.join(home, ".codex", "sessions", "2030", "01", "01")
        os.makedirs(cdir)
        with open(os.path.join(cdir, "rollout.jsonl"), "w") as f:
            for o in [{"timestamp": t, "type": "session_meta", "payload": {"id": "s1", "cwd": "/w/api"}},
                      {"timestamp": t, "type": "turn_context", "payload": {"model": "gpt-6.1-sol", "cwd": "/w/api"}},
                      {"timestamp": t, "type": "event_msg", "payload": {"type": "token_count", "info": {"total_token_usage":
                       {"input_tokens": 1000, "cached_input_tokens": 600, "output_tokens": 50}}}}]:
                f.write(json.dumps(o) + "\n")
        os.makedirs(os.path.join(home, ".codex", "archived_sessions"))
        open(os.path.join(home, ".codex", "archived_sessions", "rollout-old.jsonl"), "w").close()
        self.assertEqual(sum(k == "codex" for k, _ in agent_scan.candidates(time.time())), 2)  # archived threads count too
        pdir = os.path.join(home, ".claude", "projects", "-w-web")
        os.makedirs(pdir)
        with open(os.path.join(pdir, "s2.jsonl"), "w") as f:
            msg = {"type": "assistant", "timestamp": t, "sessionId": "s2", "cwd": "/w/web", "requestId": "r1",
                   "message": {"id": "m1", "model": "claude-opus-5-5", "usage": {"input_tokens": 10, "cache_read_input_tokens": 500,
                                                                               "cache_creation_input_tokens": 20, "output_tokens": 30}}}
            f.write(json.dumps(msg) + "\n" + json.dumps(msg) + "\n")  # duplicate lines count once
        adir = os.path.join(home, ".gemini", "antigravity-cli")
        ldir = os.path.join(adir, "brain", "s3", ".system_generated", "logs")
        os.makedirs(ldir)
        with open(os.path.join(ldir, "transcript.jsonl"), "w") as f:
            step = {"step_index": 1, "type": "PLANNER_RESPONSE", "created_at": t[:19] + "Z", "model": "gemini-4-neon-high",
                    "input_tokens": 700, "cache_read_tokens": 300, "output_tokens": 40}
            f.write(json.dumps({"step_index": 0, "type": "USER_INPUT", "created_at": t[:19] + "Z", "content": "hi"}) + "\n")
            f.write(json.dumps(step) + "\n" + json.dumps(step) + "\n")  # a repeated step counts once
        import sqlite3
        db = sqlite3.connect(os.path.join(adir, "conversation_summaries.db"))
        db.execute("create table conversation_summaries (conversation_id text, title text, workspace_uris text, parent_conversation_id text)")
        db.execute("insert into conversation_summaries values ('s3', 'Fix the build', '[\"file:///w/my%20app\"]', '')")
        db.commit()
        db.close()
        # An account pool links the same transcripts into a second app folder; they still count once.
        pool = os.path.join(home, ".t3", "userdata", "providers", "antigravity", "x", "acp@second")
        os.makedirs(pool)
        os.symlink(os.path.join(adir, "brain"), os.path.join(pool, "brain"))
        self.assertEqual(sum(k == "agy" for k, _ in agent_scan.candidates(time.time())), 1)
        st = agent_scan.load_state()
        for kind, path in agent_scan.candidates(time.time()):
            fs = st["files"].setdefault(path, {"k": kind})
            {"codex": agent_scan.scan_codex, "agy": agent_scan.scan_agy}.get(kind, agent_scan.scan_claude)(path, fs)
        by = {fs.get("sid"): fs for fs in st["files"].values()}
        cx = list(by["s1"]["bk"].values())[0]["gpt-6.1-sol"]
        cl = list(by["s2"]["bk"].values())[0]["claude-opus-5-5"]
        self.assertEqual(cx[:4], [400, 600, 0, 50])
        self.assertEqual(cl, [10, 500, 20, 30, 1, 0])
        ag = by["s3"]
        self.assertEqual(list(ag["bk"].values())[0]["gemini-4-neon"], [700, 300, 0, 40, 1, 0])
        self.assertEqual((ag["title"], ag["cwd"], ag["orig"]), ("Fix the build", "/w/my app", "Antigravity"))

    def test_history_and_publish(self):
        """Daily history keeps deleted use, and the public data has no private names."""
        import tempfile
        from fleetctl import config, publish
        from fleetctl.history import History
        from fleetctl.models import Models
        from fleetctl.projects import Projects
        from fleetctl.store import Store
        with tempfile.TemporaryDirectory() as tmp:
            cfg = config._merge(config.DEFAULTS, {"data_dir": tmp, "hosts": [{"name": "secretbox", "local": True}]})
            cfg["providers"] = config.PROVIDERS
            m, projects, now = Models(cfg["providers"]), Projects([{"match": "/src/(?P<p>[^/]+)"}]), time.time()
            st, h = Store(tmp), History(tmp)
            bk = {str(int(now // 300) * 300): {"gpt-6.1-sol": [10, 80, 0, 10, 1, 0], "acme-internal-model": [5, 0, 0, 0, 1, 0]}}
            st.scans = {"secretbox": {"sessions": [{"sid": "s", "cwd": "/src/hush-hush", "src": "codex", "bk": bk}]}}
            h.update(st.scans, projects, now)
            day = time.strftime("%Y-%m-%d", time.localtime(int(now // 300) * 300))
            self.assertEqual(h.days[day]["secretbox"]["hush-hush"]["gpt-6.1-sol"], [10, 80, 0, 10, 1, 0])
            h.update({"secretbox": {"sessions": [dict(st.scans["secretbox"]["sessions"][0], bk={k: {"gpt-6.1-sol": [1, 0, 0, 0, 1, 0]} for k in bk})]}}, projects, now)
            self.assertEqual(h.days[day]["secretbox"]["hush-hush"]["gpt-6.1-sol"][1], 80)  # a day only grows
            h.load_rows([["2026-01-02", "old", "/src/hush-hush", "claude-opus-5-5", [1, 2, 3, 4, 1, 0]]], projects, day)
            self.assertEqual(sorted(h.days), ["2026-01-02", day])
            d = publish.payload(cfg, st, h, m, projects, {"openai": 41.6}, now)
            publish.check(d, cfg, h)
            text = json.dumps(d)
            for w in ("hush", "secretbox", "acme"):
                self.assertNotIn(w, text)
            self.assertEqual(sum(d["live"]["by"]["gpt-6.1-sol"]["tok"]), 100)
            self.assertEqual({tuple(x[:2]) for x in d["spans"]["all"]}, {("Project A", "openai"), ("Project A", "anthropic"), ("Project A", "other")})
            self.assertEqual(d["providers"]["openai"]["left"], 42)
            d["spans"]["all"].append(["hush-hush", "openai", 1, 1])
            self.assertRaises(publish.Leak, publish.check, d, cfg, h)

    def test_prices(self):
        from fleetctl.models import Models
        m = Models({})
        # Claude in a Codex log: no cache-write count, so uncached input is priced as a 1-hour cache write (2x input).
        self.assertAlmostEqual(m.cost("anthropic/claude-opus-5-5", [1e6, 0, 0, 0, 1]), 8)
        # Claude Code log: 5-minute and 1-hour writes are separate.
        self.assertAlmostEqual(m.cost("claude-opus-5-5", [1e6, 0, 3e6, 0, 1, 1e6]), 4 + 2 * 5 + 8)
        # Long prompts: GPT-6.1 Sol costs 2x input above 272K; a 200K mark is below its tier.
        self.assertAlmostEqual(m.cost("gpt-6.1-sol@L272", [1e6, 0, 0, 1e6, 1]), 4 + 15)
        self.assertAlmostEqual(m.cost("gpt-6.1-sol@L200", [1e6, 0, 0, 1e6, 1]), 2 + 10)
        self.assertEqual(m.price("gpt-6.1-sol@L272"), m.price("gpt-6.1-sol"))


class UsageWindowTest(unittest.TestCase):
    def test_last_hour_is_rolling_and_bars_have_threads(self):
        from fleetctl import usage
        from fleetctl.models import Models
        now = 1800000000 + 5 * 60  # 5 minutes after a clock hour
        v = [100, 0, 0, 0, 1]
        bk = {str(now - 50 * 60 - now % 300): {"gpt-6.1-sol": v},  # last clock hour, 50 minutes ago
              str(now - 2 * 3600 - now % 300): {"gpt-6.1-sol": v}}  # 2 hours ago
        store = type("S", (), {})()
        store.scans = {"h": {"ts": now, "sessions": [{"src": "codex", "sid": "s1", "cwd": "/w", "title": "T", "bk": bk, "last": now}]}}
        out = usage.view(store, Models({}), lambda cwd: ("p", None), {}, now)
        self.assertEqual(out["threads"]["1h"][0]["tok"], 100)
        self.assertEqual(out["threads"]["24h"][0]["tok"], 200)
        self.assertEqual(out["hours"][-1], now // 3600 * 3600)
        self.assertEqual(list(out["series"]["p"].values())[0]["tok"][-2], 100)
        # The model chart has the same hours, by model; both buckets fall in the same clock hours as the project series.
        self.assertEqual(out["model_series"]["gpt-6.1-sol"]["tok"], list(out["series"]["p"].values())[0]["tok"])
        # One chart bar (a clock hour) as its own time span: only the use 2 hours ago is in it.
        hour = now // 3600 * 3600
        bar = usage.view(store, Models({}), lambda cwd: ("p", None), {}, now, [("r", hour - 7200, hour - 3600)])
        self.assertEqual(bar["threads"]["r"][0]["tok"], 100)
        self.assertEqual(bar["proj_win"]["r"]["p"]["other"]["tok"], 100)
        self.assertEqual(out["proj_win"]["1h"]["p"]["other"]["tok"], 100)

    def test_names_from_a_host_scan(self):
        # A session that runs in T3 Code on another host gets its T3 thread name from that host's scan.
        from fleetctl import usage
        from fleetctl.models import Models
        now = 1800000000
        store = type("S", (), {})()
        store.scans = {"h": {"ts": now, "titles": {"s1": {"title": "Sub task", "group": "t3:root", "group_title": "Root thread", "client": "T3 Code"}},
                             "sessions": [{"src": "codex", "sid": "s1", "cwd": "/w", "title": "[T3 Code: the agent in ...", "orig": "T3 Code",
                                           "bk": {str(now - 600): {"m": [1, 0, 0, 0, 1]}}, "last": now}]}}
        t = usage.view(store, Models({}), lambda cwd: ("p", None), {}, now)["threads"]["1h"][0]
        self.assertEqual((t["title"], t["client"]), ("Root thread", "T3 Code"))

    def test_probe_merges_old_fine_buckets(self):
        import agent_scan
        old, now = 1800000000, 1800000000 + 30 * 3600
        bk = {str(old): {"m": [1, 0, 0, 0, 1, 0]}, str(old + 300): {"m": [1, 2, 3, 4, 1, 0]}, str(old + 600): {"m": [1, 0, 0, 0, 1, 0]},
              str(now - 300): {"m": [5, 0, 0, 0, 1, 0]}}
        agent_scan.compact(bk, now - agent_scan.FINE)
        self.assertEqual(bk, {str(old): {"m": [3, 2, 3, 4, 3, 0]}, str(now - 300): {"m": [5, 0, 0, 0, 1, 0]}})


class DemoTest(unittest.TestCase):
    def test_demo_state(self):
        cfg = config.load("/nonexistent")
        cfg["data_dir"] = tempfile.mkdtemp()
        app = App(cfg, demo=True)
        from fleetctl import demo
        demo.fill(app)
        app.build()
        s = json.loads(app.snapshot)
        self.assertEqual(set(s["pools"]), {"openai", "anthropic"})
        self.assertEqual({h["name"]: h["status"] for h in s["hosts"]}["build-server"], "warn")
        self.assertTrue(any("thrashing" in i["text"] for i in s["issues"]))
        self.assertGreater(len(s["usage"]["threads"]["7d"]), 5)


if __name__ == "__main__":
    unittest.main()
