// 돌고 있는 자동 기록을 멈추고 이 탭을 닫는다.
chrome.runtime.sendMessage({ type: "aw:stop" }, () => window.close());
