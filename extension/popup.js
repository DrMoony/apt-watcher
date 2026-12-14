const app = document.getElementById("app");
const el = (tag, attrs = {}, text) => { const n = document.createElement(tag); for (const [k, v] of Object.entries(attrs)) n.setAttribute(k, v); if (text != null) n.textContent = text; return n; };
const eok = (m) => (m / 10000).toFixed(2) + "억";
const dedupe = AW.dedupe;
const hm = (ms) => { const d = new Date(ms); return `${d.getMonth() + 1}.${d.getDate()} ${String(d.getHours()).padStart(2, "0")}:${String(d.getMinutes()).padStart(2, "0")}`; };

async function save(snap, cfg, statusEl, btn) {
  btn.disabled = true; statusEl.className = "sub"; statusEl.textContent = "저장 중…";
  try {
    const n = await AWStore.saveSnapshot(snap, cfg);
    const rebuilt = await AWStore.requestRebuild(cfg);
    statusEl.className = "ok";
    statusEl.textContent = `저장했습니다 (${n}건). ` + (rebuilt ? "대시보드를 다시 만드는 중입니다 (1~2분)." : "대시보드 갱신 요청은 실패해서 내일 아침 수집 때 반영됩니다 (토큰에 apt-watcher의 Actions 권한 필요).");
  } catch (e) {
    statusEl.className = "err"; statusEl.textContent = "저장 실패: " + e.message; btn.disabled = false;
  }
}

// 자동 기록: 목록에 넣은 단지를 차례로 열어 한 번에 기록한다
function renderAuto(snap, cfg, watch, st) {
  const box = el("div", { class: "auto" });
  box.append(el("h2", {}, `자동 기록 · 단지 ${watch.length}곳`));
  if (snap && snap.complexNo) {
    const on = watch.some((w) => String(w.no) === String(snap.complexNo));
    const t = el("button", { type: "button" }, on ? "이 단지를 목록에서 빼기" : "이 단지를 목록에 추가");
    t.addEventListener("click", async () => {
      const next = on ? watch.filter((w) => String(w.no) !== String(snap.complexNo)) : watch.concat([{ no: String(snap.complexNo), name: snap.complexName || "" }]);
      await AWStore.setWatch(next); location.reload();
    });
    box.append(t);
  }
  const run = st && st.run, last = st && st.lastRun;
  if (run && run.active) {
    const done = run.results.length, total = done + run.queue.length + (run.current && !run.current.done ? 1 : 0);
    box.append(el("p", { class: "sub" }, `기록하는 중입니다 (${done}/${total}). 새로 뜬 창은 끝나면 닫힙니다.`));
    const stop = el("button", { type: "button" }, "멈추기");
    stop.addEventListener("click", () => chrome.runtime.sendMessage({ type: "aw:stop" }, () => window.close()));
    box.append(stop);
  } else {
    const go = el("button", { class: "primary", type: "button" }, "목록 전체 기록");
    go.disabled = !watch.length || !cfg.token;
    go.addEventListener("click", () => chrome.runtime.sendMessage({ type: "aw:start", source: "manual" }, (r) => {
      if (r && !r.ok) { box.append(el("p", { class: "err" }, r.reason)); return; }
      window.close();
    }));
    box.append(go);
    if (!watch.length) box.append(el("p", { class: "sub" }, "네이버 부동산에서 단지를 열고 이 창의 '이 단지를 목록에 추가'를 누르면 들어갑니다."));
  }
  if (last) {
    const ok = last.results.filter((r) => r.ok), bad = last.results.filter((r) => !r.ok);
    let line = `지난 기록 ${hm(last.at)}: ${ok.length}곳 저장`;
    if (bad.length) line += `, ${bad.length}곳 실패 (${bad.map((r) => `${r.name || r.no}: ${r.reason}`).join(" / ")})`;
    if (last.skipped) line += `, ${last.skipped}곳은 열지 않음`;
    if (last.error) line += `. ${last.error}`;
    box.append(el("p", { class: bad.length || last.error ? "note" : "sub" }, line));
    const part = ok.filter((r) => r.complete === false);
    if (part.length) box.append(el("p", { class: "note" }, `목록을 끝까지 읽었는지 확인하지 못한 단지: ${part.map((r) => r.name || r.no).join(", ")}`));
  }
  app.append(box);
}

function render(snap, cfg, tabId, watch, st) {
  app.replaceChildren();
  if (!snap) {
    app.append(el("h1", {}, "호가 기록"), el("p", { class: "sub" }, "한 단지만 저장하려면 네이버 부동산의 아파트 단지 페이지에서 눌러 주세요. 방금 설치했다면 그 페이지를 새로고침해야 합니다."));
    renderAuto(null, cfg, watch, st);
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
  renderAuto(snap, cfg, watch, st);
}

(async () => {
  const cfg = await AWStore.settings(), watch = await AWStore.getWatch();
  const st = await new Promise((r) => chrome.runtime.sendMessage({ type: "aw:status" }, (v) => r(chrome.runtime.lastError ? null : v)));
  const [tab] = await chrome.tabs.query({ active: true, currentWindow: true });
  if (!tab) return render(null, cfg, null, watch, st);
  chrome.tabs.sendMessage(tab.id, { type: "aw:get" }, (snap) => {
    if (chrome.runtime.lastError) return render(null, cfg, null, watch, st);
    render(snap, cfg, tab.id, watch, st);
  });
})();
