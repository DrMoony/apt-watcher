const ids = ["token", "repo", "dash", "branch"];
chrome.storage.local.get({ token: "", repo: "DrMoony/apt-watcher-asks", dash: "DrMoony/apt-watcher", branch: "main" }, (v) => {
  if (v.repo === v.dash) v.repo = "DrMoony/apt-watcher-asks";
  ids.forEach((k) => { document.getElementById(k).value = v[k]; });
});
document.getElementById("save").addEventListener("click", () => {
  const v = Object.fromEntries(ids.map((k) => [k, document.getElementById(k).value.trim()]));
  chrome.storage.local.set(v, () => { document.getElementById("msg").textContent = "저장했습니다"; });
});
