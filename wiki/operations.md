# Operations

How the live site is deployed and kept running. The site is https://roguebench.sh, also served
at https://roguebench.verne.sh, with the admin page at `/admin`.

## Deploying

The site runs on Railway with a persistent volume at `/data` (run history, recordings and
saves).

**Railway isn't connected to GitHub, so pushing never updates the site.** Only `railway up`
does, and it uploads the folder it's run from, committed or not. When another tool has
uncommitted work in the checkout, deploy a clean export of a commit instead:

```bash
D=$TMPDIR/deploy-$(git rev-parse --short HEAD); mkdir -p "$D"; git archive HEAD | tar -x -C "$D"
cd "$D" && railway up --ci -p <project-id> -e <environment-id> -s <service-id>
```

The export isn't linked to the Railway project, so it needs the IDs. Get them from
`railway status --json` in a linked checkout.

The server runs from the installed package, so static files are only served if
`pyproject.toml`'s package data includes their extension. The social card and favicon were
404s until `.png` was added.

## Restarts and resuming runs

**What a deploy does to live runs:**
1. Railway stops the old container before starting the new one, because of the volume.
2. On shutdown, the server asks each live run to suspend
   (`manager.shutdown_all(save_for_resume=True, join_timeout=8.0)`).
3. Each run abandons its model call, saves the game through the game's own save command, and
   records a checkpoint.
4. On startup, `resume_suspended_runs()` restarts every saved run from its save.
5. Runs left marked as running with no save are marked stopped.

**Before `fd54d91`, a long model call could lose the run.** On 2026-12-11 a deploy ended
`adom-1211-180758-829e` at step 820:
- The model was in the middle of a thinking step, which took up to 40 seconds.
- Closing the HTTP client didn't interrupt a reply that was already arriving, so the run
  waited for the answer.
- The 8-second window ran out before ADOM was ever told to save, so there was no save file
  and the run couldn't be resumed.
- Earlier deploys had resumed fine, because steps then took 2–3 seconds.

`fd54d91` runs model requests on a helper thread so a stop can return immediately.
It went live with `6a2f349` on 2026-12-11. There were no live runs during the deployment.
All nine saved runs were still listed afterwards.

## The key proxy

Railway was compromised in November 2026, so the provider keys no longer live there. A
Cloudflare Worker, [`keyproxy/`](../keyproxy/), holds them.

| Where | What it holds |
|---|---|
| Cloudflare Worker | The provider keys, as Worker secrets that can be replaced but never read back. Also the R2 backup bucket |
| Railway | `ROGUEBENCH_KEY_PROXY_URL` and `ROGUEBENCH_KEY_PROXY_TOKEN`; the admin password; the session secret |

RogueBench sends model calls to `{proxy}/llm/{provider}/...` with the token, and the Worker
adds the real key.

**If the Railway token leaks,** someone can:
- make up to `DAILY_MODEL_CALL_LIMIT` model calls a day (10,000, about 40 full runs), until the
  token is replaced;
- add backups.

They can't read the provider keys, touch the Cloudflare account, or delete or overwrite recent
backups.

Notes:
- **Cloudflare isn't more trustworthy than Railway.** It's safer because the keys can't be read
  back, the internet-facing server holds nothing valuable, and a breach at one company no
  longer exposes everything.
- **Per-key spending caps** at each provider limit the damage wherever keys live.
- **Rotation and deploy commands** are in [`keyproxy/README.md`](../keyproxy/README.md).
- **The Cloudflare account token stays off Railway.** The one stored there before controlled
  DNS and every site on the account. The Worker is deployed by hand with that token, and
  there's no GitHub Action, so the token isn't stored in the public repo's secrets.
- **llm-hub presets aren't proxied.** They point at a private Tailscale host that Cloudflare
  can't reach.

### Calling the real APIs from a laptop

To test a provider through the proxy without copying secrets, pipe Railway's variables into a
script that reads the proxy URL and token from stdin:

```bash
railway variables --json 2>/dev/null | .venv/bin/python check.py
```

Never print the token or pass it in argv.

## Backups

Run data is backed up to R2 through the Worker: write-once snapshots, and recent backups can't
be deleted. The admin page also has a download button.

## Streaming capacity

The live arena streams over one WebSocket per viewer, and each frame is encoded once and sent
to everyone. Load test of the real server code on a Mac, with simulated viewers. The 200 and
1,000 rows were measured before frames were encoded once, so they overstate CPU today:

| Viewers | Frames/s | Dropped | Slowest-1% delay | Server CPU |
|---|---|---|---|---|
| 200 | 2 | 0 | 40 ms | ~0% |
| 1,000 | 2 | 0 | 150 ms | 8% of a core |
| 2,000 | 5 | 0 | 149 ms | 55% |
| 5,000 | 2 | 0 | 392 ms | 60% |

Two frames a second is roughly five games running at once.

**Limits:**
- **Railway's CPUs are probably slower than the Mac,** so expect lag somewhere around
  2,000–4,000 simultaneous viewers.
- **Slow viewers skip frames** and are never disconnected.
- **Replicas won't help.** Live runs and the stream share one process, so scaling means a
  bigger machine.
- **Viewers can't spend money.** Starting runs, stopping them and sending keys all need the
  admin password.

## Live budgets and reporting

In **Admin → Active runs → Edit steps**, enter the new total decision limit for this life.
The value must exceed the completed count and can be at most 5,000. An in-flight decision
can finish. The next decision checks the new limit. Changing a budget leaves other lives
and the agent's defaults alone. Registered benchmark budgets stay locked.

The spectator connection count covers all open arena WebSockets. Multiple tabs count
separately. This counter works independently of Google Analytics.

The public arena on roguebench.sh and roguebench.verne.sh uses Tag Manager container
`GTM-PR4VLPTW`, which routes to GA4 web stream `G-MQXMQFKHBM`. It loads only after opt-in.
Signed-in admins and browsers signaling Global Privacy Control or Do Not Track are skipped.
Spectators can change their choice in **Runs → Analytics settings**.

Use **Reports → Realtime** to check incoming events and **Traffic acquisition** to review
referrals. The container handles page views and browser history. The app sends `run_view`
on opening a run, `replay_start` on playback and `share` after a successful copy. A copy
doesn't establish that somebody posted the link. Event parameters include `run_id`,
`game`, `model` and `run_status`. Register the parameters you need as event-scoped custom
dimensions for breakdowns. For a post on X, append
`&utm_source=x&utm_medium=social&utm_campaign=adom` to the versioned Copy link URL.
