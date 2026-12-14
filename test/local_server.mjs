// Runs the real worker.js locally for an end-to-end test:
//   node website/test/local_server.mjs <storage-folder> <port>
// The site folder is website/; storage is a folder standing in for R2; every
// request gets a valid Cloudflare Access token, as Access would add it.
import http from "node:http";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import worker from "../worker.js";
import { folderR2, accessKeys } from "./harness.mjs";

const here = path.dirname(fileURLToPath(import.meta.url));
const site = path.join(here, "..");
const [store, port = "8787"] = process.argv.slice(2);
const TEAM = "finingale.cloudflareaccess.com", AUD = "aud-local";
const { jwk, token } = await accessKeys();
const realFetch = globalThis.fetch;
globalThis.fetch = async (u, o) => String(u).includes("/cdn-cgi/access/certs")
  ? new Response(JSON.stringify({ keys: [jwk] })) : realFetch(u, o);
const now = Math.floor(Date.now() / 1000);
const tok = await token({ aud: [AUD], email: "rohan@finingale.com", exp: now + 86400, iss: `https://${TEAM}` });
const TYPES = { ".html": "text/html; charset=utf-8", ".csv": "text/csv", ".xlsx": "application/octet-stream", ".js": "text/javascript" };
const ASSETS = { async fetch(req) {
  let p = decodeURIComponent(new URL(req.url).pathname);
  if (p.endsWith("/")) p += "index.html";
  const f = path.join(site, p);
  if (!f.startsWith(site) || !fs.existsSync(f) || fs.statSync(f).isDirectory()) return new Response("not found", { status: 404 });
  return new Response(fs.readFileSync(f), { headers: { "content-type": TYPES[path.extname(f)] || "application/octet-stream" } });
} };
const env = { BRIEFS: folderR2(store), ASSETS, ACCESS_TEAM_DOMAIN: TEAM, ACCESS_AUD: AUD };

http.createServer(async (inc, out) => {
  const chunks = []; for await (const c of inc) chunks.push(c);
  const headers = new Headers(); for (const [k, v] of Object.entries(inc.headers)) headers.set(k, Array.isArray(v) ? v.join(",") : v);
  headers.set("Cf-Access-Jwt-Assertion", tok);
  const req = new Request(`http://localhost:${port}${inc.url}`, { method: inc.method, headers,
    body: ["GET", "HEAD"].includes(inc.method) ? undefined : Buffer.concat(chunks) });
  const res = await worker.fetch(req, env);
  out.writeHead(res.status, Object.fromEntries(res.headers));
  out.end(Buffer.from(await res.arrayBuffer()));
}).listen(Number(port), () => console.log(`listening on ${port}`));
