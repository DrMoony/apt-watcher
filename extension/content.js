// 페이지에서 넘어온 응답을 모아 두었다가, 팝업이 물으면 돌려준다.
// 자동 기록 중에 열린 탭이면 매물 목록을 끝까지 내려 읽은 뒤 백그라운드에 넘긴다.
(() => {
  const state = { articles: new Map(), complexes: {}, samples: [], more: null };
  const complexNoFromUrl = () => { const m = location.pathname.match(/complexes\/(\d+)/); return m ? m[1] : null; };

  window.addEventListener("message", (e) => {
    if (e.source !== window || !e.data || e.data.__aw !== 1) return;
    let json;
    try { json = JSON.parse(e.data.body); } catch (err) { return; }
    const urlNo = complexNoFromUrl();
    const arts = AW.extractArticles(json);
    for (const a of arts) {
      a.complexNo = a.complexNo || urlNo;
      state.articles.set(a.id, a);
    }
    if (arts.length && json && typeof json.isMoreData === "boolean") state.more = json.isMoreData;
    const cx = AW.extractComplex(json);
    if (cx) state.complexes[cx.no || urlNo || "?"] = cx.name;
    if ((arts.length || cx) && state.samples.length < 8) {
      state.samples.push({ url: e.data.url.split("?")[0], body: AW.redact(json) });
    }
  });

  function snapshot() {
    const no = complexNoFromUrl();
    const all = [...state.articles.values()];
    const mine = no ? all.filter((a) => a.complexNo === no) : all;
    return { url: location.href.split("#")[0], complexNo: no, complexName: (no && state.complexes[no]) || Object.values(state.complexes)[0] || null,
             articles: mine, otherCount: all.length - mine.length, samples: state.samples };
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
  async function runAuto() {
    // 검색 주소로 열렸으면 단지 페이지로 넘어갈 때까지, 그다음 첫 목록이 올 때까지 기다린다 (합쳐서 최대 30초)
    for (let i = 0; i < 60 && !(complexNoFromUrl() && state.articles.size); i++) await sleep(500);
    let last = -1, still = 0, rounds = 0;
    while (complexNoFromUrl() && state.articles.size && rounds < 120 && still < 4) {
      scrollDown();
      await sleep(1200 + Math.random() * 900);
      const n = state.articles.size;
      if (n === last) still++; else { still = 0; last = n; }
      rounds++;
      if (state.more === false && still >= 1) break;
    }
    // complete: 네이버가 "더 없음"이라고 답했거나, 여러 번 내려도 늘지 않을 때
    chrome.runtime.sendMessage({ type: "aw:autoDone", snap: snapshot(), complete: state.more === false || still >= 4, rounds });
  }

  if (/aw-run/.test(location.hash)) {
    // 맥미니의 예약 작업이 이 주소를 열어 자동 기록을 시작시킨다
    chrome.runtime.sendMessage({ type: "aw:start", source: "schedule", closeTab: true });
  } else {
    chrome.runtime.sendMessage({ type: "aw:role" }, (r) => { if (!chrome.runtime.lastError && r && r.auto) runAuto(); });
  }
})();
