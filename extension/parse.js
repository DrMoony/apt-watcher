// 매물 응답 해석. 네이버 응답 형식이 바뀌어도 버티도록 열 이름 후보를 여러 개 둔다.
(function (root) {
  const pick = (o, keys) => { for (const k of keys) if (o[k] != null && o[k] !== "") return o[k]; return null; };
  const ID = ["articleNo", "articleNumber", "articleId", "atclNo"];
  const COMPLEX_NAME = ["complexName", "hscpNm", "complexNm"];
  const PRICE = ["dealOrWarrantPrc", "dealPrice", "dealOrWarrantPrice", "prc", "price", "sellPrice", "dealAmount"];
  const AREA = ["area2", "exclusiveArea", "exclusiveSpace", "spc2", "netArea", "exclusiveAreaSize"];
  const TYPE = ["tradeTypeName", "tradeType", "tradTpNm", "tradeTypeCode", "tradTpCd", "dealType"];
  const FLOOR = ["floorInfo", "flrInfo", "floor", "floorText"];
  const DONG = ["buildingName", "bildNm", "dongName", "buildingNo", "dong"];
  const CONFIRM = ["articleConfirmYmd", "atclCfmYmd", "confirmYmd", "verificationDate", "confirmDate", "exposureStartDate"];
  const SAME = ["sameAddrCnt", "sameAddressCount", "realtorCount"];
  const DESC = ["articleFeatureDesc", "atclFetrDesc", "featureDesc", "articleDesc", "articleFeatureDescription", "description"];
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
  // 거래 유형이 비어 있지 않고 매매라고 적혀 있을 때만 참 (지도 화면처럼 여러 유형이 섞일 수 있는 곳에서 쓴다)
  const saysSale = (o) => /매매|^A1$/.test(String(pick(o, TYPE) ?? ""));
  function floorOf(v) {
    if (v == null) return { floor: null, total: null };
    const s = String(v);
    const m = s.match(/^([^/]+)\/(\d+)/);
    return m ? { floor: m[1], total: +m[2] } : { floor: s, total: null };
  }
  // 12-23 저장본과 같은 매물번호끼리 대조해 확인한 짝만 둔다. 모르는 코드는 원래 값으로 남긴다
  const DIR_NAME = { SS: "남향", ES: "남동향", WS: "남서향", EE: "동향", WW: "서향", NN: "북향", EN: "북동향", WN: "북서향" };
  // 옛 화면의 동 이름은 20곳 모두 "146동" 꼴이었다. 새 화면은 "146"만 줘서, 같은 집으로 이어지게 맞춘다
  const dongName = (v) => (/^\d+$/.test(String(v ?? "").trim()) ? `${String(v).trim()}동` : v);
  // fin.land 매물은 가격·면적·층이 안쪽 객체에 나뉘어 있다. 옛 화면과 같은 이름과 단위로 옮긴다
  // (12-24에 받은 단지 매물 목록과 광고 응답에서 확인한 모양)
  function flatten(o) {
    const p = o.priceInfo, s = o.spaceInfo, d = o.articleDetail || {}, f = d.floorDetailInfo || o.floorDetailInfo, v = o.verificationInfo;
    if (!p || typeof p !== "object") return o;
    const area = s && parseFloat(s.exclusiveSpace);
    const day = v && String(v.articleConfirmDate || "").replace(/\D/g, "").slice(0, 8);
    const floor = /^[^/]+\/\d+/.test(d.floorInfo || "") ? d.floorInfo
      : f && f.targetFloor ? (f.totalFloor ? `${f.targetFloor}/${f.totalFloor}` : f.targetFloor) : d.floorInfo || null;
    return Object.assign({}, o, { dealPrice: p.dealPrice, floorInfo: floor, dongName: dongName(o.dongName) },
      isFinite(area) && { exclusiveSpace: Math.floor(area) }, // 옛 화면의 전용면적은 소수점 아래를 버린 값이었다
      day && day.length === 8 && { articleConfirmYmd: day },
      d.direction && { direction: DIR_NAME[d.direction] || d.direction }, d.articleFeatureDescription && { articleFeatureDescription: d.articleFeatureDescription });
  }
  function toArticle(raw) {
    const o = flatten(raw);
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
      complexNo: pick(o, ["complexNo", "complexNumber"]) != null ? String(pick(o, ["complexNo", "complexNumber"])) : null, sale: saysSale(o),
    };
  }
  function walk(json, fn, depth = 0) {
    if (depth > 7 || json == null || typeof json !== "object") return;
    if (Array.isArray(json)) { json.forEach((x) => walk(x, fn, depth + 1)); return; }
    fn(json);
    for (const v of Object.values(json)) if (v && typeof v === "object") walk(v, fn, depth + 1);
  }
  function extractArticles(json, diagnostics) {
    const out = [];
    if (diagnostics) diagnostics.articleCandidates = 0;
    walk(json, (o) => {
      if (pick(o, ID) == null) return;
      if (diagnostics) diagnostics.articleCandidates++;
      const a = toArticle(o);
      if (a) out.push(a);
    });
    return out;
  }
  function extractComplex(json, diagnostics) {
    let found = null;
    const fields = diagnostics ? new Set() : null;
    walk(json, (o) => {
      if (fields) for (const k of COMPLEX_NAME) if (Object.hasOwn(o, k)) fields.add(k);
      if (found) return;
      const name = o.complexName || o.hscpNm || o.complexNm;
      if (name && typeof name === "string") found = { no: o.complexNo != null ? String(o.complexNo) : (o.hscpNo != null ? String(o.hscpNo) : null), name };
    });
    if (diagnostics) diagnostics.nameFields = COMPLEX_NAME.filter((k) => fields.has(k));
    return found;
  }
  // 매물이 들어 있어도 단지 매물 목록이 아닌 응답: 평형별 호가 요약, 최근 본 단지, 광고
  const isNotListing = (path) => /\/(asking-price|recentView|advertisement)(\/|$)/i.test(path);
  // 지도 화면의 단지 요약: 이름과 번호가 한 객체에 같이 있다
  function extractSummary(path, json) {
    const c = /\/mapComplexSummaryInfo$/.test(path) && json && json.result && json.result.complexInfo;
    if (!c || c.complexNumber == null || typeof c.name !== "string" || !c.name.trim()) return null;
    const n = json.result.articleCountInfoDto;
    return { no: String(c.complexNumber), name: c.name, dealCount: n && typeof n.dealCount === "number" ? n.dealCount : null };
  }
  // 객체 안에 적힌 단지번호를 모두 모은다 (요청이 한 단지만 묻는지, 응답에 다른 단지가 섞였는지 볼 때)
  function complexNos(json) {
    const out = new Set();
    (function visit(node, key, depth) {
      if (node == null || depth > 10) return;
      if (typeof node !== "object") { if (/^(complex|hscp)(nos?|numbers?)$/i.test(key) && node !== "") out.add(String(node)); }
      else if (Array.isArray(node)) node.forEach((v) => visit(v, key, depth + 1));
      else for (const [k, v] of Object.entries(node)) visit(v, k, depth + 1);
    })(json, "", 0);
    return out;
  }
  // 단지 매물 목록 한 쪽. 목록 한 칸은 같은 집 묶음이고, 대표 매물과 묶음 안 매물에 같은 번호가 겹쳐 나온다.
  // 묶음마다 번호가 같은 것은 한 번만 세고, same에는 옛 화면처럼 그 묶음의 매물 수를 적는다.
  // unparsed: 전세·월세가 아닌데 가격·면적·거래 유형을 읽지 못한 매물 수. 있으면 끝까지 읽었다고 하지 않는다.
  function extractListPage(path, json) {
    const r = json && json.result;
    if (!/\/complex\/article\/list$/.test(path) || !r || !Array.isArray(r.list)) return null;
    const groups = r.list.map((item) => {
      const ids = new Set(), good = new Map(), bad = new Set();
      walk(item, (o) => {
        const id = pick(o, ID);
        if (id == null) return;
        ids.add(String(id));
        if (!isSale(o)) return;
        const a = toArticle(o);
        if (a && a.sale && a.area != null) { if (!good.has(a.id)) good.set(a.id, a); } else bad.add(String(id));
      });
      const articles = [...good.values()];
      for (const a of articles) a.same = ids.size;
      return { ids: [...ids], articles, unparsed: ids.size ? [...bad].filter((id) => !good.has(id)).length : 1 };
    });
    return { groups, hasNext: typeof r.hasNextPage === "boolean" ? r.hasNextPage : null, total: typeof r.totalCount === "number" ? r.totalCount : null };
  }
  // 옛 저장본에 없던 꼴의 방향과 동 이름. 새 코드가 나오면 실행 기록에서 알아볼 수 있게 센다
  function oddValues(articles) {
    const out = { dir: {}, dong: {} };
    const add = (o, v) => { const k = String(v).slice(0, 12); o[k] = (o[k] || 0) + 1; };
    for (const a of articles) {
      if (!/^(남|북|동|서|남동|남서|북동|북서)향$/.test(a.dir ?? "")) add(out.dir, a.dir);
      if (!/^\d+동$/.test(a.dong ?? "")) add(out.dong, a.dong);
    }
    return out;
  }
  function rowIds(json) {
    const out = [];
    walk(json, (o) => { const id = pick(o, ID); if (id != null) out.push(String(id)); });
    return out;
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
  const api = { ID, REDACT, isNotListing, extractSummary, complexNos, extractListPage, oddValues, rowIds, parsePrice, extractArticles, extractComplex, redact, dedupe };
  if (typeof module !== "undefined" && module.exports) module.exports = api;
  else root.AW = api;
})(typeof self !== "undefined" ? self : this);
