// node tests/sw.test.js
// 서비스워커를 브라우저 없이 돌려, 새 화면 먼저·안 되면 저장본 규칙과 알림 동작을 확인한다.
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const code = fs.readFileSync(path.join(__dirname, "../web/app/sw.js"), "utf8");
const HOME = "https://drmoony.github.io/apt-watcher/";
const PAGE = (v) => `<!doctype html>\n<html lang="ko">\n<body>${v}</body>`;

async function boot(net) {
  const on = {}, stores = new Map([["aptwatch-0", new Map()], ["other-site", new Map()]]), shown = [], opened = [], windows = [];
  const keyOf = (r) => new URL(typeof r === "string" ? r : r.url, HOME).href;
  const store = (name) => {
    if (!stores.has(name)) stores.set(name, new Map());
    const m = stores.get(name);
    return { put: async (r, res) => { m.set(keyOf(r), await res.text()); }, match: async (r) => m.has(keyOf(r)) ? new Response(m.get(keyOf(r))) : undefined,
      addAll: async (list) => { for (const u of list) { const res = await net.fetch(new URL(u, HOME).href); if (!res.ok) throw new Error("addAll"); m.set(new URL(u, HOME).href, await res.text()); } } };
  };
  const self = { location: { href: HOME + "sw.js" }, addEventListener: (k, f) => { on[k] = f; }, skipWaiting: async () => {},
    registration: { showNotification: async (title, o) => { shown.push({ title, ...o }); } },
    clients: { claim: async () => {}, matchAll: async () => windows, openWindow: async (u) => { opened.push(u); } } };
  const caches = { open: async (n) => store(n), keys: async () => [...stores.keys()], delete: async (n) => stores.delete(n), match: async (r, o) => store(o.cacheName).match(r) };
  vm.runInNewContext(code, { self, caches, URL, Response, Promise, fetch: (...a) => net.fetch(...a), setTimeout: (f) => setTimeout(f, 30), clearTimeout });
  const fire = async (type, e = {}) => {
    const waits = []; let answer;
    on[type]({ waitUntil: (p) => waits.push(p), respondWith: (p) => { answer = p; }, ...e });
    return { answer: answer && await answer, settled: Promise.allSettled(waits) };
  };
  const visit = (url = HOME, mode = "navigate", method = "GET") => fire("fetch", { request: { url, mode, method } });
  await (await fire("install")).settled; await (await fire("activate")).settled;
  return { fire, visit, stores, shown, opened, windows };
}
(async () => {
  const net = { v: "첫날", mode: "ok", asked: [] };
  net.fetch = async (r, init) => {
    net.asked.push([typeof r === "string" ? r : r.url, init?.cache]);
    if (net.mode === "off") throw new TypeError("offline");
    if (net.mode === "slow") await new Promise((ok) => setTimeout(ok, 90));
    return new Response(PAGE(net.v), { status: net.mode === "500" ? 500 : 200 });
  };
  const sw = await boot(net), text = async (r) => r.answer.text();
  assert.deepEqual([...sw.stores.keys()].sort(), ["aptwatch-1", "other-site"]); // 다른 페이지의 저장 공간은 지우지 않는다

  net.v = "둘째 날";
  let r = await sw.visit(HOME + "?x=1");
  assert.equal(await text(r), PAGE("둘째 날")); // 새 화면을 먼저, 표시 없이
  assert.deepEqual(net.asked.at(-1), [HOME, "no-cache"]);
  await r.settled;
  for (const mode of ["off", "500"]) {
    net.mode = mode;
    const t = await text(await sw.visit());
    assert.match(t, /<html data-saved="1" lang="ko">/); assert.match(t, /둘째 날/);
  }
  assert.equal(await text(await sw.visit(HOME + "icon-192.png", "no-cors")).then((t) => t.includes("첫날")), true);
  net.mode = "slow"; net.v = "셋째 날"; // 느리면 저장본을 먼저 보여 주고, 다 받은 것은 다음에 쓴다
  r = await sw.visit();
  assert.match(await text(r), /data-saved="1"[\s\S]*둘째 날/);
  await r.settled;
  net.mode = "off";
  assert.match(await text(await sw.visit()), /셋째 날/);
  for (const [url, mode, method] of [[HOME + "version.json", "cors"], ["https://api.kbland.kr/x", "cors"], ["https://drmoony.github.io/other/", "navigate"], [HOME, "navigate", "POST"], [HOME, "cors"]])
    assert.equal((await sw.visit(url, mode, method)).answer, undefined, url);

  await (await sw.fire("push", { data: { json: () => ({ title: "헬리오시티 소식", body: "가\n나", url: "./#fav", tag: "apt-daily" }) } })).settled;
  assert.equal(sw.shown[0].title, "헬리오시티 소식"); assert.equal(sw.shown[0].data.url, "./#fav");
  await (await sw.fire("push", { data: null })).settled;
  assert.equal(sw.shown[1].title, "아파트 호가"); // 내용이 비어도 알림은 띄운다
  const click = (url) => sw.fire("notificationclick", { notification: { close() {}, data: { url } } }).then((x) => x.settled);
  await click("./#open=helio-84"); await click("https://evil.test/");
  assert.deepEqual(sw.opened, [HOME + "#open=helio-84", HOME]);
  const got = []; sw.windows.push({ url: HOME, postMessage: (m) => got.push(m.link), focus: async () => got.push("focus") });
  await click("./#fav");
  assert.deepEqual(got, ["#fav", "focus"]);
  console.log("service worker tests ok");
})();
