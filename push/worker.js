/* 아파트 호가 아침 알림: 구독을 맡아 두고, 넘겨받은 "바뀐 일"을 골라 하루 한 번 보낸다.
   Cloudflare Worker + D1에서 돈다. 외부 라이브러리는 쓰지 않는다.

   PUT    /subs       등록하거나 고치기 (Authorization: Bearer 기기 비밀값)
   DELETE /subs       지우기           (같은 비밀값)
   POST   /subs/test  시험 알림        (같은 비밀값)
   POST   /send       아침 발송        (Authorization: Bearer SEND_KEY, GitHub Actions만 안다)
   구독을 읽는 주소는 없다.

   env: DB(D1), ORIGIN(대시보드 출처), VAPID_JWK, SEND_KEY, 선택 REGISTER_CODE, 선택 MAX_SUBS */

const PAGE = 8;          // 한 번에 보낼 구독 수. 무료 요금제의 실행당 CPU 10ms에 맞춘다
const MAX_BODY = 8192, MAX_SEND_BODY = 262144, MAX_FAVS = 60, SEEN_KEPT = 400, LINES = 4;
const LIMIT = { create: 20, update: 200, test: 5 };
const KINDS = ["trade", "ask", "line"];
const PUSH_HOSTS = [/^fcm\.googleapis\.com$/, /(^|\.)push\.services\.mozilla\.com$/, /(^|\.)push\.apple\.com$/, /(^|\.)notify\.windows\.com$/];

class Refuse extends Error { constructor(status, code) { super(code); this.status = status; this.code = code; } }
const utf8 = (s) => new TextEncoder().encode(s);
const b64u = (bytes) => btoa(String.fromCharCode(...new Uint8Array(bytes))).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
const unb64u = (s) => Uint8Array.from(atob(s.replace(/-/g, "+").replace(/_/g, "/")), (c) => c.charCodeAt(0));
const join = (...parts) => { const out = new Uint8Array(parts.reduce((n, p) => n + p.length, 0)); let at = 0; for (const p of parts) { out.set(p, at); at += p.length; } return out; };
const sha = async (s) => [...new Uint8Array(await crypto.subtle.digest("SHA-256", utf8(s)))].map((x) => x.toString(16).padStart(2, "0")).join("");
const koreaDay = () => new Date(Date.now() + 9 * 3600e3).toISOString().slice(0, 10);

/* ---------- 웹 푸시 (RFC 8291 암호화, RFC 8292 서명) ---------- */
async function hkdf(salt, ikm, info, length) {
  const key = await crypto.subtle.importKey("raw", ikm, "HKDF", false, ["deriveBits"]);
  return new Uint8Array(await crypto.subtle.deriveBits({ name: "HKDF", hash: "SHA-256", salt, info }, key, length * 8));
}
export async function encrypt(text, p256dh, auth) {
  const theirs = unb64u(p256dh);
  const pub = await crypto.subtle.importKey("raw", theirs, { name: "ECDH", namedCurve: "P-256" }, false, []);
  const mine = await crypto.subtle.generateKey({ name: "ECDH", namedCurve: "P-256" }, true, ["deriveBits"]);
  const minePub = new Uint8Array(await crypto.subtle.exportKey("raw", mine.publicKey));
  const shared = new Uint8Array(await crypto.subtle.deriveBits({ name: "ECDH", public: pub }, mine.privateKey, 256));
  const ikm = await hkdf(unb64u(auth), shared, join(utf8("WebPush: info\0"), theirs, minePub), 32);
  const salt = crypto.getRandomValues(new Uint8Array(16));
  const key = await crypto.subtle.importKey("raw", await hkdf(salt, ikm, utf8("Content-Encoding: aes128gcm\0"), 16), "AES-GCM", false, ["encrypt"]);
  const iv = await hkdf(salt, ikm, utf8("Content-Encoding: nonce\0"), 12);
  const body = new Uint8Array(await crypto.subtle.encrypt({ name: "AES-GCM", iv }, key, join(utf8(text), new Uint8Array([2]))));
  return join(salt, new Uint8Array([0, 0, 16, 0, minePub.length]), minePub, body);
}
async function vapid(endpoint, env) {
  const { kty, crv, x, y, d } = JSON.parse(env.VAPID_JWK);
  const key = await crypto.subtle.importKey("jwk", { kty, crv, x, y, d }, { name: "ECDSA", namedCurve: "P-256" }, false, ["sign"]);
  const part = (o) => b64u(utf8(JSON.stringify(o)));
  const claim = part({ typ: "JWT", alg: "ES256" }) + "." + part({ aud: new URL(endpoint).origin, exp: Math.floor(Date.now() / 1000) + 12 * 3600, sub: env.ORIGIN });
  const sign = await crypto.subtle.sign({ name: "ECDSA", hash: "SHA-256" }, key, utf8(claim));
  return `vapid t=${claim}.${b64u(sign)}, k=${b64u(join(new Uint8Array([4]), unb64u(x), unb64u(y)))}`;
}
/* "ok" 보냄, "gone" 구독이 끝남, "fail" 이번에는 못 보냄 */
async function deliver(row, message, env, post) {
  try {
    const res = await post(row.endpoint, {
      method: "POST", redirect: "manual", body: await encrypt(JSON.stringify(message), row.p256dh, row.auth),
      headers: { Authorization: await vapid(row.endpoint, env), "Content-Encoding": "aes128gcm", "Content-Type": "application/octet-stream", TTL: "43200", Urgency: "normal" },
    });
    return res.ok ? "ok" : res.status === 404 || res.status === 410 ? "gone" : "fail";
  } catch (e) { return "fail"; }
}

/* ---------- 받은 값 확인 ---------- */
export function cleanSub(b) {
  let url;
  try { url = new URL(b.endpoint); } catch (e) { throw new Refuse(400, "endpoint"); }
  // 아무 주소나 받으면 이 서버가 남의 서버로 요청을 보내는 도구가 된다
  if (b.endpoint.length > 1024 || url.protocol !== "https:" || url.port || url.username || url.password || !PUSH_HOSTS.some((h) => h.test(url.hostname))) throw new Refuse(400, "endpoint");
  const bytes = (v, n) => { try { return typeof v === "string" && unb64u(v).length === n; } catch (e) { return false; } };
  if (!bytes(b.keys?.p256dh, 65) || !bytes(b.keys?.auth, 16)) throw new Refuse(400, "keys");
  if (!Array.isArray(b.favs) || b.favs.length > MAX_FAVS || !b.favs.every((x) => typeof x === "string" && /^[a-z0-9-]{1,40}$/.test(x))) throw new Refuse(400, "favs");
  if (!Array.isArray(b.kinds) || !b.kinds.every((k) => KINDS.includes(k))) throw new Refuse(400, "kinds");
  return { endpoint: url.href, p256dh: b.keys.p256dh, auth: b.keys.auth, favs: JSON.stringify([...new Set(b.favs)]), kinds: JSON.stringify([...new Set(b.kinds)]) };
}
async function readJson(request, max) {
  if (Number(request.headers.get("Content-Length")) > max) throw new Refuse(413, "size");
  const text = await request.text();
  if (text.length > max) throw new Refuse(413, "size");
  try { const v = JSON.parse(text); if (v && typeof v === "object") return v; } catch (e) { /* 아래에서 거절 */ }
  throw new Refuse(400, "json");
}
const bearer = (request) => (request.headers.get("Authorization") || "").replace(/^Bearer /, "");
async function deviceId(request) {
  const token = bearer(request);
  if (!/^[A-Za-z0-9_-]{43}$/.test(token)) throw new Refuse(401, "token");
  return sha(token);
}
async function hit(env, key, max) {
  const day = koreaDay();
  const row = await env.DB.prepare("INSERT INTO hits (day, key, n) VALUES (?1, ?2, 1) ON CONFLICT (day, key) DO UPDATE SET n = n + 1 RETURNING n").bind(day, key).first();
  if (row.n === 1) await env.DB.prepare("DELETE FROM hits WHERE day < ?1").bind(day).run();
  if (row.n > max) throw new Refuse(429, "limit");
}

/* ---------- 구독 ---------- */
async function putSub(request, env) {
  const id = await deviceId(request), body = await readJson(request, MAX_BODY), s = cleanSub(body);
  await crypto.subtle.importKey("raw", unb64u(s.p256dh), { name: "ECDH", namedCurve: "P-256" }, false, []).catch(() => { throw new Refuse(400, "keys"); });
  const known = await env.DB.prepare("SELECT id FROM subs WHERE id = ?1").bind(id).first();
  // 새 등록만 접속 주소로 센다. 비밀값을 바꿔 가며 등록 코드를 맞혀 보는 것도 여기서 막힌다
  if (known) await hit(env, "u" + id, LIMIT.update);
  else {
    await hit(env, "c" + await sha([request.headers.get("CF-Connecting-IP"), env.SEND_KEY].join("|")), LIMIT.create);
    if (env.REGISTER_CODE && await sha(String(body.code || "")) !== await sha(env.REGISTER_CODE)) throw new Refuse(403, "code");
    const { n } = await env.DB.prepare("SELECT COUNT(*) AS n FROM subs WHERE endpoint != ?1").bind(s.endpoint).first();
    if (n >= Number(env.MAX_SUBS || 200)) throw new Refuse(503, "full");
  }
  // 같은 기기가 비밀값을 잃고 다시 등록하면 옛 줄을 바꿔 넣어 두 번 가지 않게 한다. 보낸 기록은 이어받는다
  const old = await env.DB.prepare("SELECT created, last_day, seen FROM subs WHERE id = ?1 OR endpoint = ?2 ORDER BY id = ?1 DESC LIMIT 1").bind(id, s.endpoint).first();
  await env.DB.batch([
    env.DB.prepare("DELETE FROM subs WHERE id = ?1 OR endpoint = ?2").bind(id, s.endpoint),
    env.DB.prepare("INSERT INTO subs (id, endpoint, p256dh, auth, favs, kinds, created, last_day, seen) VALUES (?1, ?2, ?3, ?4, ?5, ?6, ?7, ?8, ?9)")
      .bind(id, s.endpoint, s.p256dh, s.auth, s.favs, s.kinds, old?.created ?? koreaDay(), old?.last_day ?? "", old?.seen ?? "[]"),
  ]);
  return { ok: true };
}
async function deleteSub(request, env) {
  await env.DB.prepare("DELETE FROM subs WHERE id = ?1").bind(await deviceId(request)).run();
  return { ok: true };
}
async function testSub(request, env, post) {
  const id = await deviceId(request), row = await env.DB.prepare("SELECT * FROM subs WHERE id = ?1").bind(id).first();
  if (!row) throw new Refuse(404, "none");
  await hit(env, "t" + id, LIMIT.test);
  const r = await deliver(row, { title: "알림이 잘 와요", body: "바뀐 일이 있는 날 아침에 이렇게 알려 드려요.", url: "./", tag: "apt-test" }, env, post);
  if (r === "gone") await env.DB.prepare("DELETE FROM subs WHERE id = ?1").bind(id).run();
  if (r !== "ok") throw new Refuse(502, r);
  return { ok: true };
}

/* ---------- 아침 발송 ---------- */
export function pick(row, events) {
  const favs = new Set(JSON.parse(row.favs)), kinds = new Set(JSON.parse(row.kinds)), seen = new Set(JSON.parse(row.seen));
  return events.filter((e) => favs.has(e.complex) && !seen.has(e.id) && e.date > row.created &&
    (kinds.has(e.kind) || (e.line && kinds.has("line"))));
}
export function digest(events) {
  const places = [...new Map(events.map((e) => [e.complex, e.label])).values()], watches = new Set(events.map((e) => e.watch));
  const lines = events.slice(0, events.length > LINES ? LINES - 1 : LINES).map((e) => e.text);
  if (events.length > lines.length) lines.push(`그 밖에 ${events.length - lines.length}건`);
  return { title: places.length > 1 ? `${places[0]} 외 ${places.length - 1}곳 소식` : `${places[0]} 소식`, body: lines.join("\n"),
    url: watches.size === 1 ? "./#open=" + events[0].watch : "./#fav", tag: "apt-daily" };
}
async function sendAll(request, env, post) {
  if (!env.SEND_KEY || await sha(bearer(request)) !== await sha(env.SEND_KEY)) throw new Refuse(401, "key");
  const { day, events, cursor = "" } = await readJson(request, MAX_SEND_BODY);
  const text = (v, max) => typeof v === "string" && v.length > 0 && v.length <= max;
  if (!/^\d{4}-\d\d-\d\d$/.test(day) || typeof cursor !== "string" || !Array.isArray(events) ||
    !events.every((e) => text(e.id, 40) && text(e.date, 10) && text(e.complex, 40) && text(e.watch, 60) && text(e.label, 60) && text(e.text, 200) && KINDS.includes(e.kind))) throw new Refuse(400, "events");
  const { results } = await env.DB.prepare("SELECT * FROM subs WHERE id > ?1 ORDER BY id LIMIT ?2").bind(cursor, PAGE).all();
  const count = { sent: 0, skipped: 0, removed: 0, failed: 0 };
  for (const row of results) {
    if (row.last_day >= day) { count.skipped++; continue; }
    const mine = pick(row, events);
    // 고르지 않은 일도 "다룬 일"로 적는다. 나중에 즐겨찾기를 더해도 지난 일이 뒤늦게 가지 않게
    const seen = JSON.stringify([...new Set([...JSON.parse(row.seen), ...events.map((e) => e.id)])].slice(-SEEN_KEPT));
    if (!mine.length) {
      if (seen !== row.seen) await env.DB.prepare("UPDATE subs SET seen = ?2 WHERE id = ?1").bind(row.id, seen).run();
      count.skipped++; continue;
    }
    // 먼저 "오늘 보냄"으로 맡아 두어, 발송이 겹쳐 돌아도 한 번만 나간다
    const claim = await env.DB.prepare("UPDATE subs SET last_day = ?2, seen = ?3 WHERE id = ?1 AND last_day < ?2").bind(row.id, day, seen).run();
    if (!claim.meta.changes) { count.skipped++; continue; }
    const r = await deliver(row, digest(mine), env, post);
    if (r === "ok") count.sent++;
    else if (r === "gone") { await env.DB.prepare("DELETE FROM subs WHERE id = ?1 AND endpoint = ?2").bind(row.id, row.endpoint).run(); count.removed++; }
    else { await env.DB.prepare("UPDATE subs SET last_day = ?2, seen = ?3 WHERE id = ?1").bind(row.id, row.last_day, row.seen).run(); count.failed++; }
  }
  return { ...count, next: results.length === PAGE ? results.at(-1).id : "" };
}

export async function handle(request, env, post = (url, init) => fetch(url, init)) {
  const path = new URL(request.url).pathname, origin = request.headers.get("Origin");
  const cors = { "Access-Control-Allow-Origin": new URL(env.ORIGIN).origin, "Access-Control-Allow-Methods": "PUT, POST, DELETE",
    "Access-Control-Allow-Headers": "Authorization, Content-Type", "Access-Control-Max-Age": "86400", Vary: "Origin" };
  const reply = (status, body) => new Response(body == null ? null : JSON.stringify(body), { status, headers: { ...cors, "Content-Type": "application/json", "Cache-Control": "no-store" } });
  try {
    if (path === "/send" && request.method === "POST") return reply(200, await sendAll(request, env, post));
    if (path !== "/subs" && path !== "/subs/test") throw new Refuse(404, "path");
    if (origin !== new URL(env.ORIGIN).origin) throw new Refuse(403, "origin");
    if (request.method === "OPTIONS") return reply(204);
    if (path === "/subs/test" && request.method === "POST") return reply(200, await testSub(request, env, post));
    if (path === "/subs" && request.method === "PUT") return reply(200, await putSub(request, env));
    if (path === "/subs" && request.method === "DELETE") return reply(200, await deleteSub(request, env));
    throw new Refuse(405, "method");
  } catch (e) {
    if (e instanceof Refuse) return reply(e.status, { error: e.code });
    console.error("error", e?.name); // 구독 주소가 섞일 수 있어 내용은 적지 않는다
    return reply(500, { error: "server" });
  }
}
export default { fetch: (request, env) => handle(request, env) };
