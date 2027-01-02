// node tests/extension_diagnostics.test.js
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

function boot(href = "https://fin.land.naver.com/complexes/1312?b=A1&secret=page-value", storage = {}) {
  let message, role, done;
  const page = {};
  const finished = new Promise((resolve) => { done = resolve; });
  const location = new URL(href);
  const window = {
    addEventListener: (_, listener) => { message = listener; },
    postMessage: (data) => message({ source: window, data }),
    fetch: async (url, { status, body, reply = body }) => ({ url, status, clone: () => ({ text: async () => reply }) }),
  };
  class XMLHttpRequest {
    open() {}
    addEventListener(_, listener) { this.onEnd = listener; }
    send() { this.onEnd(); }
  }
  const chrome = { runtime: {
    onMessage: { addListener: () => {} },
    sendMessage: (msg, reply) => {
      if (msg.type === "aw:role") role = reply;
      if (msg.type === "aw:autoDone") done(JSON.parse(JSON.stringify(msg)));
    },
  } };
  const ctx = vm.createContext({
    window, XMLHttpRequest, location, chrome, URL, URLSearchParams, setTimeout: (fn) => setImmediate(fn),
    document: { querySelectorAll: (q) => (q.startsWith("button") ? page.buttons || [] : []), get scrollingElement() { if (page.onScroll) page.onScroll(); return null; } },
    sessionStorage: { getItem: (k) => storage[k] ?? null, setItem: (k, v) => { storage[k] = String(v); }, removeItem: (k) => { delete storage[k]; } },
  });
  for (const file of ["hook.js", "parse.js", "diagnose.js", "content.js"]) {
    vm.runInContext(fs.readFileSync(path.join(__dirname, "../extension", file), "utf8"), ctx);
  }
  return Object.assign(page, { window, XMLHttpRequest, finish: () => { role({ auto: true, no: "1312", want: ["가나 아파트"] }); return finished; } });
}

(async () => {
  let page = boot();
  for (let i = 0; i < 2; i++) {
    await page.window.fetch("/api/articles/1312?q=query-value", { status: 200, body: '{"articleList":[]}' });
  }
  const xhr = new page.XMLHttpRequest();
  Object.assign(xhr, { status: 403, responseType: "text", responseText: "<html>body-value</html>", responseURL: "https://fin.land.naver.com/api/complexes/1312?secret=xhr-value" });
  xhr.open("GET", "/api/complexes/1312");
  xhr.send();
  const empty = await page.finish();
  assert.equal(empty.diag.page.path, "/complexes/1312");
  assert.equal(empty.diag.page.complexNo, "1312");
  assert.equal(empty.diag.page.request.targetInPath, true);
  assert.equal(empty.diag.read.articles, 0);
  const list = empty.diag.kept.find((row) => row.path === "/api/articles/{target}");
  assert.deepEqual(list.topKeys, ["articleList"]);
  assert.equal(list.status, 200);
  assert.equal(list.articleListCount, 0);
  assert.equal(list.count, 2);
  const rejected = empty.diag.responses.find((row) => row.status === 403);
  assert.equal(rejected.path, "/api/complexes/{target}");
  assert.equal(rejected.bodyKind, "non-json");

  page = boot();
  await page.window.fetch("/api/articles/1312", { status: 200, body: '{"articleList":[{"articleNo":"1","price":100000}]}' });
  await page.window.fetch("/api/complexes/1312", { status: 200, body: '{"data":{"otherName":"body-value"}}' });
  await page.window.fetch("/api/complexes/overview/1312", { status: 200, body: '{"data":{"complexName":null,"hscpNm":""}}' });
  await page.window.fetch("/api/markers/1312", { status: 200, body: '[{"markerId":999,"complexName":"marker-name"}]' });
  const nameless = await page.finish();
  assert.equal(nameless.diag.read.articles, 1);
  assert.equal(nameless.diag.read.hasComplexName, false);
  assert.equal(nameless.snap.complexName, null);
  assert.equal(nameless.snap.samples, undefined);
  const missing = nameless.diag.responses.find((row) => row.path === "/api/complexes/{target}");
  assert.deepEqual(missing.topKeys, ["data"]);
  assert.deepEqual(missing.nameFields, []);
  assert.equal(missing.nameParsed, false);
  const blank = nameless.diag.kept.find((row) => row.path === "/api/complexes/overview/{target}");
  assert.deepEqual(blank.nameFields, ["complexName", "hscpNm"]);
  assert.equal(blank.nameParsed, false);
  assert.ok(!JSON.stringify([empty.diag, nameless.diag]).includes("-value"));
  assert.ok(!JSON.stringify(nameless.diag).includes("marker-name"));

  // 지도 화면: 시세 응답이 먼저 많이 와도 매물·단지 이름 응답은 남는다 (경로와 필드는 시험용으로 지어낸 것)
  page = boot("https://fin.land.naver.com/map?center=page-value");
  for (let i = 0; i < 40; i++) await page.window.fetch(`/front-api/v1/complex/price${String.fromCharCode(97 + i % 26)}${i}`, { status: 200, body: '{"result":{"priceField":"price-value"}}' });
  const item = (no, complexNumber, tradeType) => ({ info: { articleNumber: no, price: 100000, tradeType, realtorName: "realtor-value" }, place: { complexNumber, memo: "memo-value" } });
  const fetchList = (items, hasNextPage) => page.window.fetch("/front-api/v1/some/list?size=20", { status: 200, method: "POST", reply: JSON.stringify({ result: { list: items, hasNextPage, totalCount: 3, cursor: "cursor-value" } }), body: '{"filter":{"complexNumber":1312,"token":"token-value"}}' });
  await fetchList([item("a1", 1312, "A1"), item("a2", 999, "B1")], true);
  await fetchList([item("a3", null, "A1")], false);
  await page.window.fetch("/front-api/v1/etc/info", { status: 200, body: '{"result":{"title":"가나아파트","no":1312}}' });
  const map = await page.finish();
  assert.equal(map.diag.responses.length, 24);
  assert.equal(map.diag.responsesOmitted, 16);
  assert.equal(map.diag.responses[0].fields["result.priceField"], "string");
  const rows = map.diag.kept.find((row) => row.path === "/front-api/v1/some/list");
  assert.deepEqual(rows.rowsPerResponse, [2, 1]);
  assert.deepEqual(rows.rowPaths, { "result.list[].info": 3 });
  assert.deepEqual(rows.items, { target: 1, other: 1, none: 1 });
  assert.deepEqual(rows.complexIds, { "result.list[].place.complexNumber": { target: 1, other: 1, empty: 1 } });
  assert.deepEqual(rows.tradeTypes, { "result.list[].info.tradeType": { A1: 2, B1: 1 } });
  assert.deepEqual(rows.paging["result.hasNextPage"], { type: "boolean", first: true, last: false });
  assert.deepEqual(rows.paging["result.cursor"], { type: "string" });
  assert.equal(rows.itemFields["result.list[].place.memo"], "string");
  assert.ok(!("result.list[].info.realtorName" in rows.itemFields));
  assert.equal(rows.request.method, "POST");
  assert.deepEqual(rows.request.targetAt, { "body.filter.complexNumber": 2 });
  assert.equal(rows.request.fields["query.size"], "string");
  assert.deepEqual(map.diag.kept.find((row) => row.path === "/front-api/v1/etc/info").nameAt, { "result.title": 1 });
  assert.ok(!JSON.stringify(map.diag).includes("-value"));
  // 단지번호를 읽는 필드는 아직 정하지 않았으므로 한 건도 이 단지 매물로 넘기지 않는다
  assert.equal(map.snap.articles.length, 0);
  assert.equal(map.diag.read.otherArticles, 2);
  assert.equal(map.diag.read.byRowNo, true);

  // 매물에 번호와 매매 표시가 직접 적혀 있을 때만 받고, 주변 단지 이름은 쓰지 않는다
  page = boot("https://fin.land.naver.com/map");
  const flat = (articleNo, complexNo, tradeType) => ({ articleNo, price: 100000, complexNo, tradeType });
  await page.window.fetch("/api/x/list", { status: 200, body: JSON.stringify([flat("1", 1312, "A1"), flat("2", 999, "A1"), flat("3", null, "A1"), flat("4", 1312)]) });
  await page.window.fetch("/api/x/complex-other", { status: 200, body: '{"complexNo":999,"complexName":"옆단지"}' });
  const strict = await page.finish();
  assert.deepEqual(strict.snap.articles.map((a) => a.id), ["1"]);
  assert.equal(strict.snap.complexName, null);
  assert.equal(strict.complete, false);

  // 지도 화면: 단지 창의 매물 탭만 누르고, 이름은 단지 요약에서, 소속은 요청 번호로 확인한다
  const SUMMARY = (no, name, dealCount = 194) => ["/front-api/v1/complex/mapComplexSummaryInfo?complexNumber=" + no, { result: { complexInfo: { complexNumber: no, name }, articleCountInfoDto: { dealCount } } }];
  // 광고 응답에서 확인한 매물 모양
  const dto = (id, tradeType = "A1", extra = {}) => ({ articleNumber: String(id), dongName: "101동", tradeType, priceInfo: { dealPrice: 2450000000 }, spaceInfo: { exclusiveSpace: 84.9 }, floorDetailInfo: { targetFloor: "12", totalFloor: "25" }, realtorCount: 3, ...extra });
  const button = (text, attrs = {}, onClick = () => {}) => ({ textContent: text, tagName: attrs.tag || "BUTTON", clicks: 0,
    getAttribute: (k) => attrs[k] ?? null, getClientRects: () => (attrs.hidden ? [] : [1]), click() { this.clicks++; onClick(this); } });
  async function mapRun({ deal = 194, summary = SUMMARY(1312, "가나아파트", deal), asked = 1312, rows = () => [dto(1), dto(2, "B1")], grows = 0, last = true, total = null, extraButtons = [], tabAttrs = { role: "tab" } } = {}) {
    page = boot("https://fin.land.naver.com/map?layer=x");
    const post = (url, body) => page.window.postMessage({ __aw: 1, url, status: 200, method: "GET", body: JSON.stringify(body) });
    let next = 100, loads = 0;
    const listUrl = `/front-api/v1/complex/article/list?complexNumber=${asked}`;
    const tab = button("매물 194", tabAttrs, () => post(listUrl, { result: { list: rows(), hasNextPage: grows > 0 || !last, totalCount: total ?? rows().length + grows } }));
    page.buttons = [...extraButtons, tab];
    page.onScroll = () => { if (loads++ < grows) post(listUrl, { result: { list: [dto(next++)], hasNextPage: loads < grows || !last, totalCount: total ?? rows().length + grows } }); };
    if (summary) post(...summary);
    post("/front-api/v1/complex/asking-price?complexNumber=1312", { result: { 1: [{ articleNumber: 900, dealPrice: 1e9, tradeType: "A1" }] } });
    post("/front-api/v1/user/recentView", { result: [{ articleNumber: 901, price: 1e9, tradeType: "A1", complexNumber: 1312, complexName: "옆단지" }] });
    post("/front-api/v1/realtor/advertisement?complexNumber=1312", { result: [{ articleInfoList: [dto(902)] }] });
    return { tab, out: await page.finish() };
  }
  const ad = button("매물 문의"), call = button("전화하기"), away = button("매물", { tag: "A", href: "https://example.com/list" }), hidden = button("매물 10", { hidden: true });
  const sale = button("매매", { "aria-pressed": "false" }), group = button("동일매물 묶기", { role: "switch", "aria-checked": "true" });
  const agent = button("가나공인중개사"), phone = button("02-123-4567");
  let run = await mapRun({ grows: 9, deal: 10, extraButtons: [ad, call, away, hidden, sale, group, agent, phone] });
  assert.deepEqual([run.tab, ad, call, away, hidden, sale, group, agent].map((b) => b.clicks), [1, 0, 0, 0, 0, 0, 0, 0], "매물 탭 말고는 누르지 않는다");
  assert.equal(run.out.snap.complexName, "가나아파트");
  assert.deepEqual(run.out.snap.articles.map((a) => a.id), ["1", ...Array.from({ length: 9 }, (_, i) => String(100 + i))], "전세·요약·최근 본 단지·광고는 빠진다");
  const first = run.out.snap.articles[0];
  assert.deepEqual([first.price, first.area, first.floor, first.floors, first.dong], [245000, 84, "12", 25, "101동"]);
  assert.equal(run.out.complete, true);
  assert.deepEqual(run.out.diag.list, { complete: true, why: null, pages: 10, groups: 11, saleGroups: 10, unparsed: 0, hasNext: false, total: 11, dealCount: 10 });
  assert.equal(run.out.diag.rounds, 9);
  assert.deepEqual(run.out.diag.presses.map((p) => p.step), ["list"]);
  assert.deepEqual(run.out.diag.presses[0].newPaths, ["/front-api/v1/complex/article/list"]);
  assert.deepEqual(run.out.diag.switches, ["동일매물 묶기 [켜짐]"]);
  assert.ok(run.out.diag.buttons.includes("tab:매물 194") && run.out.diag.buttons.includes("button:매매 [꺼짐]"));
  assert.ok(!/중개사|123-4567/.test(JSON.stringify(run.out.diag)));
  const listRow = run.out.diag.kept.find((row) => row.path === "/front-api/v1/complex/article/list");
  assert.deepEqual(listRow.groupCounts, { "result.list[].realtorCount": { rows: 11, sum: 33 } });
  // 다 읽지 못했거나 묶음 수가 네이버 숫자와 다르면 완료가 아니고, 이유가 남는다
  run = await mapRun({ grows: 3, deal: 4, last: false });
  assert.equal(run.out.complete, false); assert.ok(run.out.diag.list.why.includes("4쪽에서 멈췄습니다"));
  assert.equal(run.out.diag.rounds, 17, "더 있다고 하는데 안 늘면 14번까지만 기다린다");
  run = await mapRun({ grows: 3, deal: 40 });
  assert.equal(run.out.complete, false); assert.ok(run.out.diag.list.why.includes("매매 40개"));
  run = await mapRun({ grows: 3, deal: 4, total: 60 });
  assert.equal(run.out.complete, false); assert.ok(run.out.diag.list.why.includes("전체 60개"));
  run = await mapRun({ grows: 3, deal: 6 });
  assert.equal(run.out.complete, true, "읽는 사이 한두 개가 바뀐 것은 허용한다");
  run = await mapRun({ deal: 1, rows: () => [dto(1), dto(2, "A1", { priceInfo: null })] });
  assert.equal(run.out.complete, false); assert.ok(run.out.diag.list.why.includes("읽지 못한 매물이 1건"));
  run = await mapRun({ grows: 400, deal: 401 });
  assert.equal(run.out.diag.list.pages, 150, "쪽 수 상한"); assert.equal(run.out.complete, false);
  // 요청이 다른 단지이거나, 응답에 다른 단지가 섞였거나, 이름이 같은 번호로 확인되지 않으면 받지 않는다
  assert.equal((await mapRun({ asked: 999 })).out.snap.articles.length, 0);
  assert.equal((await mapRun({ rows: () => [dto(1), dto(2, "A1", { complexNumber: 999 })] })).out.snap.articles.length, 0);
  for (const summary of [null, SUMMARY(999, "옆단지")]) {
    run = await mapRun({ summary });
    assert.equal(run.tab.clicks, 0, "단지 창을 확인하지 못하면 누르지 않는다");
    assert.equal(run.out.snap.complexName, null);
    assert.equal(run.out.snap.articles.length, 0);
  }
  // 지도 표시 스위치는 누르지 않고 상태만 남긴다. 탭은 같은 사이트 안의 링크면 누르고 주소 모양만 적는다
  const mapSwitch = button("매물", { role: "switch", "aria-checked": "true" });
  run = await mapRun({ extraButtons: [mapSwitch, button("고덕아르테온", { tag: "A", href: "/x" })], tabAttrs: { role: "tab", tag: "A", href: "/complexes/1312/list?tab=page-value", "aria-selected": "false" } });
  assert.deepEqual([mapSwitch.clicks, run.tab.clicks], [0, 1]);
  assert.deepEqual(run.out.diag.switches, ["매물 [켜짐]"]);
  assert.deepEqual(run.out.diag.tabLinks, [{ sameSite: true, newWindow: false, path: "/complexes/{target}/list", query: ["tab"], hasTarget: true }]);
  assert.equal(run.out.diag.countButton, "not-needed");
  assert.ok(!/page-value|아르테온/.test(JSON.stringify(run.out.diag)));
  for (const attrs of [{ role: "tab", tag: "A", href: "https://example.com/list" }, { role: "tab", tag: "A", href: "/list", target: "_blank" }]) {
    run = await mapRun({ tabAttrs: attrs });
    assert.equal(run.tab.clicks, 0, "다른 사이트나 새 창은 열지 않는다");
    assert.equal(run.out.diag.tabLinks.length, 1);
  }
  // 탭으로 안 열리면 매매 수가 단지 요약과 같은 버튼만 한 번 누른다
  const wrongCount = button("매매13"), alone = button("매매", { "aria-pressed": "false" });
  const count = button("매매194", {}, () => page.window.postMessage({ __aw: 1, url: "/front-api/v1/complex/article/list?complexNumber=1312", status: 200, body: JSON.stringify({ result: { list: [dto(7)] } }) }));
  run = await mapRun({ rows: () => [], extraButtons: [wrongCount, count] });
  assert.deepEqual([wrongCount.clicks, count.clicks, run.out.diag.countButton], [0, 1, "pressed"]);
  assert.deepEqual(run.out.snap.articles.map((a) => a.id), ["7"]);
  run = await mapRun({ rows: () => [], extraButtons: [wrongCount, alone] });
  assert.deepEqual([wrongCount.clicks, alone.clicks, run.out.diag.countButton], [0, 0, "none"]);

  // 2027-01-01·02 실패: 탭을 눌러도 목록이 안 열리고 지도에 뜬 매물 표시 몇 건만 왔다. 이 행 때문에 매매 버튼을 건너뛰면 안 된다
  const clusters = (ids) => page.window.postMessage({ __aw: 1, url: "/front-api/v1/article/map/articleClusters", status: 200, method: "POST", body: JSON.stringify({ result: { list: ids.map((id) => ({ articleNumber: id, price: 1e9, tradeType: "A1" })) } }) });
  const mapOnly = async (buttons) => {
    page = boot("https://fin.land.naver.com/map?layer=x");
    const tab = button("매물", { role: "tab" }, () => clusters(["p1", "p2"]));
    page.buttons = [tab, ...buttons];
    page.window.postMessage({ __aw: 1, url: SUMMARY(1312, "가나아파트", 2)[0], status: 200, body: JSON.stringify(SUMMARY(1312, "가나아파트", 2)[1]) });
    return { tab, out: await page.finish() };
  };
  const two = button("매매2", {}, () => page.window.postMessage({ __aw: 1, url: "/front-api/v1/complex/article/list?complexNumber=1312", status: 200, body: JSON.stringify({ result: { list: [dto(7), dto(8)], hasNextPage: false, totalCount: 2 } }) }));
  run = await mapOnly([two]);
  assert.deepEqual([run.tab.clicks, two.clicks, run.out.diag.countButton], [1, 1, "pressed"]);
  assert.deepEqual(run.out.diag.presses.map((p) => [p.step, p.rowsBefore, p.rowsAfter]), [["list", 0, 2], ["count", 2, 4]]);
  assert.deepEqual(run.out.snap.articles.map((a) => a.id), ["7", "8"], "지도에 뜬 매물 표시는 저장하지 않는다");
  assert.equal(run.out.complete, true);
  // 매매 버튼으로도 안 열리면 더 누르지 않고 이유를 남긴다
  const dead = button("매매2");
  run = await mapOnly([dead]);
  assert.deepEqual([run.tab.clicks, dead.clicks, run.out.snap.articles.length, run.out.complete], [1, 1, 0, false]);
  assert.ok(run.out.diag.list.why.includes("받지 못했습니다"));

  // 탭을 누르자 페이지가 새로 열린 경우: 앞 페이지에서 확인한 이름으로 이어서 읽고, 같은 탭을 다시 누르지 않는다
  const storage = {};
  page = boot("https://fin.land.naver.com/map", storage);
  const gone = new Promise((r) => { page.buttons = [button("매물", { role: "tab" }, r)]; });
  page.window.postMessage({ __aw: 1, url: SUMMARY(1312, "가나아파트")[0], status: 200, body: JSON.stringify(SUMMARY(1312, "가나아파트")[1]) });
  page.finish();
  await gone;
  const carried = { ...storage };
  assert.ok(carried["aw-map"]);
  const resume = async (store, items) => {
    page = boot("https://fin.land.naver.com/complexes/1312/list?q=page-value", store);
    const again = button("매물", { role: "tab" });
    page.buttons = [again];
    page.window.postMessage({ __aw: 1, url: "/front-api/v1/complex/article/list?complexNumber=1312", status: 200, body: JSON.stringify({ result: { list: items } }) });
    return { again, out: await page.finish() };
  };
  const store2 = { ...carried };
  run = await resume(store2, [dto(5), dto(6, "A1", { complexNumber: 1312 })]);
  assert.equal(run.again.clicks, 0);
  assert.deepEqual(run.out.snap.articles.map((a) => a.id), ["5", "6"]);
  assert.equal(run.out.snap.complexName, "가나아파트");
  assert.equal(run.out.complete, false);
  assert.equal(run.out.diag.read.mapMode, true);
  assert.equal(run.out.diag.presses.length, 1);
  assert.equal(run.out.diag.presses[0].reloaded, true);
  assert.deepEqual(run.out.diag.presses[0].movedTo, { path: "/complexes/{target}/list", query: ["q"], hasTarget: true });
  assert.ok(!/page-value|https:/.test(JSON.stringify(run.out.diag)));
  assert.equal(store2["aw-map"], undefined, "끝나면 진행 상태를 지운다");
  // 새 페이지에서도 다른 단지 매물은 받지 않는다
  run = await resume({ ...carried }, [dto(5), dto(6, "A1", { complexNumber: 999 })]);
  assert.equal(run.out.snap.articles.length, 0);

  // 매물 탭이 없으면 버튼 글자만 남기고 끝낸다
  page = boot("https://fin.land.naver.com/map");
  page.buttons = [button("시세")];
  page.window.postMessage({ __aw: 1, url: SUMMARY(1312, "가나아파트")[0], status: 200, body: JSON.stringify(SUMMARY(1312, "가나아파트")[1]) });
  const noTab = await page.finish();
  assert.deepEqual([noTab.diag.listTabs, noTab.diag.presses.length], [0, 0]);
  assert.deepEqual(noTab.diag.buttons, ["button:시세"]);
  console.log("extension diagnostics tests ok");
})().catch((e) => { console.error(e); process.exit(1); });
