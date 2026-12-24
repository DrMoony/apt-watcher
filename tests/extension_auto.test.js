// node tests/extension_auto.test.js
// 자동 기록 순서를 가짜 크롬 API로 돌려 본다: 단지를 하나씩 열고, 저장하고, 연속 실패 2번이면 멈춘다.
const assert = require("assert"), fs = require("fs"), path = require("path"), vm = require("vm");
const ext = path.join(__dirname, "..", "extension");

function boot({ watch, token = "t", failSave = false, local = null }) {
  const store = { watch, token }, alarms = {}, log = { windows: 0, tabs: [], removedTabs: [], removedWindows: [], puts: [], dispatches: 0, local: [] };
  let onAlarm, onMessage, nextTab = 100;
  const chrome = {
    storage: { local: {
      get: (defaults, cb) => cb(Object.assign({}, defaults, JSON.parse(JSON.stringify(Object.fromEntries(Object.keys(defaults).filter((k) => k in store).map((k) => [k, store[k]])))))),
      set: (obj, cb) => { Object.assign(store, JSON.parse(JSON.stringify(obj))); cb && cb(); },
    } },
    alarms: { create: (n, o) => { alarms[n] = o; }, clear: (n) => { delete alarms[n]; return Promise.resolve(true); }, onAlarm: { addListener: (f) => { onAlarm = f; } } },
    windows: { create: async ({ url }) => { log.windows++; const id = nextTab++; log.tabs.push({ id, url }); return { id: 1, tabs: [{ id }] }; }, remove: (id) => { log.removedWindows.push(id); return Promise.resolve(); } },
    tabs: { create: async ({ url }) => { const id = nextTab++; log.tabs.push({ id, url }); return { id }; }, remove: (id) => { log.removedTabs.push(id); return Promise.resolve(); } },
    runtime: { onMessage: { addListener: (f) => { onMessage = f; } } },
  };
  const ctx = { chrome, console, setTimeout, AbortController, TypeError, encodeURIComponent, TextEncoder, btoa: (s) => Buffer.from(s, "binary").toString("base64"), Promise, Date, Math, JSON, Object, Array, String, Error,
    fetch: async (url, opt) => {
      if (url.startsWith("http://127.0.0.1:8766")) {
        if (!local) throw new TypeError("연결 실패");
        if (url.endsWith("/watch")) return { ok: true, json: async () => ({ watch: local }) };
        assert.strictEqual(opt.headers["X-AW-Ext"], "1");
        log.local.push({ path: url.slice(21), body: JSON.parse(opt.body) });
        return { ok: true, json: async () => ({ ok: true, n: (JSON.parse(opt.body).articles || []).length }) };
      }
      if (/dispatches$/.test(url)) { log.dispatches++; return { status: 204, ok: true }; }
      log.puts.push({ url, body: JSON.parse(opt.body) });
      return failSave ? { ok: false, status: 401, text: async () => "" } : { ok: true, status: 201, text: async () => "" };
    } };
  ctx.self = ctx;
  ctx.importScripts = (...files) => files.forEach((f) => vm.runInContext(fs.readFileSync(path.join(ext, f), "utf8"), ctx));
  vm.createContext(ctx);
  vm.runInContext(fs.readFileSync(path.join(ext, "background.js"), "utf8"), ctx);
  const plain = (v) => (v === undefined ? v : JSON.parse(JSON.stringify(v))); // vm 안에서 만든 객체를 바깥 객체로
  const send = (msg, tabId) => new Promise((r) => { if (!onMessage(msg, { tab: tabId == null ? undefined : { id: tabId } }, (v) => r(plain(v)))) r(undefined); });
  const fire = async (name) => { assert.ok(alarms[name], `${name} 알람이 걸려 있어야 한다`); delete alarms[name]; await onAlarm({ name }); };
  return { store, alarms, log, send, fire };
}
const art = (id, price) => ({ id, price, area: 84.9, floor: "12", floors: 25, dong: "101동", desc: "세안고", tags: ["대단지"], dir: "남향" });
const curTab = (b) => b.store.run.current.tabId;

(async () => {
  // 1) 두 단지를 차례로 저장하고 대시보드 갱신은 끝에 한 번만 요청한다
  let b = boot({ watch: [{ no: "111", name: "가" }, { no: "222", name: "나" }] });
  assert.deepStrictEqual(await b.send({ type: "aw:start", source: "manual" }), { ok: true, total: 2 });
  assert.strictEqual(b.log.windows, 1);
  assert.ok(b.log.tabs[0].url.includes("/complexes/111?"));
  assert.deepStrictEqual(await b.send({ type: "aw:role" }, curTab(b)), { auto: true, want: ["가"], near: null, no: "111" });
  assert.deepStrictEqual(await b.send({ type: "aw:role" }, 9999), { auto: false, want: [], near: null, no: null }, "내가 연 탭이 아니면 자동으로 읽지 않는다");
  assert.strictEqual((await b.send({ type: "aw:start" })).ok, false, "도는 중에는 다시 시작하지 않는다");
  await b.send({ type: "aw:autoDone", snap: { url: "u", complexNo: "111", complexName: "가", articles: [art("1", 240000), art("2", 250000)], samples: [] }, complete: true }, curTab(b));
  assert.strictEqual(b.log.puts.length, 1);
  const saved = JSON.parse(Buffer.from(b.log.puts[0].body.content, "base64").toString("utf8"));
  assert.strictEqual(saved.version, 2); assert.strictEqual(saved.auto, true); assert.strictEqual(saved.complete, true);
  assert.strictEqual(saved.articles[0].desc, "세안고");
  assert.ok(/apt-watcher-asks\/contents\/asks\/\d{4}-\d\d-\d\d\/111-\d{6}\.json$/.test(b.log.puts[0].url));
  assert.deepStrictEqual(await b.send({ type: "aw:role" }, curTab(b)), { auto: false, want: [], near: null, no: null }, "끝난 탭은 다시 읽지 않는다");
  assert.ok(b.alarms["aw-next"].delayInMinutes >= 0.5);
  await b.fire("aw-next");
  assert.ok(b.log.tabs[1].url.includes("/complexes/222?"));
  assert.deepStrictEqual(b.log.removedTabs, [b.log.tabs[0].id], "앞 단지 탭은 닫는다");
  await b.send({ type: "aw:autoDone", snap: { url: "u", complexNo: "222", articles: [art("3", 200000)], samples: [] }, complete: false }, curTab(b));
  await b.fire("aw-next");
  assert.ok(b.log.tabs[2].url.includes("/complexes/222?"), "끝까지 못 읽은 단지는 맨 뒤에 한 번 더 연다");
  await b.send({ type: "aw:autoDone", snap: { url: "u", complexNo: "222", articles: [art("3", 200000)], samples: [] }, complete: false }, curTab(b));
  await b.fire("aw-next");
  assert.strictEqual(b.store.run, null, "두 번째도 덜 읽히면 더 되풀이하지 않는다");
  assert.deepStrictEqual(b.store.lastRun.results.map((r) => [r.no, r.ok, r.n, r.complete]), [["111", true, 2, true], ["222", true, 1, false], ["222", true, 1, false]]);
  assert.strictEqual(b.log.dispatches, 1); assert.strictEqual(b.store.lastRun.rebuilt, true);
  assert.deepStrictEqual(b.log.removedWindows, [1]);

  // 2) 매물을 못 읽거나 시간 초과가 연속 2번이면 남은 단지는 열지 않는다
  b = boot({ watch: [{ no: "1" }, { no: "2" }, { no: "3" }] });
  await b.send({ type: "aw:start" });
  await b.send({ type: "aw:autoDone", snap: { articles: [] } }, curTab(b));
  await b.fire("aw-next");
  await b.fire("aw-timeout");
  await b.fire("aw-next");
  assert.strictEqual(b.store.run, null);
  assert.strictEqual(b.log.tabs.length, 2);
  assert.strictEqual(b.store.lastRun.skipped, 1);
  assert.ok(b.store.lastRun.error.includes("연속 2번"));
  assert.strictEqual(b.log.dispatches, 0, "저장한 게 없으면 대시보드를 다시 만들지 않는다");

  // 3) 토큰이 거부되면 바로 멈춘다
  b = boot({ watch: [{ no: "1" }, { no: "2" }], failSave: true });
  await b.send({ type: "aw:start" });
  await b.send({ type: "aw:autoDone", snap: { articles: [art("1", 1)] } }, curTab(b));
  assert.strictEqual(b.store.run, null);
  assert.ok(b.store.lastRun.results[0].reason.includes("토큰"));

  // 4) 목록이나 토큰이 없으면 시작하지 않고 이유를 남긴다
  b = boot({ watch: [] });
  assert.strictEqual((await b.send({ type: "aw:start" })).ok, false);
  assert.ok(b.store.lastRun.error.includes("단지가 없습니다"));
  b = boot({ watch: [{ no: "1" }], token: "" });
  assert.ok((await b.send({ type: "aw:start" })).reason.includes("토큰"));

  // 5) 토큰 없이: 맥미니 서버의 목록으로 돌고, 단지번호를 모르면 검색 주소로 열어 찾는다
  b = boot({ watch: [], token: "", local: [{ id: "helio", name: "헬리오시티", no: null, query: "헬리오시티" }, { id: "els", name: "잠실엘스", no: "22627", query: "잠실엘스" }] });
  assert.deepStrictEqual(await b.send({ type: "aw:start", source: "schedule" }), { ok: true, total: 2 });
  assert.ok(b.log.tabs[0].url.startsWith("https://new.land.naver.com/search?sk=" + encodeURIComponent("헬리오시티")));
  await b.send({ type: "aw:autoDone", snap: { url: "u", complexNo: "111515", complexName: "헬리오시티", articles: [art("1", 250000)], samples: [] }, complete: true }, curTab(b));
  assert.strictEqual(b.log.local[0].path, "/snapshot");
  assert.strictEqual(b.log.local[0].body.watchId, "helio"); assert.strictEqual(b.log.local[0].body.complexNo, "111515");
  await b.fire("aw-next");
  assert.ok(b.log.tabs[1].url.includes("/complexes/22627?"));
  const diag = { read: { articles: 0, hasComplexName: false }, responses: [{ path: "/api/articles/22627", status: 200, articleListCount: 0 }] };
  await b.send({ type: "aw:autoDone", snap: { url: "u", complexNo: null, articles: [] }, diag }, curTab(b));
  await b.fire("aw-next");
  assert.strictEqual(b.store.run, null);
  assert.strictEqual(b.log.puts.length, 0, "GitHub에는 직접 쓰지 않는다");
  const done = b.log.local[b.log.local.length - 1];
  assert.strictEqual(done.path, "/done");
  assert.deepStrictEqual(done.body.results.map((r) => [r.no, r.ok]), [["111515", true], ["22627", false]]);
  assert.deepStrictEqual(done.body.results[1].diag, diag, "매물 0건이라 저장하지 않아도 실행 결과에는 진단을 남긴다");
  // 매물은 읽었지만 단지번호를 확인하지 못했으면 저장하지 않고 그 이유를 남긴다
  b = boot({ watch: [], token: "", local: [{ id: "g", name: "가", no: "111", query: "가" }] });
  await b.send({ type: "aw:start" });
  await b.send({ type: "aw:autoDone", snap: { url: "u", complexNo: null, articles: [] }, diag: { read: { articles: 0, otherArticles: 60, byRowNo: true } } }, curTab(b));
  assert.ok(b.store.run.results[0].reason.includes("60건"));
  assert.strictEqual(b.log.local.length, 0);
  // 지도 화면: 끝까지 못 읽었으면 저장하지 않고 이유를 남기고, 맨 뒤에서 한 번만 다시 읽는다. 다 읽었으면 저장한다
  const mapDone = (complete, why) => ({ type: "aw:autoDone", complete, snap: { url: "https://fin.land.naver.com/map", complexNo: null, complexName: "가", articles: [art("1", 240000)] }, diag: { read: { mapMode: true, rows: 1 }, list: { complete, why } } });
  b = boot({ watch: [], token: "", local: [{ id: "g", name: "가", no: "111", query: "가" }] });
  await b.send({ type: "aw:start" });
  await b.send(mapDone(false, "목록이 3쪽에서 멈췄습니다"), curTab(b));
  assert.ok(b.store.run.results[0].reason.includes("3쪽에서 멈췄습니다"));
  assert.strictEqual(b.log.local.length, 0);
  await b.fire("aw-next");
  await b.send(mapDone(true, null), curTab(b));
  assert.strictEqual(b.log.local[0].path, "/snapshot");
  assert.deepStrictEqual([b.log.local[0].body.complexNo, b.log.local[0].body.complexName, b.log.local[0].body.complete], ["111", "가", true]);
  await b.fire("aw-next");
  assert.strictEqual(b.store.run, null, "다시 읽기는 한 번뿐이다");
  // 대조용 실행: 정한 수만큼만 읽고, 저장하지 않고 실행 결과에만 남긴다
  b = boot({ watch: [], token: "", local: ["111", "222", "333"].map((no) => ({ id: no, name: no, no, query: no })) });
  assert.deepStrictEqual(await b.send({ type: "aw:start", source: "check", check: 2 }), { ok: true, total: 2 });
  await b.send(mapDone(true, null), curTab(b)); await b.fire("aw-next");
  await b.send(mapDone(true, null), curTab(b)); await b.fire("aw-next");
  assert.strictEqual(b.store.run, null);
  assert.deepStrictEqual(b.log.local.map((r) => r.path), ["/done"]);
  assert.deepStrictEqual(b.log.local[0].body.results.map((r) => [r.no, r.notSaved, r.articles.length]), [["111", true, 1], ["222", true, 1]]);
  // 검색으로 단지 페이지에 못 갔으면 실패로 남긴다
  b = boot({ watch: [], token: "", local: [{ id: "x", name: "없는단지", no: null, query: "없는단지" }] });
  await b.send({ type: "aw:start" });
  await b.send({ type: "aw:autoDone", snap: { url: "u", complexNo: null, articles: [] } }, curTab(b));
  assert.ok(b.store.run.results[0].reason.includes("찾지 못했습니다"));
  console.log("auto tests ok");
})().catch((e) => { console.error(e); process.exit(1); });
