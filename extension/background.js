// 자동 기록: 목록에 있는 단지를 한 번에 하나씩 열고, 그 탭이 매물 목록을 끝까지 읽으면 저장한 뒤 다음 단지로 넘어간다.
// 서비스 워커는 언제든 꺼질 수 있어서 진행 상태를 chrome.storage에 두고, 단지 사이 간격과 시간 제한은 알람으로 건다.
importScripts("parse.js", "store.js");

const STEP_TIMEOUT_MIN = 12;   // 단지 하나에 이 시간을 넘기면 실패로 치고 넘어간다
const GAP_MIN = 0.5;          // 단지 사이 쉬는 시간 (여기에 0~30초를 더한다)
const MAX_FAILS = 2;          // 연속으로 이만큼 실패하면 그날은 멈춘다 (네이버가 막았거나 화면이 바뀐 경우)
const STALE_MS = 60 * 60e3;   // 한 시간 넘게 끝나지 않은 실행은 버린다

const get = (keys) => new Promise((r) => chrome.storage.local.get(keys, r));
const set = (obj) => new Promise((r) => chrome.storage.local.set(obj, r));
const getRun = async () => (await get({ run: null })).run;

async function startRun(source, check = 0) {
  const old = await getRun();
  if (old && old.active && Date.now() - old.startedAt < STALE_MS) return { ok: false, reason: "이미 기록하는 중입니다" };
  const cfg = await AWStore.settings();
  // 맥미니 서버가 있으면 그쪽 목록(설정 파일의 관심 단지)을, 없으면 익스텐션에 넣어 둔 목록을 쓴다
  const local = cfg.token ? null : await AWStore.localWatch();
  const watch = local || await AWStore.getWatch();
  const fail = async (reason) => { await set({ lastRun: { at: Date.now(), source, results: [], error: reason } }); return { ok: false, reason }; };
  if (!cfg.token && !local) return fail("GitHub 토큰이 없고 맥미니 서버(127.0.0.1:8766)도 응답하지 않습니다");
  if (!watch.length) return fail("자동 기록할 단지가 없습니다. 단지 페이지에서 익스텐션 버튼을 눌러 목록에 추가해 주세요");
  await set({ run: { active: true, startedAt: Date.now(), source, check, queue: check ? watch.slice(0, check) : watch.slice(), results: [], fails: 0, windowId: null, current: null } });
  await step();
  return { ok: true, total: check ? Math.min(check, watch.length) : watch.length };
}

async function step() {
  const run = await getRun();
  if (!run || !run.active) return;
  if (!run.queue.length || run.fails >= MAX_FAILS) return finish(run);
  const c = run.queue.shift(), url = AWStore.complexUrl(c), prevTab = run.current && run.current.tabId;
  let tabId = null;
  if (run.windowId != null) {
    try { tabId = (await chrome.tabs.create({ windowId: run.windowId, url, active: true })).id; } catch (e) { run.windowId = null; }
  }
  if (tabId == null) {
    // 목록은 화면에 보여야 다음 쪽을 불러오므로, 가려지지 않게 창을 따로 띄운다
    const w = await chrome.windows.create({ url, focused: true, width: 1280, height: 900 });
    run.windowId = w.id; tabId = w.tabs[0].id;
  } else if (prevTab != null) {
    chrome.tabs.remove(prevTab).catch(() => {});
  }
  run.current = { no: c.no ? String(c.no) : null, name: c.name || null, query: c.query || null, near: c.near || null, watchId: c.id || null, retried: !!c.retried, tabId, startedAt: Date.now() };
  await set({ run });
  chrome.alarms.create("aw-timeout", { delayInMinutes: STEP_TIMEOUT_MIN });
}

async function settle(run, result) {
  chrome.alarms.clear("aw-timeout");
  run.results.push(result);
  run.fails = result.ok ? 0 : result.soft ? run.fails : run.fails + 1; // 번호를 못 찾은 것은 막힌 것이 아니므로 세지 않는다
  run.current = Object.assign({}, run.current, { done: true });
  await set({ run });
  if (result.stop) return finish(run);
  chrome.alarms.create("aw-next", { delayInMinutes: GAP_MIN + Math.random() * 0.5 });
}

async function onDone(msg, tabId) {
  const run = await getRun();
  if (!run || !run.active || !run.current || run.current.tabId !== tabId || run.current.done) return;
  const cur = run.current, snap = msg.snap || {}, arts = snap.articles || [];
  const base = { no: cur.no || snap.complexNo || null, name: cur.name || snap.complexName, naverName: snap.complexName || null, diag: msg.diag || null };
  if (!cur.no && !snap.complexNo) return settle(run, Object.assign(base, { ok: false, soft: true, reason: "검색으로 단지 페이지를 찾지 못했습니다" }));
  const read = (msg.diag && msg.diag.read) || {};
  if (!arts.length) return settle(run, Object.assign(base, { ok: false, reason: read.mapMode && !read.rows ? "지도 화면에서 단지 매물 목록을 열지 못했습니다" : read.byRowNo && read.otherArticles ? `매물 ${read.otherArticles}건을 읽었지만 이 단지의 매매 매물인지 확인하지 못했습니다` : "매물을 읽지 못했습니다" }));
  // 지도 화면 목록을 끝까지 못 읽었으면 저장하지 않고 이유를 남긴다. 맨 뒤에서 한 번만 다시 읽는다
  if (read.mapMode && !msg.complete) {
    if (!cur.retried) run.queue.push({ id: cur.watchId, no: cur.no, name: cur.name, query: cur.query, near: cur.near, retried: true });
    const why = msg.diag.list && msg.diag.list.why;
    return settle(run, Object.assign(base, { ok: false, reason: `이 단지 매물 ${arts.length}건을 읽었지만 끝까지 읽지 못해 저장하지 않았습니다${why ? `: ${why}` : ""}` }));
  }
  if (run.check) return settle(run, Object.assign(base, { ok: true, n: arts.length, complete: !!msg.complete, notSaved: true, articles: AWStore.articleRows(arts) }));
  try {
    const cfg = await AWStore.settings();
    snap.complexNo = snap.complexNo || cur.no;
    const n = await AWStore.saveSnapshot(snap, cfg, { auto: true, complete: !!msg.complete, watchId: cur.watchId, diag: msg.diag || null, nearby: snap.nearby || null });
    // 끝까지 못 읽었으면(새 창의 첫 단지에서 목록이 더 안 불러와질 때가 있다) 맨 뒤에 한 번만 다시 넣는다
    if (!msg.complete && !cur.retried) run.queue.push({ id: cur.watchId, no: cur.no, name: cur.name, query: cur.query, near: cur.near, retried: true });
    return settle(run, Object.assign(base, { ok: true, n, complete: !!msg.complete }));
  } catch (e) {
    return settle(run, Object.assign(base, { ok: false, reason: e.message, stop: e.status === 401 || e.status === 403 || e.status === 404 }));
  }
}

async function finish(run) {
  chrome.alarms.clear("aw-timeout"); chrome.alarms.clear("aw-next");
  if (run.windowId != null) chrome.windows.remove(run.windowId).catch(() => {});
  const lastRun = { at: Date.now(), source: run.source, results: run.results, skipped: run.queue.length,
                    error: run.fails >= MAX_FAILS ? `연속 ${MAX_FAILS}번 실패해서 멈췄습니다` : null };
  // 맥미니 서버로 보낼 때는 실패한 날에도 결과를 남긴다 (무엇이 막혔는지 맥미니에서 볼 수 있게)
  const cfg = await AWStore.settings(), saved = run.results.filter((r) => r.ok && !r.notSaved).length;
  lastRun.rebuilt = saved || !cfg.token ? await AWStore.requestRebuild(cfg, lastRun) : false;
  await set({ run: null, lastRun });
}

chrome.alarms.onAlarm.addListener(async (alarm) => {
  if (alarm.name === "aw-next") return step();
  if (alarm.name === "aw-timeout") {
    const run = await getRun();
    if (run && run.active && run.current && !run.current.done) {
      await settle(run, { no: run.current.no, name: run.current.name, ok: false, reason: "시간 안에 끝나지 않았습니다" });
    }
  }
});

chrome.runtime.onMessage.addListener((msg, sender, reply) => {
  if (!msg || typeof msg.type !== "string") return false;
  const tabId = sender.tab && sender.tab.id;
  if (msg.type === "aw:role") {
    getRun().then((run) => { const on = !!(run && run.active && run.current && run.current.tabId === tabId && !run.current.done); reply({ auto: on, want: on ? [run.current.query, run.current.name].filter(Boolean) : [], near: on ? run.current.near || null : null, no: on ? run.current.no : null }); });
    return true;
  }
  if (msg.type === "aw:start") {
    startRun(msg.source || "manual", msg.check || 0).then((r) => {
      if (msg.closeTab && tabId != null) chrome.tabs.remove(tabId).catch(() => {});
      reply(r);
    });
    return true;
  }
  if (msg.type === "aw:autoDone") { onDone(msg, tabId).then(() => reply(true)); return true; }
  if (msg.type === "aw:stop") { getRun().then((run) => (run ? finish(run) : null)).then(() => reply(true)); return true; }
  if (msg.type === "aw:status") { get({ run: null, lastRun: null }).then(reply); return true; }
  return false;
});
