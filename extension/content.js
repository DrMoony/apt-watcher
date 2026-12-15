// 페이지에서 넘어온 응답을 모아 두었다가, 팝업이 물으면 돌려준다.
// 자동 기록 중에 열린 탭이면 매물 목록을 끝까지 내려 읽은 뒤 백그라운드에 넘긴다.
(() => {
  const state = { articles: new Map(), complexes: {}, samples: [], more: null, markers: {} };
  const complexNoFromUrl = () => { const m = location.pathname.match(/complexes\/(\d+)/); return m ? m[1] : null; };

  window.addEventListener("message", (e) => {
    if (e.source !== window || !e.data || e.data.__aw !== 1) return;
    let json;
    try { json = JSON.parse(e.data.body); } catch (err) { return; }
    const urlNo = complexNoFromUrl();
    // 지도에 뜬 단지 표시(이름→번호). 검색이 단지 화면으로 넘어가지 않을 때 번호를 찾는 데 쓴다
    if (/markers/.test(e.data.url) && Array.isArray(json)) for (const m of json) if (m && m.markerId && m.complexName) state.markers[m.complexName] = String(m.markerId);
    const arts = AW.extractArticles(json);
    for (const a of arts) {
      a.complexNo = a.complexNo || urlNo;
      state.articles.set(a.id, a);
    }
    if (arts.length && json && typeof json.isMoreData === "boolean") state.more = json.isMoreData;
    // 지도 표시용 응답에는 주변 단지 이름이 들어 있어서 단지 이름으로 쓰지 않는다
    const cx = /markers/.test(e.data.url) ? null : AW.extractComplex(json);
    if (cx && (cx.no || /\/complexes\/(overview\/)?\d+/.test(e.data.url))) state.complexes[cx.no || urlNo || "?"] = cx.name;
    if ((arts.length || cx) && state.samples.length < 8 && !/markers/.test(e.data.url)) {
      state.samples.push({ url: e.data.url.split("?")[0], body: AW.redact(json) });
    }
  });

  function snapshot() {
    const no = complexNoFromUrl();
    const all = [...state.articles.values()];
    const mine = no ? all.filter((a) => a.complexNo === no) : all;
    return { url: location.href.split("#")[0], complexNo: no, complexName: no ? (state.complexes[no] || null) : (Object.values(state.complexes)[0] || null),
             articles: mine, otherCount: all.length - mine.length, samples: state.samples,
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
  // "동일매물 묶기"가 켜져 있으면 같은 동 매물이 한 줄로 합쳐져 매물별 가격이 사라지므로 끈다
  function ungroup() {
    for (const lb of document.querySelectorAll("label")) {
      if (!/동일매물\s*묶기/.test(lb.textContent)) continue;
      const inp = (lb.htmlFor && document.getElementById(lb.htmlFor)) || lb.querySelector("input") || lb.previousElementSibling;
      if (!inp || inp.type !== "checkbox") return "noinput";
      if (!inp.checked) return "already";
      lb.click();
      return "off";
    }
    return "nolabel";
  }
  const norm = (s) => String(s || "").replace(/\(.*?\)|\s/g, "");
  async function runAuto(want, near) {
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
      chrome.runtime.sendMessage({ type: "aw:autoDone", snap: Object.assign(snapshot(), { complexNo: null, articles: [] }), complete: false, rounds: 0, diag: { markers: Object.keys(state.markers).slice(0, 40) } });
      return;
    }
    // 검색 주소로 열렸으면 단지 페이지로 넘어갈 때까지 기다린다 (최대 20초)
    for (let i = 0; i < 40 && !complexNoFromUrl(); i++) await sleep(500);
    if (!complexNoFromUrl() && !sessionStorage.getItem("aw-marker")) {
      // 넘어가지 않았으면 지도에 뜬 단지 표시에서 이름이 같은 곳을 찾아 연다
      const hit = markerHit();
      if (hit) return go(state.markers[hit]);
      if (nears.length) return hop(0);
      diag.markers = Object.keys(state.markers).slice(0, 40);
    }
    const no = complexNoFromUrl();
    // 검색으로 들어오면 전세·월세가 섞여 나오므로 매매만 보는 주소로 한 번 다시 연다
    if (no && new URLSearchParams(location.search).get("b") !== "A1" && sessionStorage.getItem("aw-sale") !== no) {
      sessionStorage.setItem("aw-sale", no);
      location.replace(`/complexes/${no}?a=APT&b=A1&e=RETAIL`);
      return;
    }
    diag.trade = new URLSearchParams(location.search).get("b");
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
    chrome.runtime.sendMessage({ type: "aw:autoDone", snap: snapshot(), complete: state.more === false || (state.more !== true && still >= 4), rounds, diag });
  }

  if (/aw-run/.test(location.hash)) {
    // 맥미니의 예약 작업이 이 주소를 열어 자동 기록을 시작시킨다
    chrome.runtime.sendMessage({ type: "aw:start", source: "schedule", closeTab: true });
  } else {
    chrome.runtime.sendMessage({ type: "aw:role" }, (r) => { if (!chrome.runtime.lastError && r && r.auto) runAuto(r.want, r.near); });
  }
})();
