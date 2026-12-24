// 응답 구조 진단. 값은 옮기지 않고 필드 이름, 요청한 단지번호와의 일치 여부, 거래 유형 코드, 쪽 정보만 요약한다.
// 매물 해석(parse.js)과 따로 두어, 여기서 본 것이 저장 여부에 영향을 주지 않게 한다.
(function (root) {
  const AW = typeof module !== "undefined" && module.exports ? require("./parse.js") : root.AW;
  const SAFE = /^[A-Za-z_][\w-]{0,47}$/;
  const COMPLEX_KEY = /(complex|hscp)_?(no|num|number|id|code|seq)s?$/i;
  const NAME_KEY = /(complex|hscp).*(name|nm)$/i;
  const TYPE_KEY = /trad(e|ing)?_?(type|tp)|dealtype/i;
  const TYPE_VALUE = /^([A-Z][A-Z0-9_]{0,15}|매매|전세|월세|단기임대)$/;
  const PAGE_KEY = /more|next|last|cursor|page|total|count|cnt|size|offset/i;
  const COUNT_KEY = /(count|cnt)$/i, GROUP_KEY = /same|dup|group|realtor|article/i;
  const MAX_FIELDS = 120, MAX_NODES = 100000, MAX_DEPTH = 10;
  const norm = (s) => String(s || "").replace(/\(.*?\)|\s/g, "");
  const typeOf = (v) => (v === null ? "null" : Array.isArray(v) ? "array" : typeof v);
  const bump = (o, k, n = 1) => { o[k] = (o[k] || 0) + n; };
  const isRow = (o) => AW.ID.some((k) => o[k] != null && o[k] !== "");
  const eachChild = (node, fn) => {
    if (Array.isArray(node)) node.forEach((v) => fn(null, v));
    else for (const [k, v] of Object.entries(node)) if (!AW.REDACT.test(k) || /^representative(?!.*(realtor|agent|broker))/i.test(k) || (COUNT_KEY.test(k) && typeof v === "number")) fn(k, v); // 중개사 쪽은 몇 곳인지만 본다
  };
  const step = (path, key) => (key === null ? `${path}[]` : `${path ? path + "." : ""}${SAFE.test(key) ? key : "*"}`);

  // 매물번호가 있는 객체와, 그것을 담은 목록 한 칸(가격이나 단지번호가 옆 객체에 나뉘어 있을 수 있다)을 찾는다
  function findRows(json) {
    const units = new Set(), rowPaths = {};
    let rows = 0, nodes = 0;
    (function visit(node, path, unit, depth) {
      if (!node || typeof node !== "object" || depth > MAX_DEPTH || ++nodes > MAX_NODES) return;
      if (!Array.isArray(node) && isRow(node)) { rows++; bump(rowPaths, path); units.add(unit || node); }
      eachChild(node, (k, v) => visit(v, step(path, k), k === null ? v : unit, depth + 1));
    })(json, "", null, 0);
    return { units, rowPaths, rows, truncated: nodes > MAX_NODES };
  }

  function describe(json, { target = null, names = [] } = {}) {
    const wanted = new Set(names.map(norm).filter(Boolean));
    const { units, rowPaths, rows, truncated } = findRows(json);
    const out = { rows, rowPaths, items: { target: 0, other: 0, none: 0 }, itemFields: {}, fields: {}, complexIds: {}, targetAt: {}, nameFields: {}, nameAt: {}, tradeTypes: {}, paging: {}, groupCounts: {} };
    if (truncated) out.truncated = true;
    let nodes = 0;
    const put = (o, k, v) => { if (k in o || Object.keys(o).length < MAX_FIELDS) o[k] = v; };
    // 같은 집 묶음 단서: 매물 한 칸에 적힌 개수와 하위 목록 길이를 더해, 묶기 전 매물 수를 가늠한다
    const group = (path, n) => { const g = out.groupCounts[path] = out.groupCounts[path] || { rows: 0, sum: 0 }; g.rows++; g.sum += n; };
    function scalar(key, v, path, item) {
      if (key === null) return;
      const isTarget = target != null && v !== null && String(v) === String(target);
      if (isTarget) bump(out.targetAt, path);
      if (item && typeof v === "number" && COUNT_KEY.test(key) && GROUP_KEY.test(key)) group(path, v);
      if (COMPLEX_KEY.test(key)) {
        const kind = v === null || v === "" ? "empty" : target == null ? "unknown" : isTarget ? "target" : "other";
        bump(out.complexIds[path] = out.complexIds[path] || {}, kind);
        if (item && (kind === "target" || kind === "other")) item[kind] = true;
      }
      if (NAME_KEY.test(key)) out.nameFields[path] = v ? "text" : out.nameFields[path] || "empty";
      if (typeof v === "string" && wanted.has(norm(v))) bump(out.nameAt, path);
      if (TYPE_KEY.test(key)) bump(out.tradeTypes[path] = out.tradeTypes[path] || {}, v === null || v === "" ? "empty" : TYPE_VALUE.test(String(v)) ? String(v) : "기타");
      // 쪽 정보는 참·거짓과 숫자만 처음 값과 마지막 값을 남긴다. 문자열(커서)은 종류만 남긴다
      if (!item && PAGE_KEY.test(key)) {
        const keep = typeof v === "boolean" || typeof v === "number" ? v : undefined;
        put(out.paging, path, { type: typeOf(v), first: keep, last: keep });
      }
    }
    (function visit(node, path, key, item, depth) {
      if (depth > MAX_DEPTH || ++nodes > MAX_NODES) return;
      const opened = !item && node && typeof node === "object" && units.has(node);
      if (opened) item = {};
      if (path && key !== null) put(item ? out.itemFields : out.fields, path, typeOf(node));
      if (item && Array.isArray(node) && key && GROUP_KEY.test(key)) group(path + "[]", node.length);
      if (!node || typeof node !== "object") scalar(key, node, path, item);
      // 배열 안의 값은 배열 이름으로 본다 (complexNumbers: [1, 2])
      else eachChild(node, (k, v) => visit(v, step(path, k), k === null && (!v || typeof v !== "object") ? key : k, item, depth + 1));
      if (opened) out.items[item.target && !item.other ? "target" : item.other ? "other" : "none"]++;
    })(json, "", null, null, 0);
    return out;
  }

  const parseMaybe = (s) => { try { return /^\s*[[{]/.test(s) ? JSON.parse(s) : s; } catch (e) { return s; } };
  const fromParams = (ps) => { const o = {}; for (const [k, v] of ps) o[k] = k in o ? [].concat(o[k], parseMaybe(v)) : parseMaybe(v); return o; };
  // 요청 주소와 본문에 단지번호가 들어갔는지. 값 대신 필드 이름과 일치 여부만 남긴다
  function requestParts(url, requestBody) {
    const parts = { query: fromParams(url.searchParams) };
    if (typeof requestBody === "string" && requestBody) {
      const body = parseMaybe(requestBody);
      parts.body = typeof body === "string" ? fromParams(new URLSearchParams(body)) : body;
    }
    return parts;
  }
  function describeRequest({ url, method, requestBody, requestBodyKind }, target) {
    const d = describe(requestParts(url, requestBody), { target });
    return { method: method || null, bodyKind: requestBodyKind || null, fields: Object.assign({}, d.fields, d.itemFields),
      targetInPath: target != null && url.pathname.split("/").includes(String(target)),
      complexIds: d.complexIds, targetAt: d.targetAt, tradeTypes: d.tradeTypes, paging: d.paging };
  }
  // 경로 안의 번호(단지·매물)는 지운다
  const cleanPath = (p, target) => p.slice(0, 180).split("/").map((s) => (/^\d+$/.test(s) ? (target != null && s === String(target) ? "{target}" : "{n}") : s)).join("/");

  // 같은 경로의 응답을 합친다. 숫자는 더하고, 쪽 정보는 마지막 값만 바꾼다
  function merge(a, b) {
    for (const [k, v] of Object.entries(b)) {
      if (k === "paging") { for (const [p, x] of Object.entries(v)) { if (a.paging[p]) Object.assign(a.paging[p], { type: x.type, last: x.last }); else a.paging[p] = x; } }
      else if (Array.isArray(v)) a[k] = k === "rowsPerResponse" ? (a[k] || []).concat(v).slice(0, 20) : [...new Set([...(a[k] || []), ...v])];
      else if (v && typeof v === "object") a[k] = merge(a[k] || {}, v);
      else if (typeof v === "number" && typeof a[k] === "number" && k !== "status") a[k] += v;
      else if (typeof v === "boolean") a[k] = a[k] || v;
      else if (v != null && !(a[k] === "text" && v === "empty")) a[k] = v;
    }
    return a;
  }
  // 비어 있는 칸은 빼서 기록을 짧게 한다
  function compact(o) {
    if (!o || typeof o !== "object" || Array.isArray(o)) return o;
    return Object.fromEntries(Object.entries(o).map(([k, v]) => [k, compact(v)]).filter(([, v]) => v !== undefined && !(v && typeof v === "object" && !Array.isArray(v) && !Object.keys(v).length)));
  }

  // 매물이나 단지 이름이 있는 응답은 kept에 따로 모아, 시세·대출 같은 응답이 많아도 밀려나지 않게 한다
  function createLog({ target = null, names = [], limit = 24, keptLimit = 60 } = {}) {
    const kept = new Map(), general = new Map();
    let omitted = 0, keptOmitted = 0, order = 0;
    function add(data, json, shape, base) {
      let url, reqUrl;
      try { url = new URL(data.responseUrl || data.url, base); reqUrl = new URL(data.url, base); } catch (e) { return; }
      if (!/^https?:$/.test(url.protocol)) return;
      const path = cleanPath(url.pathname, target), d = json ? describe(json, { target, names }) : null;
      const has = (o) => Object.keys(o).length > 0;
      const important = /article|atcl/i.test(path) || !!(d && (d.rows || has(d.nameFields) || has(d.nameAt)));
      const entry = Object.assign({ order: ++order, host: url.hostname, path, status: data.status ?? null, count: 1,
        topKeys: json && !Array.isArray(json) ? Object.keys(json).filter((k) => SAFE.test(k)).sort().slice(0, 16) : [] }, shape);
      if (d && (important || /complex/i.test(path))) {
        entry.fields = d.fields; entry.complexIds = d.complexIds; entry.targetAt = d.targetAt;
      }
      if (important) {
        entry.request = describeRequest({ url: reqUrl, method: data.method, requestBody: data.requestBody, requestBodyKind: data.requestBodyKind }, target);
        if (d) Object.assign(entry, { rowsPerResponse: [d.rows], rowPaths: d.rowPaths, items: d.items, itemFields: d.itemFields, complexNameFields: d.nameFields, nameAt: d.nameAt, tradeTypes: d.tradeTypes, paging: d.paging, groupCounts: d.groupCounts, truncated: d.truncated });
      }
      const key = [data.method || "", url.hostname, path, entry.status, entry.bodyKind].join(" ");
      const into = important || kept.has(key) ? kept : general;
      let previous = into.get(key);
      if (into === kept && !previous && general.has(key)) { previous = general.get(key); general.delete(key); kept.set(key, previous); }
      if (previous) { const first = previous.order; merge(Object.assign(previous, { paging: previous.paging || {} }), Object.assign({ paging: {} }, entry)); previous.order = first; }
      else if (into.size < (into === kept ? keptLimit : limit)) into.set(key, entry);
      else if (into === kept) keptOmitted++; else omitted++;
    }
    return { add, report: () => ({ kept: [...kept.values()].map(compact), keptOmitted, responses: [...general.values()].map(compact), responsesOmitted: omitted }) };
  }
  const api = { requestParts, describe, describeRequest, cleanPath, createLog, compact };
  if (typeof module !== "undefined" && module.exports) module.exports = api;
  else root.AWDiag = api;
})(typeof self !== "undefined" ? self : this);
