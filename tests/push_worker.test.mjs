// node tests/push_worker.test.mjs
// 구독 서버를 네트워크 없이 검증한다. 가짜 푸시 서비스가 받은 암호문을 브라우저처럼 풀어 본다.
import assert from "node:assert/strict";
import crypto from "node:crypto";
import { cleanSub, digest, handle, pick } from "../push/worker.js";
import { localDb } from "../push/local.mjs";

const ORIGIN = "https://drmoony.github.io", b64 = (b) => Buffer.from(b).toString("base64url");
const vapid = crypto.generateKeyPairSync("ec", { namedCurve: "P-256" });
const fresh = (more = {}) => ({ DB: localDb(), ORIGIN, SEND_KEY: "send-key-for-test", VAPID_JWK: JSON.stringify(vapid.privateKey.export({ format: "jwk" })), ...more });
let phones = 0;
function phone() {
  const ecdh = crypto.createECDH("prime256v1"); ecdh.generateKeys();
  const auth = crypto.randomBytes(16);
  return { ecdh, auth, token: b64(crypto.randomBytes(32)), endpoint: "https://web.push.apple.com/device-" + ++phones, keys: { p256dh: b64(ecdh.getPublicKey()), auth: b64(auth) } };
}
const hk = (salt, ikm, info, n) => Buffer.from(crypto.hkdfSync("sha256", ikm, salt, info, n));
function open(p, body) {
  body = Buffer.from(body);
  const salt = body.subarray(0, 16), pub = body.subarray(21, 21 + body[20]), data = body.subarray(21 + body[20]);
  assert.equal(body.readUInt32BE(16), 4096);
  const ikm = hk(p.auth, p.ecdh.computeSecret(pub), Buffer.concat([Buffer.from("WebPush: info\0"), p.ecdh.getPublicKey(), pub]), 32);
  const d = crypto.createDecipheriv("aes-128-gcm", hk(salt, ikm, "Content-Encoding: aes128gcm\0", 16), hk(salt, ikm, "Content-Encoding: nonce\0", 12));
  d.setAuthTag(data.subarray(-16));
  const plain = Buffer.concat([d.update(data.subarray(0, -16)), d.final()]);
  assert.equal(plain.at(-1), 2);
  return JSON.parse(plain.subarray(0, -1));
}
function call(env, method, path, { token, body, origin = ORIGIN, ip = "1.1.1.1" } = {}, post) {
  const headers = { "CF-Connecting-IP": ip };
  if (token) headers.Authorization = "Bearer " + token;
  if (origin) headers.Origin = origin;
  return handle(new Request("https://push.test" + path, { method, headers, body: body && (typeof body === "string" ? body : JSON.stringify(body)) }), env, post);
}
const reg = (env, p, more = {}, opt = {}) => call(env, "PUT", "/subs", { token: p.token, body: { endpoint: p.endpoint, keys: p.keys, favs: ["helio"], kinds: ["trade", "ask", "line"], ...more }, ...opt });
const code = async (res) => [res.status, (await res.json()).error];
const rows = async (env) => (await env.DB.prepare("SELECT * FROM subs ORDER BY id").all()).results;
const box = (status = 201) => { const got = []; return { got, post: async (url, init) => { got.push({ url, ...init }); if (status === "down") throw new Error("down"); return new Response(null, { status }); } }; };
const D = (n) => new Date(Date.now() + 9 * 3600e3 + n * 86400e3).toISOString().slice(0, 10);
const ev = (id, more = {}) => ({ id, kind: "trade", date: D(1), complex: "helio", watch: "helio-84", label: "헬리오시티", text: "헬리오시티 84㎡ 새 실거래 24억 " + id, ...more });
const send = (env, events, day = D(1), post, cursor) => call(env, "POST", "/send", { token: env.SEND_KEY, origin: null, body: { day, events, cursor } }, post);

// 받은 값 확인: 남의 서버 주소나 이상한 값은 받지 않는다
{
  const p = phone(), ok = { endpoint: p.endpoint, keys: p.keys, favs: ["helio", "helio"], kinds: ["ask"] };
  assert.equal(cleanSub(ok).favs, '["helio"]');
  for (const endpoint of ["http://web.push.apple.com/x", "https://evil.test/x", "https://web.push.apple.com.evil.test/x", "https://evilpush.apple.com.kr/", "https://notpush.apple.com/x", "https://web.push.apple.com:8443/x", "https://a@web.push.apple.com/x", "https://127.0.0.1/x", "", null, "https://web.push.apple.com/" + "x".repeat(1100)])
    assert.throws(() => cleanSub({ ...ok, endpoint }), { code: "endpoint" }, String(endpoint).slice(0, 60));
  for (const endpoint of ["https://fcm.googleapis.com/fcm/send/a", "https://updates.push.services.mozilla.com/wpush/v2/a", "https://wns2-sg2p.notify.windows.com/w/?token=a"]) assert.ok(cleanSub({ ...ok, endpoint }));
  assert.throws(() => cleanSub({ ...ok, keys: { p256dh: "AAAA", auth: p.keys.auth } }), { code: "keys" });
  assert.throws(() => cleanSub({ ...ok, keys: undefined }), { code: "keys" });
  assert.throws(() => cleanSub({ ...ok, favs: ["<b>"] }), { code: "favs" });
  assert.throws(() => cleanSub({ ...ok, favs: Array(61).fill("a") }), { code: "favs" });
  assert.throws(() => cleanSub({ ...ok, kinds: ["ads"] }), { code: "kinds" });
}
// 등록·고치기·지우기는 그 기기의 비밀값으로만 되고, 구독을 읽는 길은 없다
{
  const env = fresh(), a = phone(), b = phone();
  assert.equal((await reg(env, a)).status, 200);
  const [row] = await rows(env);
  assert.ok(!JSON.stringify(row).includes(a.token));
  assert.equal(row.created, D(0));
  assert.equal((await reg(env, a, { favs: ["els"], kinds: ["ask"] })).status, 200);
  assert.equal((await rows(env)).length, 1);
  assert.equal((await rows(env))[0].favs, '["els"]');
  assert.deepEqual(await code(await call(env, "GET", "/subs", { token: a.token })), [405, "method"]);
  assert.equal((await call(env, "DELETE", "/subs", { token: b.token })).status, 200);
  assert.equal((await rows(env)).length, 1); // 다른 비밀값으로는 지워지지 않는다
  assert.deepEqual(await code(await call(env, "DELETE", "/subs", {})), [401, "token"]);
  assert.deepEqual(await code(await reg(env, b, {}, { origin: "https://evil.test" })), [403, "origin"]);
  assert.deepEqual(await code(await call(env, "PUT", "/subs", { token: b.token, body: "x".repeat(9000) })), [413, "size"]);
  assert.deepEqual(await code(await call(env, "PUT", "/subs", { token: b.token, body: "{" })), [400, "json"]);
  const offCurve = Buffer.alloc(65, 7); offCurve[0] = 4;
  assert.deepEqual(await code(await reg(env, b, { keys: { p256dh: b64(offCurve), auth: b.keys.auth } })), [400, "keys"]);
  assert.equal((await reg(env, { ...a, token: b.token })).status, 200); // 같은 기기가 비밀값을 잃으면 줄이 늘지 않고 바뀐다
  assert.equal((await rows(env)).length, 1);
  assert.equal((await call(env, "DELETE", "/subs", { token: b.token })).status, 200);
  assert.equal((await rows(env)).length, 0);
  const pre = await call(env, "OPTIONS", "/subs", {});
  assert.equal(pre.status, 204);
  assert.equal(pre.headers.get("Access-Control-Allow-Origin"), ORIGIN);
}
// 마구 등록하기: 등록 코드, 전체 상한, 하루 횟수
{
  const env = fresh({ REGISTER_CODE: "maple-2027" }), p = phone();
  assert.deepEqual(await code(await reg(env, p)), [403, "code"]);
  assert.deepEqual(await code(await reg(env, p, { code: "nope" })), [403, "code"]);
  assert.equal((await reg(env, p, { code: "maple-2027" })).status, 200);
  assert.equal((await reg(env, p, { favs: [] })).status, 200); // 이미 등록한 기기는 코드를 다시 묻지 않는다
  for (let i = 0; i < 17; i++) assert.equal((await reg(env, phone(), { code: "guess" + i })).status, 403);
  assert.deepEqual(await code(await reg(env, phone(), { code: "maple-2027" })), [429, "limit"]);
  assert.equal((await reg(env, phone(), { code: "maple-2027" }, { ip: "2.2.2.2" })).status, 200);
  const keys = (await env.DB.prepare("SELECT key FROM hits").all()).results.map((r) => r.key).join();
  assert.ok(!keys.includes("1.1.1.1"));
  const small = fresh({ MAX_SUBS: "1" }), first = phone();
  assert.equal((await reg(small, first)).status, 200);
  assert.deepEqual(await code(await reg(small, phone())), [503, "full"]);
  assert.equal((await reg(small, { ...first, token: phone().token })).status, 200);
}
// 고르기와 묶기
{
  const row = { favs: '["helio","els"]', kinds: '["ask","line"]', seen: '["old"]', created: D(0) };
  const list = [ev("a"), ev("b", { kind: "ask" }), ev("c", { line: 250000 }), ev("old", { kind: "ask" }), ev("d", { kind: "ask", complex: "arteon" }), ev("e", { kind: "ask", date: D(0) }), ev("f", { kind: "line", line: 150000, complex: "els", label: "잠실엘스", watch: "els-84" })];
  assert.deepEqual(pick(row, list).map((e) => e.id), ["b", "c", "f"]);
  assert.deepEqual(pick({ ...row, kinds: '["trade"]' }, list).map((e) => e.id), ["a", "c"]);
  assert.deepEqual(digest([ev("a")]), { title: "헬리오시티 소식", body: "헬리오시티 84㎡ 새 실거래 24억 a", url: "./#open=helio-84", tag: "apt-daily" });
  const many = digest(["1", "2", "3", "4", "5", "6"].map((x) => ev(x, x > 3 ? { complex: "els", label: "잠실엘스", watch: "els-84" } : {})));
  assert.equal(many.title, "헬리오시티 외 1곳 소식");
  assert.deepEqual(many.body.split("\n").slice(-1), ["그 밖에 3건"]);
  assert.equal(many.url, "./#fav");
  assert.equal(digest(["1", "2", "3", "4"].map((x) => ev(x))).body.split("\n").length, 4);
}
// 아침 발송: 묶어서 한 건, 같은 날 다시 불러도 한 번, 같은 일은 다음 날에도 다시 가지 않는다
{
  const env = fresh(), p = phone(), none = phone(), m = box();
  await reg(env, p); await reg(env, none, { favs: ["arteon"] });
  assert.deepEqual(await code(await call(env, "POST", "/send", { token: "wrong", body: {} })), [401, "key"]);
  assert.deepEqual(await code(await send(env, [{ id: "x" }])), [400, "events"]);
  assert.deepEqual(await (await send(env, [ev("a"), ev("b")], D(1), m.post)).json(), { sent: 1, skipped: 1, removed: 0, failed: 0, next: "" });
  assert.equal(m.got.length, 1);
  const { url, headers, body, redirect } = m.got[0], msg = open(p, body);
  assert.equal(url, p.endpoint); assert.equal(redirect, "manual");
  assert.equal(msg.title, "헬리오시티 소식"); assert.equal(msg.body.split("\n").length, 2);
  const [, jwt, key] = /^vapid t=(.+), k=(.+)$/.exec(headers.Authorization), [h, c, sig] = jwt.split(".");
  assert.ok(crypto.verify("sha256", Buffer.from(h + "." + c), { key: vapid.publicKey, dsaEncoding: "ieee-p1363" }, Buffer.from(sig, "base64url")));
  const claims = JSON.parse(Buffer.from(c, "base64url"));
  assert.equal(claims.aud, "https://web.push.apple.com"); assert.ok(claims.exp - Date.now() / 1000 < 86400);
  assert.equal(Buffer.from(key, "base64url").length, 65);
  await send(env, [ev("a"), ev("b"), ev("c")], D(1), m.post);
  assert.equal(m.got.length, 1);
  await send(env, [ev("a"), ev("b")], D(2), m.post);
  assert.equal(m.got.length, 1); // 새 일이 없으면 보내지 않는다
  await send(env, [ev("b"), ev("z", { date: D(2) })], D(2), m.post);
  assert.equal(m.got.length, 2);
  assert.equal(open(p, m.got[1].body).body, "헬리오시티 84㎡ 새 실거래 24억 z");
  await reg(env, none, { favs: ["arteon", "helio"] }); // 뒤늦게 즐겨찾기해도 지난 일은 가지 않는다
  await send(env, [ev("a"), ev("b"), ev("z")], D(3), m.post);
  assert.equal(m.got.length, 2);
}
// 겹쳐 불러도 한 번, 실패하면 다음에 이어서, 끝난 구독은 지운다
{
  const env = fresh(), p = phone(), m = box();
  await reg(env, p);
  await Promise.all([send(env, [ev("a")], D(1), m.post), send(env, [ev("a")], D(1), m.post)]);
  assert.equal(m.got.length, 1);
  const down = box("down"), busy = box(503);
  assert.equal((await (await send(env, [ev("b")], D(2), down.post)).json()).failed, 1);
  assert.equal((await (await send(env, [ev("b")], D(2), busy.post)).json()).failed, 1);
  assert.equal((await (await send(env, [ev("b")], D(3), m.post)).json()).sent, 1);
  assert.equal((await (await send(env, [ev("c")], D(4), box(410).post)).json()).removed, 1);
  assert.equal((await rows(env)).length, 0);
}
// 여러 명이면 나눠 보내고 빠뜨리지 않는다
{
  const env = fresh(), m = box(), many = Array.from({ length: 19 }, phone);
  for (const [i, p] of many.entries()) await reg(env, p, {}, { ip: "3.3.3." + i });
  let cursor = "", calls = 0;
  do { cursor = (await (await send(env, [ev("a")], D(1), m.post, cursor)).json()).next; calls++; } while (cursor);
  assert.equal(calls, 3);
  assert.deepEqual(m.got.map((g) => g.url).sort(), many.map((p) => p.endpoint).sort());
}
// 시험 알림
{
  const env = fresh(), p = phone(), m = box();
  assert.deepEqual(await code(await call(env, "POST", "/subs/test", { token: p.token }, m.post)), [404, "none"]);
  await reg(env, p);
  for (let i = 0; i < 5; i++) assert.equal((await call(env, "POST", "/subs/test", { token: p.token }, m.post)).status, 200);
  assert.deepEqual(await code(await call(env, "POST", "/subs/test", { token: p.token }, m.post)), [429, "limit"]);
  assert.equal(open(p, m.got[0].body).tag, "apt-test");
}
console.log("push worker tests ok");
