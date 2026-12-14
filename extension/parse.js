// 매물 응답 해석. 네이버 응답 형식이 바뀌어도 버티도록 열 이름 후보를 여러 개 둔다.
(function (root) {
  const pick = (o, keys) => { for (const k of keys) if (o[k] != null && o[k] !== "") return o[k]; return null; };
  const ID = ["articleNo", "articleNumber", "articleId", "atclNo"];
  const PRICE = ["dealOrWarrantPrc", "dealPrice", "dealOrWarrantPrice", "prc", "price", "sellPrice", "dealAmount"];
  const AREA = ["area2", "exclusiveArea", "exclusiveSpace", "spc2", "netArea", "exclusiveAreaSize"];
  const TYPE = ["tradeTypeName", "tradeType", "tradTpNm", "tradeTypeCode", "tradTpCd", "dealType"];
  const FLOOR = ["floorInfo", "flrInfo", "floor", "floorText"];
  const DONG = ["buildingName", "bildNm", "dongName", "buildingNo", "dong"];
  const CONFIRM = ["articleConfirmYmd", "atclCfmYmd", "confirmYmd", "verificationDate", "confirmDate", "exposureStartDate"];
  const SAME = ["sameAddrCnt", "sameAddressCount", "realtorCount"];
  const DESC = ["articleFeatureDesc", "atclFetrDesc", "featureDesc", "articleDesc", "description"];
  const TAGS = ["tagList", "tags"];
  const DIR = ["direction", "directionName"];
  const REDACT = /realtor|cpPc|cp_|phone|tel|agent|broker|representative|cellPhone|email/i;

  // "24억 5,000" → 245000 (만원), "9,500" → 9500, 2450000000(원) → 245000
  function parsePrice(v) {
    if (v == null) return null;
    if (typeof v === "number") return v >= 1e7 ? Math.round(v / 1e4) : v;
    const s = String(v).replace(/\s/g, "");
    const m = s.match(/^([\d,.]+)억([\d,]*)/);
    if (m) return Math.round(parseFloat(m[1].replace(/,/g, "")) * 10000) + (m[2] ? parseInt(m[2].replace(/,/g, ""), 10) : 0);
    const n = parseFloat(s.replace(/,/g, ""));
    if (!isFinite(n)) return null;
    return n >= 1e7 ? Math.round(n / 1e4) : n;
  }
  function isSale(o) {
    const t = pick(o, TYPE);
    if (t == null) return true;
    const s = String(t);
    if (/전세|월세|단기|B1|B2|B3|LEASE|RENT/i.test(s)) return false;
    return true;
  }
  function floorOf(v) {
    if (v == null) return { floor: null, total: null };
    const s = String(v);
    const m = s.match(/^([^/]+)\/(\d+)/);
    return m ? { floor: m[1], total: +m[2] } : { floor: s, total: null };
  }
  function toArticle(o) {
    const id = pick(o, ID), price = parsePrice(pick(o, PRICE));
    if (id == null || price == null || !isSale(o)) return null;
    const area = parseFloat(pick(o, AREA));
    const f = floorOf(pick(o, FLOOR));
    const desc = pick(o, DESC), tags = pick(o, TAGS);
    return {
      // 설명·태그는 세 낀 매물(세안고)을 가려내는 데만 쓴다
      desc: typeof desc === "string" ? desc.slice(0, 120) : null,
      tags: Array.isArray(tags) ? tags.filter((t) => typeof t === "string").slice(0, 8) : null,
      dir: pick(o, DIR),
      id: String(id), price, area: isFinite(area) ? area : null,
      floor: f.floor, floors: f.total, dong: pick(o, DONG),
      confirmed: pick(o, CONFIRM), same: pick(o, SAME),
      complexNo: o.complexNo != null ? String(o.complexNo) : null,
    };
  }
  function walk(json, fn, depth = 0) {
    if (depth > 7 || json == null || typeof json !== "object") return;
    if (Array.isArray(json)) { json.forEach((x) => walk(x, fn, depth + 1)); return; }
    fn(json);
    for (const v of Object.values(json)) if (v && typeof v === "object") walk(v, fn, depth + 1);
  }
  function extractArticles(json) {
    const out = [];
    walk(json, (o) => { if (pick(o, ID) != null) { const a = toArticle(o); if (a) out.push(a); } });
    return out;
  }
  function extractComplex(json) {
    let found = null;
    walk(json, (o) => {
      if (found) return;
      const name = o.complexName || o.hscpNm || o.complexNm;
      if (name && typeof name === "string") found = { no: o.complexNo != null ? String(o.complexNo) : (o.hscpNo != null ? String(o.hscpNo) : null), name };
    });
    return found;
  }
  // 디버그용 표본: 중개사 정보는 지우고 배열은 앞 3개만 남긴다.
  function redact(json, depth = 0) {
    if (depth > 7 || json == null || typeof json !== "object") return json;
    if (Array.isArray(json)) return json.slice(0, 3).map((x) => redact(x, depth + 1));
    const o = {};
    for (const [k, v] of Object.entries(json)) if (!REDACT.test(k)) o[k] = redact(v, depth + 1);
    return o;
  }
  // 같은 집을 여러 중개사가 올린 경우를 묶는다 (동·층·면적·가격이 같으면 한 집으로 본다)
  function dedupe(articles) {
    const seen = new Map();
    for (const a of articles) {
      const k = [a.dong || "", a.floor || "", a.area || "", a.price].join("|");
      if (!seen.has(k)) seen.set(k, a);
    }
    return [...seen.values()];
  }
  const api = { parsePrice, extractArticles, extractComplex, redact, dedupe };
  if (typeof module !== "undefined" && module.exports) module.exports = api;
  else root.AW = api;
})(typeof self !== "undefined" ? self : this);
