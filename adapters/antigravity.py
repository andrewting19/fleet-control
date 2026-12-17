#!/usr/bin/env python3
"""Account source for Google Antigravity: reads the Gemini quota with `agy usage --json`.

  [[accounts]]
  type = "command"
  command = ["python3", "adapters/antigravity.py", "--label", "me@gmail.com"]

agy shows one account, the one that is signed in to the Antigravity CLI. For more accounts, give each
one its own home folder with a file sign-in (HOME=DIR AGY_CLI_FORCE_FILE_TOKEN_STORAGE=1 agy login)
and a unique id:

  command = ["python3", "adapters/antigravity.py", "--label", "two@gmail.com",
             "--id", "antigravity-two", "--home", "~/.local/share/agy-pool/two"]

Its Gemini group has a weekly limit and a 5-hour limit. The source only reads."""
import argparse
import json
import os
import shutil
import subprocess


def find_agy():
    return shutil.which("agy") or os.path.expanduser("~/.local/bin/agy")


def bucket_used(bucket):
    """Percent used and reset time of one agy bucket. agy reports 1970-01-01 when the window has not started."""
    used = round((1 - bucket["remaining_fraction"]) * 100, 1)
    reset = bucket.get("reset_time")
    return used, None if not reset or reset.startswith("1970-") else reset


def collect(label, plan, account_id="antigravity", home=None):
    env = None
    if home:
        env = dict(os.environ, HOME=os.path.expanduser(home), AGY_CLI_FORCE_FILE_TOKEN_STORAGE="1")
    p = subprocess.run([find_agy(), "usage", "--json"], capture_output=True, timeout=60, env=env)
    if p.returncode != 0:
        raise SystemExit("agy usage: " + (p.stderr.decode("utf-8", "replace").strip()[-300:] or "exit %d" % p.returncode))
    groups = json.loads(p.stdout)["command"]["data"]["groups"]
    gemini = next(g for g in groups if g["name"].startswith("Gemini"))
    windows = {b["window"]: bucket_used(b) for b in gemini["buckets"]}
    weekly_used, weekly_reset = windows.get("weekly", (None, None))
    short_used, short_reset = windows.get("5h", (None, None))
    return {
        "accounts": [{
            "provider": "google",
            "id": account_id,
            "label": label,
            "plan": plan,
            "weekly_used": weekly_used,
            "weekly_reset": weekly_reset,
            "short_used": short_used,
            "short_reset": short_reset,
            "status": "ok",
        }],
        "issues": [],
    }


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--label", default="Antigravity")
    ap.add_argument("--plan", default="ultra")
    ap.add_argument("--id", default="antigravity", help="account id; must differ per account")
    ap.add_argument("--home", help="home folder with this account's file sign-in")
    args = ap.parse_args()
    print(json.dumps(collect(args.label, args.plan, args.id, args.home)))
