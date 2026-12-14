// 페이지 안에서 실행된다. 페이지가 스스로 받은 JSON 응답을 복사해 content.js로 넘길 뿐,
// 네이버에 새 요청을 보내거나 페이지를 조작하지 않는다.
(() => {
  if (window.__awHook) return;
  window.__awHook = true;
  const want = (u) => /\/api\/|front-api|article|complex/i.test(String(u || ""));
  const post = (url, text) => {
    if (typeof text !== "string" || text.length > 4e6) return;
    const c = text.trimStart()[0];
    if (c !== "{" && c !== "[") return;
    window.postMessage({ __aw: 1, url: String(url), body: text }, location.origin);
  };
  const origFetch = window.fetch;
  window.fetch = async function (...args) {
    const res = await origFetch.apply(this, args);
    try {
      const url = args[0] && args[0].url ? args[0].url : String(args[0]);
      if (want(url)) res.clone().text().then((t) => post(url, t)).catch(() => {});
    } catch (e) {}
    return res;
  };
  const open = XMLHttpRequest.prototype.open, send = XMLHttpRequest.prototype.send;
  XMLHttpRequest.prototype.open = function (method, url, ...rest) { this.__awUrl = url; return open.call(this, method, url, ...rest); };
  XMLHttpRequest.prototype.send = function (...a) {
    if (want(this.__awUrl)) {
      this.addEventListener("load", () => {
        try {
          if (this.responseType === "" || this.responseType === "text") post(this.__awUrl, this.responseText);
          else if (this.responseType === "json") post(this.__awUrl, JSON.stringify(this.response));
        } catch (e) {}
      });
    }
    return send.apply(this, a);
  };
})();
