// 호가 기록을 GitHub에 저장하는 부분. 팝업(수동 저장)과 백그라운드(자동 기록)가 같이 쓴다.
// 호가 기록은 비공개 저장소(asks)에 쓰고, 공개 저장소(dash)에는 대시보드 다시 만들기만 요청한다.
(function (root) {
  // 토큰이 없으면 맥미니의 로컬 서버(aptwatch asks-serve)로 보낸다. 그 서버가 파일로 쓰고 GitHub에 올린다.
  const LOCAL = "http://127.0.0.1:8766", LOCAL_HEAD = { "Content-Type": "application/json", "X-AW-Ext": "1" };
  const ASKS_DEFAULT = "DrMoony/apt-watcher-asks", DASH_DEFAULT = "DrMoony/apt-watcher";
  const pad = (n) => String(n).padStart(2, "0");
  const localDate = (d) => `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;
  const localTime = (d) => `${pad(d.getHours())}${pad(d.getMinutes())}${pad(d.getSeconds())}`;
  const headers = (cfg) => ({ Authorization: `Bearer ${cfg.token}`, Accept: "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28" });

  const settings = () => new Promise((r) => chrome.storage.local.get({ token: "", repo: ASKS_DEFAULT, dash: DASH_DEFAULT, branch: "main", debug: true }, (v) => {
    if (v.repo === DASH_DEFAULT) v.repo = ASKS_DEFAULT; // 예전 설정(공개 저장소에 저장)을 비공개 저장소로 옮김
    r(v);
  }));
  // 자동 기록할 단지 목록: [{ no: "111515", name: "헬리오시티" }]
  const getWatch = () => new Promise((r) => chrome.storage.local.get({ watch: [] }, (v) => r(Array.isArray(v.watch) ? v.watch : [])));
  // 맥미니 서버가 주는 목록(설정 파일의 관심 단지). 서버가 없으면 null.
  async function localWatch() {
    try {
      const ctl = new AbortController(); setTimeout(() => ctl.abort(), 20000); // 서버는 2초 안에 답하게 돼 있지만, 맥이 막 깨어났을 때를 위해 넉넉히
      const res = await fetch(`${LOCAL}/watch`, { signal: ctl.signal });
      return res.ok ? (await res.json()).watch : null;
    } catch (e) { return null; }
  }
  async function localPost(path, body) {
    const res = await fetch(LOCAL + path, { method: "POST", headers: LOCAL_HEAD, body: JSON.stringify(body) });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(data.error || `맥미니 서버 응답 ${res.status}`);
    return data;
  }
  const setWatch = (watch) => new Promise((r) => chrome.storage.local.set({ watch }, r));

  function b64(str) {
    const bytes = new TextEncoder().encode(str);
    let bin = ""; for (let i = 0; i < bytes.length; i += 0x8000) bin += String.fromCharCode(...bytes.subarray(i, i + 0x8000));
    return btoa(bin);
  }
  const articleRows = (arts) => arts.map(({ id, price, area, floor, floors, dong, confirmed, same, desc, tags, dir }) => ({ id, price, area, floor, floors, dong, confirmed, same, desc, tags, dir }));
  function buildPayload(snap, cfg, now, extra) {
    const payload = {
      version: 2, capturedAt: now.toISOString(), localDate: localDate(now), url: snap.url,
      complexNo: snap.complexNo, complexName: snap.complexName,
      articles: articleRows(snap.articles),
    };
    Object.assign(payload, extra || {});
    if (cfg.debug) payload.samples = snap.samples;
    return payload;
  }
  // 저장에 성공하면 저장한 매물 수를 돌려주고, 실패하면 사람이 읽을 수 있는 이유를 담아 던진다.
  async function saveSnapshot(snap, cfg, extra) {
    if (!cfg.token) { // 토큰 없이: 맥미니 로컬 서버로
      try { return (await localPost("/snapshot", buildPayload(snap, cfg, new Date(), extra))).n; }
      catch (e) { throw new Error(e instanceof TypeError ? "GitHub 토큰이 없고 맥미니 서버(127.0.0.1:8766)도 응답하지 않습니다" : e.message); }
    }
    if (cfg.repo === cfg.dash) throw new Error("호가 기록은 공개 저장소에 저장하지 않습니다. 옵션에서 비공개 저장소를 지정하세요");
    const now = new Date();
    const payload = buildPayload(snap, cfg, now, extra);
    const path = `asks/${payload.localDate}/${snap.complexNo || "unknown"}-${localTime(now)}.json`;
    const res = await fetch(`https://api.github.com/repos/${cfg.repo}/contents/${path}`, {
      method: "PUT", headers: headers(cfg),
      body: JSON.stringify({ message: `호가 ${snap.complexName || snap.complexNo} ${payload.localDate}`, content: b64(JSON.stringify(payload, null, 1)), branch: cfg.branch }),
    });
    if (!res.ok) {
      const t = await res.text();
      const e = new Error(res.status === 401 ? "토큰이 틀렸거나 만료됐습니다" : res.status === 403 || res.status === 404 ? `토큰에 ${cfg.repo} 쓰기 권한이 없습니다 (Contents: Read and write)` : `HTTP ${res.status} ${t.slice(0, 120)}`);
      e.status = res.status;
      throw e;
    }
    return payload.articles.length;
  }
  async function requestRebuild(cfg, summary) {
    try {
      if (!cfg.token) return (await localPost("/done", summary || {})).ok === true;
      const res = await fetch(`https://api.github.com/repos/${cfg.dash}/actions/workflows/pages.yml/dispatches`, {
        method: "POST", headers: headers(cfg), body: JSON.stringify({ ref: "main", inputs: { asks_only: true } }),
      });
      return res.status === 204;
    } catch (e) { return false; }
  }
  // 단지번호를 아직 모르면 네이버 부동산 검색 주소로 연다 (이름이 하나로 정해지면 네이버가 단지 페이지로 넘겨 준다)
  const complexUrl = (c) => (c.no ? `https://new.land.naver.com/complexes/${c.no}?a=APT&b=A1&e=RETAIL` : `https://new.land.naver.com/search?sk=${encodeURIComponent(c.query || c.name || "")}`);
  root.AWStore = { articleRows, settings, getWatch, setWatch, localWatch, saveSnapshot, requestRebuild, complexUrl, ASKS_DEFAULT, DASH_DEFAULT };
})(typeof self !== "undefined" ? self : this);
