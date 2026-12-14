// node website/test/worker.test.mjs
import assert from "node:assert/strict";
import worker from "../worker.js";
import { memoryR2, accessKeys } from "./harness.mjs";

const TEAM = "finingale.cloudflareaccess.com", AUD = "aud-123";
const { jwk, token } = await accessKeys();
const realFetch = globalThis.fetch;
let ghCalls = [];
globalThis.fetch = async (url, opts) => {
  url = String(url);
  if (url === `https://${TEAM}/cdn-cgi/access/certs`) return new Response(JSON.stringify({ keys: [jwk] }));
  if (url.startsWith("https://api.github.com/")) { ghCalls.push({ url, opts }); return new Response(null, { status: 204 }); }
  return realFetch(url, opts);
};
const now = Math.floor(Date.now() / 1000);
const good = await token({ aud: [AUD], email: "rohan@example.com", exp: now + 3600, iat: now, iss: `https://${TEAM}` });
const env = (extra = {}) => ({ BRIEFS: memoryR2(), ASSETS: { fetch: async () => new Response("asset") },
  ACCESS_TEAM_DOMAIN: TEAM, ACCESS_AUD: AUD, ...extra });
const req = (p, { method = "GET", tok = good, body, headers = {} } = {}) =>
  new Request("https://finingale.com" + p, { method, body, headers: { ...(tok ? { "Cf-Access-Jwt-Assertion": tok } : {}), ...headers } });
const call = async (e, p, o) => { const r = await worker.fetch(req(p, o), e); let j = null; try { j = await r.clone().json(); } catch {} return { r, j }; };
let n = 0; const t = async (name, fn) => { await fn(); n++; console.log("ok", name); };

await t("site pages still come from the assets", async () => {
  const r = await worker.fetch(req("/daily-scanner.html", { tok: null }), env());
  assert.equal(await r.text(), "asset");
});
await t("API refuses everything until sign-in is configured", async () => {
  const { r } = await call(env({ ACCESS_AUD: "" }), "/briefs/api/status");
  assert.equal(r.status, 503);
});
await t("no sign-in token -> 401", async () => {
  assert.equal((await call(env(), "/briefs/api/status", { tok: null })).r.status, 401);
});
await t("wrong audience, expired, wrong issuer, tampered -> 401", async () => {
  const bad = [
    await token({ aud: ["other"], email: "x", exp: now + 3600, iss: `https://${TEAM}` }),
    await token({ aud: [AUD], email: "x", exp: now - 10, iss: `https://${TEAM}` }),
    await token({ aud: [AUD], email: "x", exp: now + 3600, iss: "https://evil.cloudflareaccess.com" }),
    good.slice(0, -4) + "AAAA",
  ];
  for (const b of bad) assert.equal((await call(env(), "/briefs/api/status", { tok: b })).r.status, 401);
});
await t("token in the CF_Authorization cookie also works", async () => {
  const { r } = await call(env(), "/briefs/api/status", { tok: null, headers: { Cookie: `x=1; CF_Authorization=${good}` } });
  assert.equal(r.status, 200);
});
await t("status shows the signed-in user", async () => {
  const { j } = await call(env(), "/briefs/api/status");
  assert.equal(j.user, "rohan@example.com"); assert.equal(j.run_available, false);
});
await t("upload: CSV without a symbol column is rejected", async () => {
  const { r, j } = await call(env(), "/briefs/api/positions", { method: "POST", body: "account,stock\nA,B\n" });
  assert.equal(r.status, 400); assert.match(j.error, /symbol/);
});
await t("upload: good CSV is stored with its details", async () => {
  const e = env();
  const { r, j } = await call(e, "/briefs/api/positions", { method: "POST", body: "account,symbol\nA01,HDFCBANK\nA01,INFY\nA02,ITC\n", headers: { "x-filename": "eod.csv" } });
  assert.equal(r.status, 200); assert.equal(j.rows, 3); assert.equal(j.accounts, 2); assert.equal(j.stocks, 3);
  assert.equal(j.uploaded_by, "rohan@example.com");
  assert.ok(e.BRIEFS._m.has("positions/latest")); assert.ok(e.BRIEFS._m.has("positions/meta.json"));
  const { j: meta } = await call(e, "/briefs/api/positions"); assert.equal(meta.filename, "eod.csv");
  const dl = await worker.fetch(req("/briefs/api/positions?download=1"), e);
  assert.match(await dl.text(), /HDFCBANK/);
});
await t("upload: Excel file is accepted", async () => {
  const { r, j } = await call(env(), "/briefs/api/positions", { method: "POST", body: new Uint8Array([0x50, 0x4b, 3, 4, 0, 0]) });
  assert.equal(r.status, 200); assert.equal(j.type, "xlsx");
});
await t("upload: over 2 MB is rejected", async () => {
  const { r } = await call(env(), "/briefs/api/positions", { method: "POST", body: new Uint8Array(2 * 1024 * 1024 + 1).fill(65) });
  assert.equal(r.status, 413);
});
await t("upload history keeps the last 30", async () => {
  const e = env();
  for (let i = 0; i < 33; i++) await e.BRIEFS.put(`positions/history/2026-01-${String(i).padStart(2, "0")}.csv`, "x");
  await call(e, "/briefs/api/positions", { method: "POST", body: "account,symbol\nA,ITC\n" });
  assert.equal((await e.BRIEFS.list({ prefix: "positions/history/" })).objects.length, 30);
});
await t("files: only report files can be read", async () => {
  const e = env();
  await e.BRIEFS.put("reports/2026-11-04/Alpha-Fund.pdf", "%PDF-1.7");
  await e.BRIEFS.put("positions/latest", "secret");
  const ok = await worker.fetch(req("/briefs/api/file?key=" + encodeURIComponent("reports/2026-11-04/Alpha-Fund.pdf")), e);
  assert.equal(ok.status, 200); assert.equal(ok.headers.get("content-type"), "application/pdf");
  assert.match(ok.headers.get("content-disposition"), /attachment; filename="Alpha-Fund.pdf"/);
  for (const k of ["positions/latest", "reports/../positions/latest", "status.json", "reports/2026-11-04/../../x"])
    assert.equal((await worker.fetch(req("/briefs/api/file?key=" + encodeURIComponent(k)), e)).status, 404);
});
await t("files: HTML opens inline with a no-scripts policy", async () => {
  const e = env(); await e.BRIEFS.put("reports/2026-11-04/A.html", "<p>x</p>");
  const r = await worker.fetch(req("/briefs/api/file?view=1&key=" + encodeURIComponent("reports/2026-11-04/A.html")), e);
  assert.match(r.headers.get("content-disposition"), /^inline/); assert.match(r.headers.get("content-security-policy"), /default-src 'none'/);
});
await t("reports index", async () => {
  const e = env(); await e.BRIEFS.put("reports/index.json", JSON.stringify([{ date: "2026-11-04", accounts: [] }]));
  const { j } = await call(e, "/briefs/api/reports"); assert.equal(j[0].date, "2026-11-04");
});
await t("run now: off unless configured; starts the GitHub workflow when it is", async () => {
  assert.equal((await call(env(), "/briefs/api/run", { method: "POST" })).r.status, 501);
  ghCalls = [];
  const { r } = await call(env({ GH_TOKEN: "t", GH_REPO: "me/briefs" }), "/briefs/api/run", { method: "POST" });
  assert.equal(r.status, 200); assert.match(ghCalls[0].url, /me\/briefs\/actions\/workflows\/briefs-reports.yml\/dispatches/);
  assert.deepEqual(JSON.parse(ghCalls[0].opts.body).inputs, { force: "true" });
});
await t("unknown API route -> 404", async () => {
  assert.equal((await call(env(), "/briefs/api/nope")).r.status, 404);
});
console.log(`\n${n} tests passed`);
