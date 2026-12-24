# Public token counter

A small public page with live, anonymous token use. fleet.py publish sends the data, a Cloudflare Worker stores it in
KV and serves page/. The free plan is enough: a send every 5 minutes is 576 KV writes per day (the limit is 1,000).

Files in page/ are static assets, which Cloudflare serves for free without a limit. Only /api/* runs the Worker. A rate
limit rule for the host name (Security > WAF) stops one visitor from using up the request quota.

**What leaves your machine:** token counts, cost at list price, names of known models, letters for projects (only totals per time span), and the
percent of the weekly limit left per provider. No project, host, account, folder or thread names. The code builds the
data field by field, and it refuses to send when it finds a private name in it.

## Set it up

1. In this folder: cp wrangler.example.toml wrangler.toml and set your domain.
2. npx wrangler kv namespace create STATS, and put the id in wrangler.toml.
3. npx wrangler deploy
4. Make a token (openssl rand -hex 32), save it in a file, and give it to npx wrangler secret put INGEST_TOKEN.
5. Add [public] to config.toml (see config.example.toml).
6. Look at the data before you send it: python3 fleet.py publish --out stats.json
7. Run python3 fleet.py publish as a service.

Change the texts and links in page/index.html to your own.

/api/mini returns a few numbers for a counter on another site.
