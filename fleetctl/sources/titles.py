"""Title sources: names for agent sessions. Each returns {session id: {"title", "group", "group_title", "client"}}.
"group" joins many sessions into one thread (for example, one app thread that ran several sessions)."""
import os


def _probe():
    # The lookups live in the scan probe, which also sends them from every scanned host.
    import importlib.util
    from ..util import PROBES
    spec = importlib.util.spec_from_file_location("agent_scan", os.path.join(PROBES, "agent_scan.py"))
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def codex_index(conf):
    """Thread names that Codex saves in ~/.codex/session_index.jsonl."""
    return _probe().codex_titles(os.path.expanduser(conf.get("codex_home") or "~/.codex"))


def t3_code(conf):
    """Thread names from T3 Code (https://github.com/pingdotgg/t3code). Forked and delegated threads join their root thread."""
    return _probe().t3_titles(os.path.expanduser(conf.get("db") or "~/.t3/userdata/statev2.sqlite"))
