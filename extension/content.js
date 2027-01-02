// 페이지에서 넘어온 응답을 모아 두었다가, 팝업이 물으면 돌려준다.
// 자동 기록 중에 열린 탭이면 매물 목록을 끝까지 내려 읽은 뒤 백그라운드에 넘긴다.
(() => {
  const state = { articles: new Map(), complexes: {}, samples: [], more: null, markers: {}, summaries: {}, rows: new Set(), paths: [], mapMode: false, lists: {} };
  const complexNoFromUrl = () => { const m = location.pathname.match(/complexes\/(\d+)/); return m ? m[1] : null; };
  const unreadBodyKinds = new Set(["unread", "oversize", "non-json", "empty"]);
  // 진단은 자동 기록 탭에서만 남긴다. 요청한 단지번호를 백그라운드가 알려 줄 때까지 응답을 잠시 모아 둔다
  let log = null, waiting = [];
  function recordResponse(data, json, shape) {
    try { state.paths.push(AWDiag.cleanPath(new URL(data.responseUrl || data.url, location.href).pathname)); } catch (e) {}
    if (log) log.add(data, json, shape, location.href);
    else if (waiting && waiting.length < 200) waiting.push([data, json, shape]);
  }
  function startLog(role) {
    if (role && role.auto) {
      log = AWDiag.createLog({ target: role.no || null, names: role.want || [] });
      for (const [data, json, shape] of waiting) log.add(data, json, shape, location.href);
    }
    waiting = null;
  }

  window.addEventListener("message", (e) => {
    if (e.source !== window || !e.data || e.data.__aw !== 1) return;
    if (typeof e.data.body !== "string") {
      const bodyKind = unreadBodyKinds.has(e.data.bodyKind) ? e.data.bodyKind : "unread";
      recordResponse(e.data, null, { bodyKind });
      return;
    }
    let json;
    try { json = JSON.parse(e.data.body); }
    catch (err) { recordResponse(e.data, null, { bodyKind: "invalid-json" }); return; }
    if (!json || typeof json !== "object") { recordResponse(e.data, null, { bodyKind: "non-json" }); return; }
    const urlNo = complexNoFromUrl();
    const markers = /markers/.test(e.data.url);
    const shape = { bodyKind: Array.isArray(json) ? "json-array" : "json-object" };
    // 지도에 뜬 단지 표시(이름→번호). 검색이 단지 화면으로 넘어가지 않을 때 번호를 찾는 데 쓴다
    if (markers && Array.isArray(json)) for (const m of json) if (m && m.markerId && m.complexName) state.markers[m.complexName] = String(m.markerId);
    let reqUrl = null;
    try { reqUrl = new URL(e.data.url, location.href); } catch (err) {}
    const path = reqUrl ? reqUrl.pathname : "", skip = AW.isNotListing(path);
    const summary = AW.extractSummary(path, json);
    if (summary) state.summaries[summary.no] = summary;
    const page = AW.extractListPage(path, json);
    const arts = skip ? [] : page ? page.groups.flatMap((g) => g.articles) : AW.extractArticles(json, shape);
    if (skip) shape.notListing = true;
    else for (const id of AW.rowIds(json)) state.rows.add(id);
    // 요청이 한 단지만 물었고 응답에 다른 단지번호가 없으면, 행에 번호가 없어도 그 단지 매물로 볼 근거가 된다
    let reqNo = null;
    if ((arts.length || page) && reqUrl) {
      const asked = AW.complexNos(AWDiag.requestParts(reqUrl, e.data.requestBody));
      if (asked.size === 1 && [...AW.complexNos(json)].every((n) => asked.has(n))) reqNo = [...asked][0];
    }
    if (page && reqNo) {
      const list = state.lists[reqNo] = state.lists[reqNo] || { pages: 0, seen: new Set(), groups: 0, saleGroups: 0, unparsed: 0, hasNext: null, total: null };
      list.pages++; list.hasNext = page.hasNext; list.total = page.total ?? list.total;
      for (const g of page.groups) {
        if (g.ids.length && g.ids.some((id) => list.seen.has(id))) continue; // 읽는 사이 순서가 밀려 다시 나온 묶음
        for (const id of g.ids) list.seen.add(id);
        list.groups++; list.unparsed += g.unparsed;
        if (g.articles.length) list.saleGroups++;
      }
    }
    for (const a of arts) {
      a.reqNo = reqNo;
      a.rowNo = a.complexNo; // 매물 응답에 직접 적혀 있던 번호
      a.complexNo = a.complexNo || urlNo;
      state.articles.set(a.id, a);
    }
    if (arts.length && json && typeof json.isMoreData === "boolean") state.more = json.isMoreData;
    // 지도 표시용 응답에는 주변 단지 이름이 들어 있어서 단지 이름으로 쓰지 않는다
    const cx = markers || skip ? null : AW.extractComplex(json, shape);
    if (cx && (cx.no || /\/complexes\/(overview\/)?\d+/.test(e.data.url))) state.complexes[cx.no || urlNo || "?"] = cx.name;
    shape.articleListCount = Array.isArray(json.articleList) ? json.articleList.length : null;
    shape.parsedArticles = arts.length;
    if (!markers) shape.nameParsed = !!cx;
    recordResponse(e.data, json, shape);
    if ((arts.length || cx) && state.samples.length < 8 && !markers) {
      state.samples.push({ url: e.data.url.split("?")[0], body: AW.redact(json) });
    }
  });

  // target: 자동 기록이 요청한 단지번호. 주소에 번호가 없는 지도 화면에는 주변 단지가 섞일 수 있어서,
  // 매매 표시가 있고, 그 번호가 매물에 직접 적혔거나 그 단지만 물은 응답에서 온 것만 이 단지 매물로 본다.
  // 뒤의 경우는 단지 요약에서 같은 번호로 이름까지 확인됐을 때만 인정한다. 이름도 단지 요약에서만 읽는다.
  function snapshot(includeSamples = true, target = null) {
    const no = complexNoFromUrl(), strict = target && (!no || state.mapMode), named = strict ? state.summaries[target] : null;
    const all = [...state.articles.values()];
    const mine = strict ? all.filter((a) => a.sale && (a.rowNo ? a.rowNo === String(target) : !!named && a.reqNo === String(target))) : no ? all.filter((a) => a.complexNo === no) : all;
    return { url: location.href.split("#")[0], complexNo: no, complexName: strict ? (named ? named.name : null) : no ? (state.complexes[no] || null) : (Object.values(state.complexes)[0] || null),
             articles: mine, otherCount: all.length - mine.length, samples: includeSamples ? state.samples : undefined,
             nearby: Object.fromEntries(Object.entries(state.markers).slice(0, 80)) };
  }

  chrome.runtime.onMessage.addListener((msg, _sender, reply) => {
    if (msg && msg.type === "aw:get") reply(snapshot());
    else if (msg && msg.type === "aw:reset") { state.articles.clear(); state.samples = []; state.more = null; reply(true); }
    return false;
  });

  // ---- 자동 기록 ----
  const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
  // 세로로 스크롤되는 영역을 모두 끝까지 내린다 (매물 목록이 어느 영역인지 화면 구조에 기대지 않으려고)
  function scrollDown() {
    const root = document.scrollingElement;
    if (root) root.scrollTop = root.scrollHeight;
    for (const el of document.querySelectorAll("div, ul, section")) {
      if (el.scrollHeight - el.clientHeight < 40) continue;
      const oy = getComputedStyle(el).overflowY;
      if (oy === "auto" || oy === "scroll") el.scrollTop = el.scrollHeight;
    }
  }
  const GROUP_TEXT = /(동일|중복)\s*매물\s*(묶|합)/;
  // "동일매물 묶기"가 켜져 있으면 같은 동 매물이 한 줄로 합쳐져 매물별 가격이 사라지므로 끈다
  function ungroup() {
    for (const lb of document.querySelectorAll("label")) {
      if (!GROUP_TEXT.test(lb.textContent)) continue;
      const inp = (lb.htmlFor && document.getElementById(lb.htmlFor)) || lb.querySelector("input") || lb.previousElementSibling;
      if (!inp || inp.type !== "checkbox") return "noinput";
      if (!inp.checked) return "already";
      lb.click();
      return "off";
    }
    return "nolabel";
  }
  // ---- 지도 화면(fin.land /map) ----
  const LIST_TEXT = /^(단지\s*)?매물\s*\(?[\d,]*\+?\)?\s*(건|개)?$/;
  const onMap = () => !complexNoFromUrl() && /^\/map\/?$/.test(location.pathname);
  const label = (el) => String(el.textContent || (el.getAttribute && el.getAttribute("aria-label")) || "").replace(/\s+/g, " ").trim();
  const roleOf = (el) => (el.getAttribute("role") || el.tagName || "").toLowerCase();
  function controls() {
    return [...document.querySelectorAll('button, a, [role="tab"], [role="button"], [role="switch"], [role="checkbox"], [role="radio"]')]
      .filter((el) => el.getClientRects().length && !el.disabled);
  }
  // 켜져 있는지: 화면이 알려 주지 않으면 null. 모르는 상태에서 누르면 거꾸로 꺼질 수 있어서 누르지 않는다
  function isOn(el) {
    for (const k of ["aria-selected", "aria-pressed", "aria-checked"]) { const v = el.getAttribute(k); if (v === "true" || v === "false") return v === "true"; }
    return null;
  }
  const isSwitch = (el) => /^(switch|checkbox|radio)$/.test(roleOf(el));
  const linkOf = (el) => { const h = el.tagName === "A" ? el.getAttribute("href") : null; try { return h ? new URL(h, location.href) : null; } catch (e) { return null; } };
  // 눌러도 되는 것: 글자가 정확히 맞는 버튼이나 탭. 링크는 탭이면 같은 사이트 안, 아니면 같은 화면 안에서만 허용하고 새 창은 뺀다
  function pressable(re) {
    return controls().filter((el) => {
      if (!re.test(label(el)) || el.getAttribute("target") === "_blank") return false;
      if (el.tagName !== "A" || !el.getAttribute("href")) return true;
      const u = linkOf(el);
      return !!u && u.origin === location.origin && (roleOf(el) === "tab" || u.pathname === location.pathname);
    });
  }
  // 주소는 경로와 쿼리 필드 이름만 남긴다
  const urlShape = (u, target) => ({ path: AWDiag.cleanPath(u.pathname, target), query: [...new Set([...u.searchParams.keys()])].slice(0, 20), hasTarget: AW.complexNos(AWDiag.requestParts(u)).has(String(target)) || u.pathname.split("/").includes(String(target)) });
  // 중개사 이름과 전화번호처럼 보이는 글자는 남기지 않는다. 링크에는 최근 본 단지 이름이 섞여 있어서 뺀다
  const shortText = (el) => { const t = label(el); return t && t.length <= 12 && !/중개|공인|부동산|대표|\d{2,4}-\d{3,4}/.test(t) ? t : null; };
  const onText = (el) => { const on = isOn(el); return on === null ? "" : on ? " [켜짐]" : " [꺼짐]"; };
  function buttonTexts() {
    const out = new Set();
    for (const el of controls()) {
      const t = roleOf(el) !== "a" && shortText(el);
      if (t) out.add(`${roleOf(el)}:${t}${onText(el)}`);
      if (out.size >= 60) break;
    }
    return [...out];
  }
  // 지도 표시 스위치는 읽기만 하고 누르지 않는다
  const switchStates = () => controls().filter((el) => isSwitch(el) && shortText(el)).slice(0, 20).map((el) => `${shortText(el)}${onText(el) || " [모름]"}`);
  const showArticles = () => { const v = new URLSearchParams(location.search).get("showArticles"); return v === null || /^(true|false)$/.test(v) ? v : "기타"; };

  // 누르면 페이지가 새로 열려 이 스크립트가 처음부터 다시 돌 수 있다. 누르기 전에 진행 상태를 탭 안(sessionStorage)에 적어 두고 이어서 읽는다
  const MAP_KEY = "aw-map";
  function loadMapRun(target) {
    try {
      const v = JSON.parse(sessionStorage.getItem(MAP_KEY) || "null");
      return v && target && v.target === String(target) && Date.now() - v.at < 10 * 60e3 ? v : null;
    } catch (e) { return null; }
  }
  // 단지 매물 목록이 열렸는지. 지도에 뜬 매물 표시(articleClusters)도 행으로 세어지므로 행 수로 판단하지 않는다
  const listOpened = (target) => !!(state.lists[target] && state.lists[target].groups);
  async function settlePress(diag, entry, target, from, old) {
    for (let i = 0; i < 16 && !listOpened(target); i++) await sleep(500);
    await sleep(1000);
    entry.rowsAfter = state.rows.size;
    entry.newPaths = [...new Set(state.paths.slice(from))].filter((p) => !old.has(p)).slice(0, 30);
    if (location.href !== entry.href) entry.movedTo = urlShape(new URL(location.href), target);
    delete entry.href;
  }
  async function press(diag, target, step, el) {
    const from = state.paths.length, old = new Set(state.paths);
    const entry = { step, text: label(el).slice(0, 20), role: roleOf(el), rowsBefore: state.rows.size, href: location.href };
    diag.presses.push(entry);
    sessionStorage.setItem(MAP_KEY, JSON.stringify({ target: String(target), at: Date.now(), step, summary: state.summaries[target], diag }));
    el.click();
    await settlePress(diag, entry, target, from, old);
  }
  const STEPS = ["list", "count"];
  const MAX_PAGES = 150, MAX_READ_MS = 8 * 60e3; // 한 단지에서 읽는 쪽 수와 시간의 상한
  // 단지 매물 목록을 끝까지 읽었는지. 아니면 이유를 why에 적는다
  function listStatus(target) {
    const l = state.lists[target], s = state.summaries[target];
    if (!l) return { complete: false, why: "단지 매물 목록 응답을 받지 못했습니다" };
    const near = (a, b) => Math.abs(a - b) <= Math.max(2, Math.ceil(b * 0.02)); // 읽는 사이 매물이 오르내릴 수 있다
    const deal = s ? s.dealCount : null;
    const why = l.hasNext !== false ? `목록이 ${l.pages}쪽에서 멈췄습니다`
      : l.unparsed ? `가격이나 거래 유형을 읽지 못한 매물이 ${l.unparsed}건 있습니다`
      : l.total == null || !near(l.groups, l.total) ? `읽은 묶음 ${l.groups}개가 전체 ${l.total}개와 다릅니다`
      : deal == null || !near(l.saleGroups, deal) ? `읽은 매매 묶음 ${l.saleGroups}개가 네이버의 매매 ${deal}개와 다릅니다` : null;
    return { complete: !why, why, pages: l.pages, groups: l.groups, saleGroups: l.saleGroups, unparsed: l.unparsed, hasNext: l.hasNext, total: l.total, dealCount: deal };
  }
  async function readMap(diag, target, saved) {
    state.mapMode = true; // 다른 주소로 옮겨 가도 소속 확인은 지도 화면 기준으로 엄격하게 한다
    let start = 0;
    if (saved) {
      Object.assign(diag, saved.diag);
      if (saved.summary) state.summaries[target] = state.summaries[target] || saved.summary;
      const entry = diag.presses[diag.presses.length - 1];
      entry.reloaded = true; entry.rowsBefore = 0;
      await settlePress(diag, entry, target, 0, new Set());
      start = STEPS.indexOf(saved.step) + 1; // 같은 단계는 다시 누르지 않는다
    } else {
      diag.presses = [];
      for (let i = 0; i < 40 && !state.summaries[target]; i++) await sleep(500); // 단지 창이 열렸는지
      diag.summaryFound = !!state.summaries[target];
      const find = () => pressable(LIST_TEXT).filter((el) => !isSwitch(el));
      for (let i = 0; i < 20 && !find().length; i++) await sleep(500);
      diag.buttons = buttonTexts();
      diag.switches = switchStates();
      diag.showArticles = showArticles();
      diag.listTabs = find().length;
      // 누를 수 없다고 본 탭도 어디로 가는 링크인지는 남긴다
      diag.tabLinks = controls().filter((el) => roleOf(el) === "tab" && LIST_TEXT.test(label(el))).slice(0, 4).map((el) => { const u = linkOf(el); return u ? { sameSite: u.origin === location.origin, newWindow: el.getAttribute("target") === "_blank", ...urlShape(u, target) } : null; });
      if (!diag.summaryFound) return;
    }
    for (const step of STEPS.slice(start)) {
      if (step === "list") {
        const tabs = pressable(LIST_TEXT).filter((el) => !isSwitch(el));
        const el = tabs.find((t) => roleOf(t) === "tab") || tabs.find((t) => /\d/.test(label(t))) || tabs[0];
        if (el) await press(diag, target, step, el);
      } else if (step === "count") {
        // 탭으로 열리지 않았으면 "매매 194"처럼 단지 요약의 매매 수와 똑같은 숫자가 붙은 버튼을 한 번 눌러 본다
        const n = state.summaries[target] && state.summaries[target].dealCount;
        const el = listOpened(target) || !n ? null : pressable(/^매매\s*[\d,]+\s*(건|개)?$/).find((b) => roleOf(b) === "button" && +label(b).replace(/\D/g, "") === n);
        diag.countButton = listOpened(target) ? "not-needed" : el ? "pressed" : "none";
        if (el) await press(diag, target, step, el);
      }
    }
    diag.buttonsAfter = buttonTexts().filter((t) => !diag.buttons.includes(t));
    diag.showArticlesAfter = showArticles();
    // 거래 유형은 고르지 않고 전체 목록을 끝까지 내린 뒤 매매만 골라 담는다. 더 있다고 하는데 안 늘면 조금 더 기다린다
    const list = () => state.lists[target], began = Date.now();
    let still = 0;
    diag.rounds = 0;
    while (list() && list().hasNext !== false && list().pages < MAX_PAGES && still < 14 && Date.now() - began < MAX_READ_MS) {
      const before = list().pages;
      scrollDown();
      await sleep(1200 + Math.random() * 900);
      still = list().pages > before ? 0 : still + 1;
      diag.rounds++;
    }
  }
  const norm = (s) => String(s || "").replace(/\(.*?\)|\s/g, "");
  function autoDone(snap, complete, rounds, diag, target = null) {
    const page = { host: location.hostname, path: location.pathname.slice(0, 180), complexNo: complexNoFromUrl(),
                   request: AWDiag.compact(AWDiag.describeRequest({ url: new URL(location.href) }, target)) };
    const read = { articles: snap.articles.length, otherArticles: snap.otherCount, hasComplexName: !!snap.complexName, rounds, byRowNo: !!target && (!page.complexNo || state.mapMode),
                   rows: state.rows.size, dealCount: target && state.summaries[target] ? state.summaries[target].dealCount : null, mapMode: state.mapMode };
    const details = { ...diag, page, read, ...(log ? log.report() : {}) };
    chrome.runtime.sendMessage({ type: "aw:autoDone", snap, complete, rounds, diag: details });
  }

  async function runAuto(want, near, target) {
    const diag = {};
    const names = (want || []).map(norm).filter(Boolean);
    const bare = names.map((n) => n.replace(/^.+동(?=.{3,})/, ""));  // "잠실동트리지움" → "트리지움"
    const markerHit = () => { const ks = Object.keys(state.markers); return ks.find((n) => names.includes(norm(n)) || bare.includes(norm(n))) || ks.find((n) => !/\(/.test(n) && bare.some((b) => b.length >= 3 && norm(n).endsWith(b))); };
    const go = (no) => { sessionStorage.setItem("aw-marker", "1"); location.replace(`/complexes/${no}?a=APT&b=A1&e=RETAIL`); };
    const nears = Array.isArray(near) ? near : near ? [near] : [];
    const hop = (i) => { sessionStorage.setItem("aw-near", String(i + 1)); location.replace(`/complexes/${nears[i]}?a=APT&b=A1&e=RETAIL`); };
    const hops = +sessionStorage.getItem("aw-near") || 0;
    if (hops && !sessionStorage.getItem("aw-marker")) {
      // 이웃 단지 화면에 와 있다: 지도에 뜬 단지 표시에서 찾던 단지를 고르고, 없으면 다음 이웃으로 간다
      for (let i = 0; i < 24 && !markerHit(); i++) await sleep(500);
      const hit = markerHit();
      if (hit) return go(state.markers[hit]);
      if (hops < nears.length) return hop(hops);
      autoDone({ ...snapshot(false), complexNo: null, articles: [] }, false, 0, { markerCount: Object.keys(state.markers).length }, target);
      return;
    }
    const saved = loadMapRun(target); // 매물 탭을 눌러 페이지가 새로 열린 경우
    // 단지 주소가 지도 화면으로 넘어온 경우: 단지 창의 매물 탭을 열어 읽는다. 목록을 끝까지 읽고 매물 수까지 맞을 때만 완료로 본다
    for (let i = 0; i < 20 && target && !saved && !complexNoFromUrl() && !onMap(); i++) await sleep(500);
    if (target && (saved || onMap())) {
      await readMap(diag, target, saved);
      sessionStorage.removeItem(MAP_KEY);
      diag.list = listStatus(target);
      const snap = snapshot(false, target);
      diag.oddValues = AWDiag.compact(AW.oddValues(snap.articles));
      return autoDone(snap, diag.list.complete, diag.rounds || 0, diag, target);
    }
    // 검색 주소로 열렸으면 단지 페이지로 넘어갈 때까지 기다린다 (최대 20초)
    for (let i = 0; i < 40 && !complexNoFromUrl(); i++) await sleep(500);
    if (!complexNoFromUrl() && !sessionStorage.getItem("aw-marker")) {
      // 넘어가지 않았으면 지도에 뜬 단지 표시에서 이름이 같은 곳을 찾아 연다
      const hit = markerHit();
      if (hit) return go(state.markers[hit]);
      if (nears.length) return hop(0);
      diag.markerCount = Object.keys(state.markers).length;
    }
    const no = complexNoFromUrl();
    // 검색으로 들어오면 전세·월세가 섞여 나오므로 매매만 보는 주소로 한 번 다시 연다
    if (no && new URLSearchParams(location.search).get("b") !== "A1" && sessionStorage.getItem("aw-sale") !== no) {
      sessionStorage.setItem("aw-sale", no);
      location.replace(`/complexes/${no}?a=APT&b=A1&e=RETAIL`);
      return;
    }
    diag.saleFilter = new URLSearchParams(location.search).get("b") === "A1";
    for (let i = 0; i < 40 && !state.articles.size; i++) await sleep(500);
    diag.group = ungroup();
    if (diag.group === "off") {
      state.articles.clear(); state.more = null;
      for (let i = 0; i < 30 && !state.articles.size; i++) await sleep(500);
    }
    let last = -1, still = 0, rounds = 0;
    // 네이버가 더 있다고 했는데 늘지 않으면(목록이 아직 안 그려졌을 때) 더 오래 기다린다
    const patience = () => (state.more === true ? 14 : 4);
    while (complexNoFromUrl() && state.articles.size && rounds < 400 && still < patience()) {
      scrollDown();
      await sleep(1200 + Math.random() * 900);
      const n = state.articles.size;
      if (n === last) still++; else { still = 0; last = n; }
      rounds++;
      if (state.more === false && still >= 1) break;
    }
    // complete: 네이버가 "더 없음"이라고 답했거나, 여러 번 내려도 늘지 않을 때
    autoDone(snapshot(false, target), state.more === false || (state.more !== true && still >= 4), rounds, diag, target);
  }

  if (/aw-run/.test(location.hash)) {
    // 맥미니의 예약 작업이 이 주소를 열어 자동 기록을 시작시킨다
    startLog(null);
    // #aw-run-check-2: 앞의 2곳만 읽고 저장하지 않은 채 결과를 실행 기록에만 남긴다 (화면이 바뀐 뒤 대조할 때)
    const check = location.hash.match(/aw-run-check-(\d+)/);
    chrome.runtime.sendMessage({ type: "aw:start", source: check ? "check" : "schedule", check: check ? +check[1] : 0, closeTab: true });
  } else {
    chrome.runtime.sendMessage({ type: "aw:role" }, (r) => {
      const role = chrome.runtime.lastError ? null : r;
      startLog(role);
      if (role && role.auto) runAuto(role.want, role.near, role.no || null);
    });
  }
})();
