// 페이지 안에서 실행된다. 페이지가 스스로 받은 JSON 응답을 복사해 content.js로 넘길 뿐,
// 네이버에 새 요청을 보내거나 페이지를 조작하지 않는다.
(() => {
  if (window.__awHook) return;
  window.__awHook = true;
  const want = (u) => /\/api\/|front-api|article|complex/i.test(String(u || ""));
  const post = (url, responseUrl, status, text, req) => {
    const c = typeof text === "string" && text.length <= 4e6 && text.trimStart()[0];
    const body = c === "{" || c === "[" ? text : null;
    const bodyKind = body !== null ? "json" : typeof text !== "string" ? "unread"
      : text.length > 4e6 ? "oversize" : c ? "non-json" : "empty";
    window.postMessage({ __aw: 1, url: String(url), responseUrl, status, bodyKind, body, ...req }, location.origin);
  };
  // 요청 본문은 단지번호가 들어갔는지 대조하는 데만 쓴다 (content.js가 필드 이름과 일치 여부만 남긴다)
  const reqInfo = (method, body) => {
    const text = typeof body === "string" ? body : body instanceof URLSearchParams ? String(body) : null;
    const ok = text !== null && text.length <= 65536;
    return { method: String(method || "GET").toUpperCase(), requestBody: ok ? text : null, requestBodyKind: body == null || body === "" ? "none" : ok ? "text" : text !== null ? "oversize" : "unread" };
  };
  const fetchInfo = async (input, init) => {
    const isReq = !!input && typeof input === "object" && typeof input.clone === "function";
    const method = (init && init.method) || (isReq ? input.method : "GET");
    if (init && init.body != null) return reqInfo(method, init.body);
    return reqInfo(method, isReq && input.body ? await input.clone().text() : null);
  };
  const origFetch = window.fetch;
  window.fetch = async function (...args) {
    let info = null;
    // Request 본문은 보내고 나면 읽을 수 없어서, 보내기 전에 복사해 둔다
    try { if (want(args[0] && args[0].url ? args[0].url : args[0])) info = fetchInfo(args[0], args[1]).catch(() => ({})); } catch (e) {}
    const res = await origFetch.apply(this, args);
    try {
      const url = args[0] && args[0].url ? args[0].url : String(args[0]);
      if (want(url)) {
        const report = async (text) => post(url, res.url, res.status, text, await info);
        res.clone().text().then(report, () => report());
      }
    } catch (e) {}
    return res;
  };
  const open = XMLHttpRequest.prototype.open, send = XMLHttpRequest.prototype.send;
  XMLHttpRequest.prototype.open = function (method, url, ...rest) { this.__awUrl = url; this.__awMethod = method; return open.call(this, method, url, ...rest); };
  XMLHttpRequest.prototype.send = function (...a) {
    const url = this.__awUrl;
    if (want(url)) {
      const info = reqInfo(this.__awMethod, a[0]);
      this.addEventListener("loadend", () => {
        let text;
        try {
          if (this.responseType === "" || this.responseType === "text") text = this.responseText;
          else if (this.responseType === "json") text = this.response === null ? undefined : JSON.stringify(this.response);
        } catch (e) {}
        post(url, this.responseURL, this.status, text, info);
      }, { once: true });
    }
    return send.apply(this, a);
  };
})();
