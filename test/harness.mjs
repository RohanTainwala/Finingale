// Test helpers: an in-memory or folder-backed R2 bucket, and Cloudflare Access
// sign-in tokens signed with a local key pair.
import fs from "node:fs";
import path from "node:path";

export function memoryR2() {
  const m = new Map();
  return {
    _m: m,
    async get(k) { if (!m.has(k)) return null; const v = m.get(k);
      return { body: v.data, httpMetadata: v.meta, async text() { return new TextDecoder().decode(v.data); } }; },
    async put(k, data, opts = {}) { m.set(k, { data: typeof data === "string" ? new TextEncoder().encode(data) : new Uint8Array(data), meta: opts.httpMetadata || {} }); },
    async list({ prefix = "" } = {}) { return { objects: [...m.keys()].filter((k) => k.startsWith(prefix)).map((key) => ({ key })) }; },
    async delete(k) { m.delete(k); },
  };
}

export function folderR2(root) {
  const p = (k) => path.join(root, k);
  return {
    async get(k) { if (!fs.existsSync(p(k))) return null; const d = fs.readFileSync(p(k));
      return { body: d, httpMetadata: {}, async text() { return d.toString("utf8"); } }; },
    async put(k, data) { fs.mkdirSync(path.dirname(p(k)), { recursive: true });
      fs.writeFileSync(p(k), typeof data === "string" ? data : Buffer.from(data)); },
    async list({ prefix = "" } = {}) {
      const out = [];
      const walk = (d) => { if (!fs.existsSync(d)) return; for (const f of fs.readdirSync(d)) { const full = path.join(d, f);
        if (fs.statSync(full).isDirectory()) walk(full); else { const key = path.relative(root, full).split(path.sep).join("/"); if (key.startsWith(prefix)) out.push({ key }); } } };
      walk(root); return { objects: out };
    },
    async delete(k) { if (fs.existsSync(p(k))) fs.unlinkSync(p(k)); },
  };
}

const b64u = (buf) => Buffer.from(buf).toString("base64").replace(/=+$/, "").replace(/\+/g, "-").replace(/\//g, "_");

export async function accessKeys() {
  const kp = await crypto.subtle.generateKey({ name: "RSASSA-PKCS1-v1_5", modulusLength: 2048,
    publicExponent: new Uint8Array([1, 0, 1]), hash: "SHA-256" }, true, ["sign", "verify"]);
  const jwk = { ...(await crypto.subtle.exportKey("jwk", kp.publicKey)), kid: "test-kid", alg: "RS256", use: "sig" };
  async function token(claims) {
    const h = b64u(JSON.stringify({ alg: "RS256", kid: "test-kid", typ: "JWT" }));
    const p = b64u(JSON.stringify(claims));
    const sig = await crypto.subtle.sign("RSASSA-PKCS1-v1_5", kp.privateKey, new TextEncoder().encode(h + "." + p));
    return `${h}.${p}.${b64u(sig)}`;
  }
  return { jwk, token };
}
