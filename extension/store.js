// 호가 기록을 GitHub에 저장하는 부분. 팝업(수동 저장)과 백그라운드(자동 기록)가 같이 쓴다.
// 호가 기록은 비공개 저장소(asks)에 쓰고, 공개 저장소(dash)에는 대시보드 다시 만들기만 요청한다.
(function (root) {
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
  const setWatch = (watch) => new Promise((r) => chrome.storage.local.set({ watch }, r));

  function b64(str) {
    const bytes = new TextEncoder().encode(str);
    let bin = ""; for (let i = 0; i < bytes.length; i += 0x8000) bin += String.fromCharCode(...bytes.subarray(i, i + 0x8000));
    return btoa(bin);
  }
  function buildPayload(snap, cfg, now, extra) {
    const payload = {
      version: 2, capturedAt: now.toISOString(), localDate: localDate(now), url: snap.url,
      complexNo: snap.complexNo, complexName: snap.complexName,
      articles: snap.articles.map(({ id, price, area, floor, floors, dong, confirmed, same, desc, tags, dir }) => ({ id, price, area, floor, floors, dong, confirmed, same, desc, tags, dir })),
    };
    Object.assign(payload, extra || {});
    if (cfg.debug) payload.samples = snap.samples;
    return payload;
  }
  // 저장에 성공하면 저장한 매물 수를 돌려주고, 실패하면 사람이 읽을 수 있는 이유를 담아 던진다.
  async function saveSnapshot(snap, cfg, extra) {
    if (!cfg.token) throw new Error("GitHub 토큰이 없습니다");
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
  async function requestRebuild(cfg) {
    try {
      const res = await fetch(`https://api.github.com/repos/${cfg.dash}/actions/workflows/pages.yml/dispatches`, {
        method: "POST", headers: headers(cfg), body: JSON.stringify({ ref: "main", inputs: { asks_only: true } }),
      });
      return res.status === 204;
    } catch (e) { return false; }
  }
  const complexUrl = (no) => `https://new.land.naver.com/complexes/${no}?a=APT&b=A1&e=RETAIL`;
  root.AWStore = { settings, getWatch, setWatch, saveSnapshot, requestRebuild, complexUrl, ASKS_DEFAULT, DASH_DEFAULT };
})(typeof self !== "undefined" ? self : this);
