const ids = ["token", "repo", "dash", "branch"];
const watchEl = document.getElementById("watch");
chrome.storage.local.get({ token: "", repo: "DrMoony/apt-watcher-asks", dash: "DrMoony/apt-watcher", branch: "main", watch: [] }, (v) => {
  if (v.repo === v.dash) v.repo = "DrMoony/apt-watcher-asks";
  ids.forEach((k) => { document.getElementById(k).value = v[k]; });
  watchEl.value = (v.watch || []).map((w) => `${w.no} ${w.name || ""}`.trim()).join("\n");
});
document.getElementById("save").addEventListener("click", () => {
  const v = Object.fromEntries(ids.map((k) => [k, document.getElementById(k).value.trim()]));
  // "111515 헬리오시티" → { no, name }. 숫자로 시작하지 않는 줄은 버린다.
  const seen = new Set();
  v.watch = watchEl.value.split("\n").map((line) => line.trim().match(/^(\d+)\s*(.*)$/)).filter(Boolean)
    .map((m) => ({ no: m[1], name: m[2].trim() })).filter((w) => !seen.has(w.no) && seen.add(w.no));
  chrome.storage.local.set(v, () => { document.getElementById("msg").textContent = `저장했습니다 (단지 ${v.watch.length}곳)`; });
});
