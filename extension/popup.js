const app = document.getElementById("app");
const el = (tag, attrs = {}, text) => { const n = document.createElement(tag); for (const [k, v] of Object.entries(attrs)) n.setAttribute(k, v); if (text != null) n.textContent = text; return n; };
const eok = (m) => (m / 10000).toFixed(2) + "억";
const pad = (n) => String(n).padStart(2, "0");
const localDate = (d) => `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;
const localTime = (d) => `${pad(d.getHours())}${pad(d.getMinutes())}${pad(d.getSeconds())}`;
// 호가 기록은 비공개 저장소(asks)에 쓰고, 공개 저장소(dash)에는 대시보드 다시 만들기만 요청한다.
const ASKS_DEFAULT = "DrMoony/apt-watcher-asks", DASH_DEFAULT = "DrMoony/apt-watcher";
const settings = () => new Promise((r) => chrome.storage.local.get({ token: "", repo: ASKS_DEFAULT, dash: DASH_DEFAULT, branch: "main", debug: true }, (v) => {
  if (v.repo === DASH_DEFAULT) v.repo = ASKS_DEFAULT; // 예전 설정(공개 저장소에 저장)을 비공개 저장소로 옮김
  r(v);
}));
async function requestRebuild(cfg) {
  try {
    const res = await fetch(`https://api.github.com/repos/${cfg.dash}/actions/workflows/pages.yml/dispatches`, {
      method: "POST",
      headers: { Authorization: `Bearer ${cfg.token}`, Accept: "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28" },
      body: JSON.stringify({ ref: "main", inputs: { asks_only: true } }),
    });
    return res.status === 204;
  } catch (e) { return false; }
}

function dedupe(articles) {
  const seen = new Map();
  for (const a of articles) { const k = [a.dong || "", a.floor || "", a.area || "", a.price].join("|"); if (!seen.has(k)) seen.set(k, a); }
  return [...seen.values()];
}
function b64(str) {
  const bytes = new TextEncoder().encode(str);
  let bin = ""; for (let i = 0; i < bytes.length; i += 0x8000) bin += String.fromCharCode(...bytes.subarray(i, i + 0x8000));
  return btoa(bin);
}

async function save(snap, cfg, statusEl, btn) {
  btn.disabled = true; statusEl.className = "sub"; statusEl.textContent = "저장 중…";
  const now = new Date();
  const payload = {
    version: 1, capturedAt: now.toISOString(), localDate: localDate(now), url: snap.url,
    complexNo: snap.complexNo, complexName: snap.complexName,
    articles: snap.articles.map(({ id, price, area, floor, floors, dong, confirmed, same }) => ({ id, price, area, floor, floors, dong, confirmed, same })),
  };
  if (cfg.debug) payload.samples = snap.samples;
  const path = `asks/${payload.localDate}/${snap.complexNo || "unknown"}-${localTime(now)}.json`;
  try {
    if (cfg.repo === cfg.dash) throw new Error("호가 기록은 공개 저장소에 저장하지 않습니다. 옵션에서 비공개 저장소를 지정하세요");
    const res = await fetch(`https://api.github.com/repos/${cfg.repo}/contents/${path}`, {
      method: "PUT",
      headers: { Authorization: `Bearer ${cfg.token}`, Accept: "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28" },
      body: JSON.stringify({ message: `호가 ${snap.complexName || snap.complexNo} ${payload.localDate}`, content: b64(JSON.stringify(payload, null, 1)), branch: cfg.branch }),
    });
    if (!res.ok) {
      const t = await res.text();
      throw new Error(res.status === 401 ? "토큰이 틀렸거나 만료됐습니다" : res.status === 403 || res.status === 404 ? `토큰에 ${cfg.repo} 쓰기 권한이 없습니다 (Contents: Read and write)` : `HTTP ${res.status} ${t.slice(0, 120)}`);
    }
    const rebuilt = await requestRebuild(cfg);
    statusEl.className = "ok";
    statusEl.textContent = `저장했습니다 (${payload.articles.length}건). ` + (rebuilt ? "대시보드를 다시 만드는 중입니다 (1~2분)." : "대시보드 갱신 요청은 실패해서 내일 아침 수집 때 반영됩니다 (토큰에 apt-watcher의 Actions 권한 필요).");
  } catch (e) {
    statusEl.className = "err"; statusEl.textContent = "저장 실패: " + e.message; btn.disabled = false;
  }
}

function render(snap, cfg, tabId) {
  app.replaceChildren();
  if (!snap) {
    app.append(el("h1", {}, "호가 기록"), el("p", { class: "sub" }, "네이버 부동산의 아파트 단지 페이지에서 눌러 주세요. 방금 설치했다면 그 페이지를 새로고침해야 합니다."));
    return;
  }
  app.append(el("h1", {}, snap.complexName || "단지명 확인 안 됨"));
  app.append(el("p", { class: "sub" }, `단지번호 ${snap.complexNo || "–"} · 매매 매물 ${snap.articles.length}건 (같은 집 묶으면 ${dedupe(snap.articles).length}건)`));
  if (!snap.articles.length) {
    app.append(el("div", { class: "note" }, "아직 읽은 매물이 없습니다. 단지 페이지에서 매물 목록(매매)을 열어 주세요."));
  } else {
    const groups = new Map();
    for (const a of dedupe(snap.articles)) {
      const k = a.area != null ? Math.round(a.area) : "?";
      const g = groups.get(k) || { min: Infinity, n: 0 }; g.min = Math.min(g.min, a.price); g.n++; groups.set(k, g);
    }
    const tbl = el("table"); const hr = el("tr");
    hr.append(el("th", {}, "전용"), el("th", { class: "n" }, "최저 호가"), el("th", { class: "n" }, "매물"));
    tbl.append(hr);
    [...groups.entries()].sort((a, b) => (a[0] === "?") - (b[0] === "?") || a[0] - b[0]).forEach(([k, g]) => {
      const tr = el("tr"); tr.append(el("td", {}, k === "?" ? "면적 미상" : `${k}㎡`), el("td", { class: "n" }, eok(g.min)), el("td", { class: "n" }, `${g.n}`)); tbl.append(tr);
    });
    app.append(tbl);
    app.append(el("div", { class: "note" }, "목록을 끝까지 내려야 모든 매물이 잡힙니다. 네이버 화면의 매물 수와 비슷한지 확인한 뒤 저장하세요."));
  }
  if (snap.otherCount) app.append(el("p", { class: "sub" }, `다른 단지에서 읽은 ${snap.otherCount}건은 제외했습니다.`));
  const status = el("p", { class: "sub" });
  const dbg = el("label"); const cb = el("input", { type: "checkbox" }); cb.checked = cfg.debug;
  cb.addEventListener("change", () => { cfg.debug = cb.checked; chrome.storage.local.set({ debug: cb.checked }); });
  dbg.append(cb, document.createTextNode("응답 표본도 저장 (처음 몇 번만, 중개사 정보는 지움)"));
  app.append(dbg);
  const row = el("div", { class: "row" });
  const saveBtn = el("button", { class: "primary", type: "button" }, "저장");
  const resetBtn = el("button", { type: "button" }, "비우기");
  if (!cfg.token) {
    saveBtn.disabled = true;
    const a = el("a", { href: "#" }, "설정에서 GitHub 토큰을 넣어 주세요");
    a.addEventListener("click", (e) => { e.preventDefault(); chrome.runtime.openOptionsPage(); });
    status.append(a);
  }
  if (!snap.articles.length) saveBtn.disabled = true;
  saveBtn.addEventListener("click", () => save(snap, cfg, status, saveBtn));
  resetBtn.addEventListener("click", () => chrome.tabs.sendMessage(tabId, { type: "aw:reset" }, () => window.close()));
  row.append(saveBtn, resetBtn);
  app.append(row, status);
}

(async () => {
  const cfg = await settings();
  const [tab] = await chrome.tabs.query({ active: true, currentWindow: true });
  if (!tab) return render(null, cfg);
  chrome.tabs.sendMessage(tab.id, { type: "aw:get" }, (snap) => {
    if (chrome.runtime.lastError) return render(null, cfg);
    render(snap, cfg, tab.id);
  });
})();
