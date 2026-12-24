# Fleet Control

One page that tells you, in one look, if your coding-agent setup is healthy:

- **Usage left:** all your ChatGPT and Claude subscriptions pooled per provider, with a 7-day projection that includes every weekly reset. You see when the pool runs dry before it does.
- **Machines:** CPU, memory, swap and disk of every box you run agents on (Mac, Linux, Windows), with the project and process behind each number, and real swap-thrashing detection.
- **Token use:** which project, thread and model burns your quota, across Codex, Claude Code and Antigravity (Gemini) on all machines.
- **Problems:** one list, worst first, with the cause and often a command to fix it.

![Fleet Control](docs/screenshot.png)

**Live demo with made-up data:** https://fleetcontrol.andrewting.dev

No agents to install, no database, no build step and no dependencies: Python 3.11 standard library on the
machine that runs the server, and SSH to the others. Hosts need only Python 3.6 (or PowerShell on Windows).
The probes are streamed over SSH, so nothing is installed on the hosts.

## Try it

~~~sh
git clone https://github.com/andrewting19/fleet-control && cd fleet-control
python3 fleet.py serve --demo        # made-up data
python3 fleet.py serve               # this machine and your Codex login, no config needed
~~~

Open http://localhost:10400.

To share a screenshot, open `/?private=1`. The page then shows made-up names for
machines, accounts, projects, folders and threads. The numbers stay real.

`python3 fleet.py export-demo DIR` writes a static copy with made-up data, for GitHub Pages or any file host.

## Set it up for your machines

Give the repo to your coding agent and say:

> Read AGENTS.md and set up Fleet Control for my machines and accounts.

The agent finds your SSH hosts and agent logins, writes `config.toml`, runs the checks, and installs the service.
If you prefer to do it yourself:

1. `cp config.example.toml config.toml` and add your machines and account sources.
2. `python3 fleet.py check` runs each collector once and tells you what works.
3. `python3 fleet.py projects` shows your busiest working folders, so you can add project rules.
4. `python3 fleet.py service install` starts it at login (launchd on macOS, systemd on Linux).

## What it reads

| Data | Source |
| --- | --- |
| Machines | `probes/host_probe.py` over SSH (Linux, macOS), `probes/win_probe.ps1` over SSH (Windows), Tailscale status for the rest |
| Token use | Codex session logs (`~/.codex/sessions`), Claude Code transcripts (`~/.claude/projects`) and Antigravity CLI transcripts (`~/.gemini/antigravity-cli` and the Antigravity provider folders of T3 Code) on each host with `scan = true` |
| GPT quota | the Codex login: Codex writes the account's rate limits into its session logs |
| Claude quota | the Claude Code login (experimental), or your own source |
| Gemini quota | the Google Antigravity CLI (`agy usage`), with `adapters/antigravity.py` |
| Many accounts | a router such as opencodex, or any program that prints JSON (`docs/plugins.md`) |

The 30d and All views come from a daily store (data/usage-daily.json) that fills itself from now on. To add the past,
run python3 tools/usage_history.py on each machine and load the result with python3 fleet.py history import FILE.

Cost on the page is "$ weight": tokens x API list price. Subscriptions do not bill it, but it shows which work
uses the most quota.

## How the numbers work

- **CPU** is the share of CPU time in use, averaged over 1 minute. Linux load also counts tasks that wait for
  disk, so a CPU problem needs both high load and high CPU use. Disk wait has its own warning.
- **Memory** is memory that apps cannot get back without swapping: MemAvailable on Linux, Activity Monitor's
  "Memory Used" on macOS, available bytes on Windows.
- **Swap thrashing** is not "swap is full". It is a machine that keeps reading pages back from swap so work stalls:
  memory pressure (PSI) on Linux, swap-in rate on macOS, page reads with low free memory on Windows. The problem
  line names the process that holds the most memory and gives a kill command to copy.
- **Disk** % counts space reserved for root as used, because normal programs cannot use it.
- **Usage pool:** each account is a band sized by its plan (for example Pro = 5 x Plus). The projection drains the
  pool at the recent rate (or the week average, if higher), from the account that resets first, and adds each
  account's share back at its reset.
- **Tokens** come from the session logs that Codex, Claude Code and Antigravity write on each machine: every request's input
  (uncached, cache read, cache write) plus output, counted once. Calls that leave no session log are not seen:
  `claude -p` or SDK scripts that do not save sessions, and a few internal calls such as context compaction.
- **$ weight** is tokens x API list price (`fleetctl/prices.toml`), including the higher price for large prompts
  and for 1-hour cache writes. Subscriptions do not bill it; it shows which work is expensive.

## Security

The server binds to `127.0.0.1` by default. With `bind = "0.0.0.0"`, only clients in `allow` get an answer
(default: this machine and Tailscale). It only reads: it never logs in, spends resets or changes a host.
The page shows process command lines and folder paths, so do not expose it to the internet.

## Agent jobs

Agents often start batch work with nohup or '&' over SSH. Such a job has no owner, no memory limit and no queue, and
several of them can push a machine into swap thrashing. jobs/job.py is a single file with no dependencies (Python 3.9+,
Linux, macOS and Windows):

    ssh HOST job run --project P --owner "$CODEX_THREAD_ID" --peak-gb 4 -- python train.py
    job ls | job logs ID | job wait ID --timeout 600 | job stop ID
    job where     # room, queue and free cores on each host in ~/.agentjobs/hosts, most room first

Each job outlives the shell and records owner, exit code and peak memory in ~/.agentjobs/.

On Linux there is no memory prediction and no queue of reservations. A job starts when the host has real free memory
(2 GB, or half of the --peak-gb hint). If the host is full, 'job run' exits with code 75 and does not start the job:
use another host, or add --queue to wait. A watcher ('job _watch', one systemd service) reads the real memory values
every 2 seconds. When memory is short, it pauses one job: the youngest job of the project that uses the most job
memory. A paused job is frozen and a part of its memory goes to swap; it resumes automatically, oldest first, when
memory is free again. No new job starts while a job is paused. A job is killed only when a pause cannot help (swap is
full, one job alone fills the host, or it was paused 12 times), and a killed job is never started again. --no-pause
protects a service or a job that holds a lock others need. --first is for a project's daily pipeline: a paused job
does not keep it waiting (it still needs free memory), no other job starts while it waits, and it is paused last.
All jobs together stay under the cap of agentjobs.slice, so services and SSH keep their memory.
jobs/prove.py fills a host on purpose and measures that nothing outside the jobs stalls.

On macOS and Windows a job waits until the machine has its peak memory free and stops at --mem-gb (Windows: a Job
Object; macOS: an RSS watchdog); later runs with the same project and name use the measured peak.
On macOS, jobs share cores minus four CPU slots (at least one), across all projects.
--cpus reserves slots and sets math threads; the Mac default is one, including when thread environment variables
were set by the caller. Requests above the host limit fail. Old jobs without --cpus count as four until they end.
After 2 minutes a Mac job holds only 1.5x the cores it really uses, so a job that sleeps or waits on the network
frees its slot. The load of the Mac itself is not a gate. These are admission reservations, not a hard
CPU cap: a command that creates its own workers must declare their total with --cpus. On other hosts, math
libraries get a thread count that fits the free CPUs. On Linux, install it with
'sudo python3 jobs/job.py install --max-gb M'. Fleet Control shows the jobs of each machine and warns when
a job is killed, with the owner thread. Add the rule to your agents' global AGENTS.md or CLAUDE.md, so that they use it.

## Public token counter

fleet.py publish sends anonymous totals to a small page that anyone can see. Example: https://tokens.andrewting.dev.
It sends token counts, list-price cost, model names and "Project A" style names. Setup: [public/README.md](public/README.md).

## Extend it

`docs/plugins.md` describes the account source JSON, Python sources, title sources, and how to read another
agent's logs. Tests: `python3 -m unittest discover tests`.

## License

MIT
