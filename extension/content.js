// 페이지에서 넘어온 응답을 모아 두었다가, 팝업이 물으면 돌려준다.
(() => {
  const state = { articles: new Map(), complexes: {}, samples: [] };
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
    const cx = AW.extractComplex(json);
    if (cx) state.complexes[cx.no || urlNo || "?"] = cx.name;
    if ((arts.length || cx) && state.samples.length < 8) {
      state.samples.push({ url: e.data.url.split("?")[0], body: AW.redact(json) });
    }
  });

  chrome.runtime.onMessage.addListener((msg, _sender, reply) => {
    if (msg && msg.type === "aw:get") {
      const no = complexNoFromUrl();
      const all = [...state.articles.values()];
      const mine = no ? all.filter((a) => a.complexNo === no) : all;
      reply({ url: location.href, complexNo: no, complexName: (no && state.complexes[no]) || Object.values(state.complexes)[0] || null,
              articles: mine, otherCount: all.length - mine.length, samples: state.samples });
    } else if (msg && msg.type === "aw:reset") {
      state.articles.clear(); state.samples = [];
      reply(true);
    }
    return false;
  });
})();
