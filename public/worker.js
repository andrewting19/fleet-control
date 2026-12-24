// Public token counter. "fleet.py publish" sends the data, this Worker stores it in KV and serves the page.
const HEAD = { "Content-Type": "application/json", "Access-Control-Allow-Origin": "*", "Cache-Control": "public, max-age=30" };
const json = (body, status = 200) => new Response(typeof body === "string" ? body : JSON.stringify(body), { status, headers: status === 200 ? HEAD : { "Content-Type": "application/json", "Cache-Control": "no-store" } });

async function same(a, b) {
  const h = (s) => crypto.subtle.digest("SHA-256", new TextEncoder().encode(s));
  return crypto.subtle.timingSafeEqual(await h(a), await h(b));
}

// The few numbers that a widget on another page needs for a running counter.
function mini(d) {
  const sum = (rows, i) => rows.reduce((a, r) => a + r[i], 0);
  const live = Array(24).fill(0);
  for (const x of Object.values(d.live.by)) x.tok.slice(-24).forEach((t, i) => (live[i] += t));
  return { at: d.at, since: d.days[0], tok: sum(d.model_rows, 2), cost: Math.round(sum(d.model_rows, 3)), end: d.live.end, step: d.live.step, live };
}

async function ingest(req, env) {
  const auth = req.headers.get("Authorization") || "";
  if (!env.INGEST_TOKEN || !(await same(auth, "Bearer " + env.INGEST_TOKEN))) return json({ error: "unauthorized" }, 401);
  const text = await req.text();
  if (text.length > 2e6) return json({ error: "too large" }, 413);
  let small;
  try {
    const d = JSON.parse(text);
    if (d.v !== 1 || !d.days.length) throw 0;
    small = JSON.stringify(mini(d));
  } catch {
    return json({ error: "bad data" }, 400);
  }
  await Promise.all([env.STATS.put("latest", text), env.STATS.put("mini", small)]);
  return json({ ok: true });
}

export default {
  async fetch(req, env, ctx) {
    const path = new URL(req.url).pathname;
    if (path === "/api/ingest") return req.method === "POST" ? ingest(req, env) : json({ error: "use POST" }, 405);
    if (path === "/api/stats" || path === "/api/mini") {
      // Edge cache first, so that many requests do not become many KV reads. The key has no query string.
      const key = new Request(new URL(path, req.url)), hit = await caches.default.match(key);
      if (hit) return hit;
      const v = await env.STATS.get(path === "/api/stats" ? "latest" : "mini", { cacheTtl: 60 });
      if (!v) return json({ error: "no data yet" }, 503);
      const res = json(v);
      ctx.waitUntil(caches.default.put(key, res.clone()));
      return res;
    }
    return env.ASSETS.fetch(req);
  },
};
