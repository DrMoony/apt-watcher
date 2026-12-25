/* 새 화면을 먼저 받고, 받지 못할 때만 마지막으로 저장한 화면을 보여 준다. 아침 알림도 여기서 띄운다.
   drmoony.github.io의 다른 페이지와 저장 공간을 함께 쓰므로 이름이 aptwatch-로 시작하는 것만 다룬다. */
const CACHE = "aptwatch-1";
const SHELL = ["./", "manifest.webmanifest", "icon-192.png", "icon-512.png", "icon-maskable-512.png", "apple-touch-icon.png"];
const WAIT = 8000; // 이만큼 기다려도 새 화면이 오지 않으면 저장본을 먼저 보여 준다
const home = new URL("./", self.location.href).href;

self.addEventListener("install", (e) => {
  e.waitUntil(caches.open(CACHE).then((c) => c.addAll(SHELL)).then(() => self.skipWaiting()));
});
self.addEventListener("activate", (e) => {
  e.waitUntil(caches.keys().then((keys) => Promise.all(keys.filter((k) => k.startsWith("aptwatch-") && k !== CACHE).map((k) => caches.delete(k))))
    .then(() => self.clients.claim()));
});

async function savedPage() {
  const hit = await (await caches.open(CACHE)).match(home);
  if (!hit) return null;
  // 화면이 저장본인 줄 알고 기준 시각을 적을 수 있게 표시를 넣는다
  return new Response((await hit.text()).replace("<html ", '<html data-saved="1" '), { headers: { "Content-Type": "text/html; charset=utf-8" } });
}
async function page(event) {
  const fresh = fetch(home, { cache: "no-cache" }).then(async (res) => {
    if (!res.ok) throw new Error("HTTP " + res.status);
    const copy = res.clone();
    event.waitUntil(caches.open(CACHE).then((c) => c.put(home, copy)).catch(() => {}));
    return res;
  });
  event.waitUntil(fresh.catch(() => {})); // 저장본을 먼저 보여 줬어도 끝까지 받아 다음에 쓴다
  let timer;
  const late = new Promise((ok) => { timer = setTimeout(ok, WAIT); }).then(savedPage).then((r) => r || fresh);
  try { return await Promise.race([fresh, late]); }
  catch (e) { const r = await savedPage(); if (r) return r; throw e; }
  finally { clearTimeout(timer); }
}
async function asset(request) {
  try {
    const res = await fetch(request);
    if (!res.ok) throw new Error("HTTP " + res.status);
    await (await caches.open(CACHE)).put(request, res.clone());
    return res;
  } catch (e) {
    const hit = await caches.match(request, { cacheName: CACHE });
    if (hit) return hit;
    throw e;
  }
}
self.addEventListener("fetch", (e) => {
  const { request } = e, url = new URL(request.url), clean = url.origin + url.pathname;
  if (request.method !== "GET" || !url.href.startsWith(home)) return; // 지도 타일, KB, 알림 서버는 손대지 않는다
  if (clean === home || clean === home + "index.html") { if (request.mode === "navigate") e.respondWith(page(e)); return; }
  if (SHELL.some((f) => f !== "./" && clean === home + f)) e.respondWith(asset(request));
});

self.addEventListener("push", (e) => {
  let m = {};
  try { m = e.data.json(); } catch (err) { /* 내용을 못 읽어도 알림은 띄워야 한다 */ }
  e.waitUntil(self.registration.showNotification(m.title || "아파트 호가", {
    body: m.body || "관심 단지에 바뀐 일이 있어요.", icon: "icon-192.png", badge: "badge-96.png", lang: "ko",
    tag: m.tag || "apt-daily", renotify: true, data: { url: m.url || "./" },
  }));
});
self.addEventListener("notificationclick", (e) => {
  e.notification.close();
  let url = new URL(e.notification.data?.url || "./", home);
  if (!url.href.startsWith(home)) url = new URL(home);
  e.waitUntil((async () => {
    const open = (await self.clients.matchAll({ type: "window", includeUncontrolled: true })).find((c) => c.url.startsWith(home));
    if (!open) return self.clients.openWindow(url.href);
    open.postMessage({ link: url.hash });
    return open.focus();
  })());
});
