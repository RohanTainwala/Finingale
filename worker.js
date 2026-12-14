// Finingale site Worker.
// Everything on finingale.com is served from the repository as before. This
// script only answers /briefs/api/*, the private Daily Position Brief area:
//
//   GET  /briefs/api/status              last collection, last reports, source health, sheet warnings
//   GET  /briefs/api/reports             report dates and files (newest first)
//   GET  /briefs/api/file?key=...        download one report file (add &view=1 to open in the browser)
//   GET  /briefs/api/positions           details of the last positions upload (&download=1 for the file)
//   POST /briefs/api/positions           upload the evening's positions (CSV or Excel)
//   POST /briefs/api/run                 make today's reports now (optional, needs GH_TOKEN and GH_REPO)
//
// Cloudflare Access protects /briefs at the edge. As a second lock, every API
// request must also carry a valid Access sign-in token; without the
// ACCESS_TEAM_DOMAIN and ACCESS_AUD settings the API refuses everything.

const MAX_UPLOAD = 2 * 1024 * 1024; // 2 MB is far more than any positions sheet
const KEY_RE = /^reports\/\d{4}-\d{2}-\d{2}\/[A-Za-z0-9._-]+$/;
const TYPES = { pdf: "application/pdf", html: "text/html; charset=utf-8", txt: "text/plain; charset=utf-8",
  zip: "application/zip", json: "application/json; charset=utf-8" };

export default {
  async fetch(request, env) {
    const url = new URL(request.url);
    if (!url.pathname.startsWith("/briefs/api/")) return env.ASSETS.fetch(request);
    try {
      const who = await verifyAccess(request, env);
      if (!who.ok) return json({ error: who.error }, who.status);
      const route = url.pathname.slice("/briefs/api/".length).replace(/\/$/, "");
      const m = request.method;
      if (m === "GET" && route === "status") return statusRoute(env, who);
      if (m === "GET" && route === "reports") return json((await readJson(env, "reports/index.json")) || []);
      if (m === "GET" && route === "file") return fileRoute(env, url);
      if (m === "GET" && route === "positions") return positionsInfo(env, url);
      if (m === "POST" && route === "positions") return uploadPositions(request, env, who);
      if (m === "POST" && route === "run") return runNow(env);
      return json({ error: "Not found" }, 404);
    } catch (e) {
      return json({ error: "Something went wrong on the server." }, 500);
    }
  },
};

// ---------------------------------------------------------------- helpers
function json(obj, status = 200) {
  return new Response(JSON.stringify(obj), { status, headers: {
    "content-type": "application/json; charset=utf-8", "cache-control": "no-store",
    "x-content-type-options": "nosniff" } });
}

async function readJson(env, key) {
  const o = await env.BRIEFS.get(key);
  if (!o) return null;
  try { return JSON.parse(await o.text()); } catch { return null; }
}

// ---------------------------------------------------------------- Cloudflare Access check
let certCache = { at: 0, keys: [] };

function b64urlBytes(s) {
  s = s.replace(/-/g, "+").replace(/_/g, "/");
  while (s.length % 4) s += "=";
  const bin = atob(s);
  return Uint8Array.from(bin, (c) => c.charCodeAt(0));
}
const b64urlJson = (s) => JSON.parse(new TextDecoder().decode(b64urlBytes(s)));

function tokenFrom(request) {
  const h = request.headers.get("Cf-Access-Jwt-Assertion");
  if (h) return h;
  const c = request.headers.get("Cookie") || "";
  const m = c.match(/(?:^|;\s*)CF_Authorization=([^;]+)/);
  return m ? m[1] : "";
}

async function accessKeys(team, force = false) {
  if (!force && certCache.keys.length && Date.now() - certCache.at < 3600_000) return certCache.keys;
  const r = await fetch(`https://${team}/cdn-cgi/access/certs`);
  if (!r.ok) throw new Error("certs " + r.status);
  certCache = { at: Date.now(), keys: (await r.json()).keys || [] };
  return certCache.keys;
}

export async function verifyAccess(request, env) {
  const team = String(env.ACCESS_TEAM_DOMAIN || "").replace(/^https?:\/\//, "").replace(/\/.*$/, "");
  if (!team || !env.ACCESS_AUD)
    return { ok: false, status: 503, error: "Sign-in is not set up yet (ACCESS_TEAM_DOMAIN and ACCESS_AUD)." };
  const token = tokenFrom(request);
  const parts = token.split(".");
  if (parts.length !== 3) return { ok: false, status: 401, error: "Please sign in." };
  let header, payload;
  try { header = b64urlJson(parts[0]); payload = b64urlJson(parts[1]); }
  catch { return { ok: false, status: 401, error: "Please sign in." }; }
  if (header.alg !== "RS256") return { ok: false, status: 401, error: "Please sign in." };
  let keys = await accessKeys(team);
  let jwk = keys.find((k) => k.kid === header.kid);
  if (!jwk) { keys = await accessKeys(team, true); jwk = keys.find((k) => k.kid === header.kid); }
  if (!jwk) return { ok: false, status: 401, error: "Please sign in again." };
  const key = await crypto.subtle.importKey("jwk", jwk, { name: "RSASSA-PKCS1-v1_5", hash: "SHA-256" }, false, ["verify"]);
  const good = await crypto.subtle.verify("RSASSA-PKCS1-v1_5", key, b64urlBytes(parts[2]),
    new TextEncoder().encode(parts[0] + "." + parts[1]));
  const aud = Array.isArray(payload.aud) ? payload.aud : [payload.aud];
  const now = Math.floor(Date.now() / 1000);
  if (!good || !aud.includes(env.ACCESS_AUD) || !(payload.exp > now) || payload.iss !== `https://${team}`)
    return { ok: false, status: 401, error: "Please sign in again." };
  return { ok: true, email: payload.email || "" };
}

// ---------------------------------------------------------------- routes
async function statusRoute(env, who) {
  const status = (await readJson(env, "status.json")) || {};
  const positions = (await readJson(env, "positions/meta.json")) || null;
  return json({ ...status, positions, user: who.email, run_available: !!(env.GH_TOKEN && env.GH_REPO) });
}

async function fileRoute(env, url) {
  const key = url.searchParams.get("key") || "";
  if (!KEY_RE.test(key) || key.includes("..")) return json({ error: "Not found" }, 404);
  const obj = await env.BRIEFS.get(key);
  if (!obj) return json({ error: "Not found" }, 404);
  const name = key.split("/").pop();
  const ext = name.split(".").pop().toLowerCase();
  const view = url.searchParams.get("view") === "1";
  const headers = {
    "content-type": TYPES[ext] || "application/octet-stream",
    "content-disposition": `${view ? "inline" : "attachment"}; filename="${name}"`,
    "cache-control": "private, no-store",
    "x-content-type-options": "nosniff",
  };
  if (ext === "html") headers["content-security-policy"] = "default-src 'none'; style-src 'unsafe-inline' https://fonts.googleapis.com; font-src https://fonts.gstatic.com; img-src data:";
  return new Response(obj.body, { headers });
}

async function positionsInfo(env, url) {
  if (url.searchParams.get("download") === "1") {
    const o = await env.BRIEFS.get("positions/latest");
    if (!o) return json({ error: "No positions uploaded yet." }, 404);
    const meta = (await readJson(env, "positions/meta.json")) || {};
    const ext = meta.type === "xlsx" ? "xlsx" : "csv";
    return new Response(o.body, { headers: {
      "content-type": ext === "xlsx" ? "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet" : "text/csv; charset=utf-8",
      "content-disposition": `attachment; filename="positions-latest.${ext}"`, "cache-control": "private, no-store" } });
  }
  return json((await readJson(env, "positions/meta.json")) || null);
}

function parseCsvHeaderAndRows(text) {
  const lines = text.replace(/^﻿/, "").split(/\r?\n/).filter((l) => l.trim() !== "");
  const split = (l) => l.split(",").map((c) => c.trim().replace(/^"|"$/g, "").toLowerCase());
  const head = lines.length ? split(lines[0]) : [];
  const rows = lines.slice(1).map((l) => l.split(",").map((c) => c.trim().replace(/^"|"$/g, "")));
  return { head, rows };
}

async function uploadPositions(request, env, who) {
  const len = Number(request.headers.get("content-length") || 0);
  if (len > MAX_UPLOAD) return json({ error: "That file is larger than 2 MB. A positions sheet should be much smaller." }, 413);
  const buf = new Uint8Array(await request.arrayBuffer());
  if (!buf.length) return json({ error: "The file is empty." }, 400);
  if (buf.length > MAX_UPLOAD) return json({ error: "That file is larger than 2 MB." }, 413);
  const isXlsx = buf[0] === 0x50 && buf[1] === 0x4b;
  const meta = { uploaded_at: new Date().toISOString(), uploaded_by: who.email, bytes: buf.length,
    type: isXlsx ? "xlsx" : "csv", filename: (request.headers.get("x-filename") || "").slice(0, 120) };
  if (!isXlsx) {
    let text;
    try { text = new TextDecoder("utf-8", { fatal: true }).decode(buf); }
    catch { return json({ error: "The file is not a CSV or Excel file." }, 400); }
    const { head, rows } = parseCsvHeaderAndRows(text);
    const si = head.indexOf("symbol"), ai = head.indexOf("account");
    if (si < 0) return json({ error: "The first row needs a 'symbol' column (and ideally 'account')." }, 400);
    meta.rows = rows.length;
    meta.accounts = new Set(rows.map((r) => (ai >= 0 ? r[ai] : "Desk") || "Desk")).size;
    meta.stocks = new Set(rows.map((r) => (r[si] || "").toUpperCase()).filter(Boolean)).size;
  }
  const ct = isXlsx ? "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet" : "text/csv";
  await env.BRIEFS.put("positions/latest", buf, { httpMetadata: { contentType: ct } });
  await env.BRIEFS.put(`positions/history/${meta.uploaded_at.replace(/[:.]/g, "-")}.${meta.type}`, buf,
    { httpMetadata: { contentType: ct } });
  await env.BRIEFS.put("positions/meta.json", JSON.stringify(meta), { httpMetadata: { contentType: "application/json" } });
  // keep the last 30 uploads
  const hist = await env.BRIEFS.list({ prefix: "positions/history/" });
  const keys = hist.objects.map((o) => o.key).sort();
  for (const k of keys.slice(0, Math.max(0, keys.length - 30))) await env.BRIEFS.delete(k);
  return json(meta);
}

async function runNow(env) {
  if (!env.GH_TOKEN || !env.GH_REPO) return json({ error: "Run now is not set up (GH_TOKEN and GH_REPO)." }, 501);
  const r = await fetch(`https://api.github.com/repos/${env.GH_REPO}/actions/workflows/${env.GH_WORKFLOW || "briefs-reports.yml"}/dispatches`, {
    method: "POST",
    headers: { "Authorization": `Bearer ${env.GH_TOKEN}`, "Accept": "application/vnd.github+json",
      "X-GitHub-Api-Version": "2022-11-28", "User-Agent": "finingale-briefs", "Content-Type": "application/json" },
    body: JSON.stringify({ ref: env.GH_BRANCH || "main", inputs: { force: "true" } }),
  });
  if (r.status === 204) return json({ ok: true });
  return json({ error: `GitHub did not start the run (status ${r.status}).` }, 502);
}
