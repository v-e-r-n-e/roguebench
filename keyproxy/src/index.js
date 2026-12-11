// RogueBench key proxy.
//
// Holds the model providers' API keys (as Worker secrets) and the backup bucket (as an R2
// binding), so the RogueBench server only ever holds PROXY_TOKEN. If that server leaks,
// revoke one token: the provider keys and the Cloudflare account were never on it.
//
//   /llm/<provider>/<path>   forwards one of the few calls RogueBench makes, adding the real key
//   /backups[/<key>]         lists, writes or prunes backup archives in R2
//
// Every request must carry PROXY_TOKEN as "Authorization: Bearer ..." or "x-api-key".

import { DurableObject } from "cloudflare:workers";

const PROVIDERS = {
  venice: { base: "https://api.venice.ai/api/v1", secret: "VENICE_API_KEY" },
  openrouter: { base: "https://openrouter.ai/api/v1", secret: "OPENROUTER_API_KEY" },
  openai: { base: "https://api.openai.com/v1", secret: "OPENAI_API_KEY" },
  anthropic: { base: "https://api.anthropic.com/v1", secret: "ANTHROPIC_API_KEY", keyHeader: "x-api-key" },
  gemini: { base: "https://generativelanguage.googleapis.com/v1beta/openai", secret: "GEMINI_API_KEY" },
  fireworks: { base: "https://api.fireworks.ai/inference/v1", secret: "FIREWORKS_API_KEY" },
};

// The only upstream calls RogueBench makes. Everything else is refused.
const ALLOWED_CALLS = new Set(["POST /chat/completions", "POST /messages", "GET /models"]);

// Request headers passed on to the provider. All others, including the proxy token, are dropped.
const PASS_HEADERS = ["content-type", "accept", "anthropic-version", "anthropic-beta", "http-referer", "x-title"];

const LATEST_KEY = "latest.tar.gz";
const SNAPSHOT_KEY = /^snapshots\/roguebench-\d{8}-\d{6}\.tar\.gz$/;

export default {
  async fetch(request, env) {
    if (!authorized(request, env)) return json({ error: "unauthorized" }, 401);
    const url = new URL(request.url);
    if (url.pathname.startsWith("/llm/")) return modelCall(request, env, url);
    if (url.pathname === "/backups" || url.pathname.startsWith("/backups/")) return backups(request, env, url);
    return json({ error: "not found" }, 404);
  },
};

function authorized(request, env) {
  const expected = env.PROXY_TOKEN || "";
  if (expected.length < 32) return false; // never run open, or with a guessable token
  const auth = request.headers.get("authorization") || "";
  const given = auth.startsWith("Bearer ") ? auth.slice(7) : request.headers.get("x-api-key") || "";
  const a = new TextEncoder().encode(given);
  const b = new TextEncoder().encode(expected);
  return a.byteLength === b.byteLength && crypto.subtle.timingSafeEqual(a, b);
}

async function modelCall(request, env, url) {
  const [, , name, ...rest] = url.pathname.split("/");
  const provider = PROVIDERS[name];
  if (!provider) return json({ error: `unknown provider '${name}'` }, 404);
  const path = "/" + rest.join("/");
  if (!ALLOWED_CALLS.has(`${request.method} ${path}`)) {
    return json({ error: `${request.method} ${path} is not a call RogueBench makes` }, 403);
  }
  const key = env[provider.secret];
  if (!key) return json({ error: `the key proxy has no ${provider.secret}` }, 503);

  if (request.method === "POST") {
    const limit = Number(env.DAILY_MODEL_CALL_LIMIT || 0);
    const budget = env.BUDGET.get(env.BUDGET.idFromName("model-calls"));
    const verdict = await budget.take(new Date().toISOString().slice(0, 10), limit);
    if (!verdict.ok) return json({ error: `daily limit of ${limit} model calls reached (UTC day)` }, 429);
  }

  const headers = new Headers();
  for (const h of PASS_HEADERS) {
    const v = request.headers.get(h);
    if (v) headers.set(h, v);
  }
  if (provider.keyHeader) headers.set(provider.keyHeader, key);
  else headers.set("authorization", `Bearer ${key}`);

  const upstream = await fetch(provider.base + path + url.search, {
    method: request.method,
    headers,
    body: request.method === "POST" ? request.body : undefined,
  });
  const out = new Headers();
  for (const h of ["content-type", "retry-after"]) {
    const v = upstream.headers.get(h);
    if (v) out.set(h, v);
  }
  return new Response(upstream.body, { status: upstream.status, headers: out });
}

async function backups(request, env, url) {
  const key = decodeURIComponent(url.pathname.slice("/backups/".length));

  if (request.method === "GET" && !key) {
    const limit = Math.min(1000, Math.max(1, Number(url.searchParams.get("limit")) || 100));
    const listed = await env.BACKUPS.list({ limit });
    return json({
      objects: listed.objects.map((o) => ({
        key: o.key,
        size: o.size,
        last_modified: o.uploaded.toISOString(),
        etag: o.etag,
      })),
    });
  }

  if (key !== LATEST_KEY && !SNAPSHOT_KEY.test(key)) {
    return json({ error: "backup keys are latest.tar.gz or snapshots/roguebench-YYYYMMDD-HHMMSS.tar.gz" }, 400);
  }

  if (request.method === "PUT") {
    // Snapshots are write-once, so a leaked token can't overwrite good backups with junk.
    if (key !== LATEST_KEY && (await env.BACKUPS.head(key))) {
      return json({ error: `${key} already exists` }, 409);
    }
    const obj = await env.BACKUPS.put(key, request.body, { httpMetadata: { contentType: "application/gzip" } });
    return json({ key, size: obj.size });
  }

  if (request.method === "DELETE") {
    // Pruning may only remove old snapshots, so a leaked token can't wipe recent backups.
    if (key === LATEST_KEY) return json({ error: "latest.tar.gz cannot be deleted" }, 403);
    const head = await env.BACKUPS.head(key);
    if (!head) return json({ deleted: false }, 404);
    const minDays = Number(env.MIN_DELETE_AGE_DAYS || 14);
    const ageDays = (Date.now() - head.uploaded.getTime()) / 86_400_000;
    if (ageDays < minDays) return json({ error: `snapshots younger than ${minDays} days cannot be deleted` }, 403);
    await env.BACKUPS.delete(key);
    return json({ deleted: true });
  }

  return json({ error: "method not allowed" }, 405);
}

// Counts model calls per UTC day. One instance, so the count is exact under concurrency.
export class Budget extends DurableObject {
  async take(day, limit) {
    const key = `calls:${day}`;
    const used = (await this.ctx.storage.get(key)) ?? 0;
    if (limit > 0 && used >= limit) return { ok: false, used };
    await this.ctx.storage.put(key, used + 1);
    return { ok: true, used: used + 1 };
  }
}

function json(body, status = 200) {
  return new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json" } });
}
