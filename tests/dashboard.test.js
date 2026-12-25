// node tests/dashboard.test.js
// HTML에 들어 있는 계산 함수를 브라우저와 네트워크 없이 검증한다.
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const html = fs.readFileSync(path.join(__dirname, "../web/index.html"), "utf8");
const script = html.split("<script>")[1].split("</script>")[0];
const context = vm.createContext({ document: { getElementById: () => null } });
const { state, askStats, tradeMedian, askBase, money, gapChange, kbCheck, spanStats, marketAverage, monthEffects, treemap, riseMarks, flowSignal, absorbStats, schoolName, naverMap, schoolFacts, academyFacts, genderFacts, applyFacts } = vm.runInContext(
  script.slice(0, script.indexOf("(function theme()")) +
  "\n({ state, askStats, tradeMedian, askBase, money, gapChange, kbCheck, spanStats, marketAverage, monthEffects, treemap, riseMarks, flowSignal, absorbStats, schoolName, naverMap, schoolFacts, academyFacts, genderFacts, applyFacts })", context);
state.data = { today: "2026-12-16" };
const prior = { date: "2026-12-15", min: 220000, n: 4, rawCount: 200, f: null, x: {min: 220000, n: 4} };
const now = { date: state.data.today, min: 225000, n: 3, rawCount: 40, cheapest: {delta: 5000} };
const watch = {
  asks: [prior, now], median90: 250000,
  trades: [
    {date: "2026-12-16", price: 260000},
    {date: "2026-12-15", price: 240000},
    {date: "2026-12-14", price: 300000, cancelled: true},
    {date: "2026-12-14", price: 300000, direct: true},
    {date: "2026-12-14", price: 300000, suspect: "중복 의심"},
    {date: "2026-09-01", price: 300000}
  ]
};
assert.equal(state.askMode, "all");
assert.equal(tradeMedian(watch, prior.date), 240000);
const stats = askStats(watch);
assert.equal(stats.delta, 5000);
assert.equal(stats.gap, -25000);
assert.equal(stats.widening, 5000); // 호가가 올랐지만 실거래 중앙값이 더 올라서 차이는 커진다.
assert.equal(stats.countDelta, -1);
assert.match(stats.warning, /200건에서 40건/);
assert.equal(money(-2000), "2,000만원");
assert.match(gapChange(-1000), /좁아짐/);
assert.equal(askBase(prior, "f"), null);
state.askMode = "x";
assert.equal(askStats(watch).n, 0);
assert.equal(askStats(watch).countDelta, -4);
assert.equal(askStats(watch).gap, null);
assert.equal(askStats(watch).b, null);
state.askMode = "all";
watch.asks = [prior, {date: state.data.today, n: 0, min: null}];
assert.equal(askStats(watch).b.min, null);
assert.equal(askStats(watch).countDelta, -4);
watch.asks = [{...prior, src: "kb"}, {...now, src: "kb", cheapest: undefined}];
assert.equal(askStats(watch).delta, 5000);
assert.equal(askBase(watch.asks[0], "f"), null);
watch.asks[0].date = "2026-12-14";
assert.equal(askStats(watch).delta, null);
assert.equal(askStats(watch).widening, null);
assert.equal(askStats(watch).countDelta, null);
const kb = { lo: 275000, ads: 321 };
assert.equal(kbCheck({ ads: 335 }, { min: 250000 }, kb).diff, -25000);
assert.equal(kbCheck({ ads: 335 }, { min: 250000 }, kb).short, false);
assert.equal(kbCheck({ ads: 13 }, { min: 250000 }, kb).short, true);
assert.equal(kbCheck({ ads: 1 }, { min: 250000 }, { lo: 275000, ads: 11 }).short, false); // 원래 매물이 적은 평형
assert.equal(kbCheck({ src: "kb", ads: 13 }, { min: 1 }, kb), null);
assert.equal(kbCheck({ ads: 5 }, null, { none: true }), null);
// 거래량 반영 평균: 비싼 단지만 많이 팔려도 같은 단지 가격이 그대로면 변화율은 0
const deals = (price, dates) => dates.map((date) => ({ date, price, area: 84 }));
const cheap = { trades: deals(100000, ["2026-12-01", "2026-08-01", "2026-08-02", "2026-08-03"]) };
const rich = { trades: deals(300000, ["2026-12-01", "2026-12-02", "2026-12-03", "2026-12-04", "2026-12-05", "2026-12-06", "2026-08-01", "2026-08-02"])
  .concat([{ date: "2026-12-07", price: 900000, area: 84, cancelled: true }]) };
const spans = [cheap, rich].map((w) => spanStats(w, 3));
assert.equal(spans[0].now.n, 1); assert.equal(spans[0].prev.n, 3); assert.equal(spans[1].now.n, 6);
const avg = marketAverage(spans.concat(spanStats({ trades: [] }, 3)));
assert.equal(avg.n, 7);
assert.equal(Math.round(avg.avg), Math.round((1 * 100000 + 6 * 300000) / 7)); // 거래량 × 실거래가 ÷ 전체 거래량
assert.equal(Math.round(avg.raw), Math.round((avg.avg / 180000 - 1) * 100));
assert.deepEqual(Array.from(riseMarks({ trades: [{ date: "2026-05-03", price: 12, area: 1 }, { date: "2026-05-01", price: 10, area: 1 }, { date: "2026-05-04", price: 11, area: 1 }, { date: "2026-12-04", price: 20, area: 1 }] }), (m) => m.up), [true, false]);
assert.ok(avg.change === null || Math.abs(avg.change) < 1e-9);
const fx = monthEffects([cheap, rich], ["202608", "202612"]);
assert.ok(Math.abs(fx.month[0] - fx.month[1]) < 1e-6);
const tiles = treemap([{ value: 6 }, { value: 0 }, { value: 3 }, { value: 1 }], 0, 0, 100, 50);
assert.equal(tiles.length, 3);
tiles.forEach((r) => { assert.ok(Math.abs(r.w * r.h - r.item.value * 500) < 1e-6); assert.ok(r.x + r.w <= 100.001 && r.y + r.h <= 50.001); });
// 호가와 실거래 차이, 매물 수 증감: 두 날 모두 있는 평형끼리만 견준다
{
  const { askGap, askCount } = vm.runInContext("({ askGap, askCount })", context);
  const deals = [1, 2, 3].map((d) => ({ date: `2026-12-0${d}`, price: 200000, area: 84.9 }));
  const row = (date, median, n, more) => ({ date, median, n, ...more });
  const a = { id: "a", trades: deals, median90: 200000, asks: [row("2026-12-09", 210000, 10), row("2026-12-15", 220000, 12), row("2026-12-16", 220000, 11)] };
  const b = { id: "b", trades: deals, median90: 200000, asks: [row("2026-12-15", 240000, 5), row("2026-12-16", 260000, 9)] };
  const gap = askGap([a, b]);
  assert.equal(gap.points.map((p) => p.date + " " + p.v.toFixed(1)).join(), "2026-12-09 10.0,2026-12-15 15.0,2026-12-16 20.0"); // 9일은 a의 변화만 이어 붙인다
  assert.equal(askGap([{ ...a, trades: deals.slice(1) }]), null); // 실거래가 적은 평형은 세지 않는다
  assert.equal(askCount([a, b], 1).change, 3);
  assert.equal(askCount([a, b], 7).change, 1); // b는 7일 전 기록이 없어 빠진다
  assert.equal(askCount([a, b], 28).change, null);
  assert.equal(askCount([a, b], 1).total, 20);
  b.asks[1].partial = true;
  assert.equal(askCount([a, b], 1).change, -1);
  assert.equal(askCount([], 1), null);
}
console.log("dashboard tests ok");

// 거래대금 신호: 앞쪽은 거래가 많고 값이 오르다가, 끝에서 거래가 줄고 값이 내리면 "거래대금↓ 가격↓" 칸
{
  const months = Array.from({ length: 24 }, (_, i) => `${2024 + Math.floor(i / 12)}${String(i % 12 + 1).padStart(2, "0")}`);
  const trades = months.flatMap((m, i) => Array.from({ length: i < 18 ? 3 : 1 }, () =>
    ({ date: `${m.slice(0, 4)}-${m.slice(4)}-10`, price: i < 18 ? 100 + i : 118 - (i - 17) * 2, area: 1 })));
  const s = flowSignal([{ trades }], months);
  assert.equal(s.month, "202511");
  assert.equal(s.cell, 3);
  assert.ok(s.now.money < 1 && s.now.move < 0);
  assert.equal(s.rows.reduce((a, r) => a + r.n, 0), 6); // 14번째 달부터 석 달 뒤를 알 수 있는 19번째 달까지
  assert.ok(s.rows[0].n > 0);
}
// 호가 소진: 최근 7일만 센다
{
  state.data = { today: "2026-12-18" };
  const w = { trades: [{ date: "2026-12-01", price: 1, area: 1 }, { date: "2026-11-01", price: 1, area: 1 }, { date: "2026-12-10", price: 1, area: 1 }],
    asks: [{ date: "2026-12-01", n: 9, out: 5, in: 5 }, { date: "2026-12-16", n: 9, out: 1, in: 2 },
      { date: "2026-12-17", n: 10, out: 2, in: 3, gone: { from: 100, to: 110 } }, { date: "2026-12-18", n: 12, out: 0, in: 2, gone: { from: 110, to: 105 } }] };
  const a = absorbStats([w]);
  assert.deepEqual([a.days, a.out, a.add, a.up, a.down, a.same, a.homes, a.sold], [3, 3, 7, 1, 1, 0, 12, 3]);
  assert.equal(absorbStats([{ trades: [], asks: [{ date: "2026-12-18", n: 3 }] }]), null);
}

// 동네: 학교 이름 줄이기, 지도 링크
assert.equal(schoolName("서울가락초등학교"), "가락초");
assert.equal(schoolName("서울고등학교"), "서울고");
assert.equal(schoolName("해누리중학교"), "해누리중");
assert.equal(schoolName("한양대학교사범대학부속고등학교"), "한양사대부고");
assert.equal(naverMap("헬리오시티"), "https://map.naver.com/p/search/%ED%97%AC%EB%A6%AC%EC%98%A4%EC%8B%9C%ED%8B%B0");
{
  const s = { name: "서울가락초등학교", walk: 300, min: 4, basis: "zone_candidate", crossings: {n: 0} };
  assert.match(schoolFacts(s, {status: "estimated"}, "elem").name, /배정 추정/);
  assert.match(schoolFacts({...s, basis: "nearest"}, {status: "estimated"}, "elem").name, /배정 확인 전/);
  assert.match(schoolFacts(s, {status: "estimated", route_pending: true}, "elem").name, /배정 확인 전/);
  assert.match(schoolFacts(s, {status: "pending", split: true}, "elem").name, /동에 따라 다름/);
  assert.match(schoolFacts(s, {status: "pending", multiple: true}, "elem").name, /확인 전\/복수/);
  assert.match(schoolFacts(s, {status: "estimated"}, "middle").name, /개별 배정 확인 전/);
  assert.match(schoolFacts(s, {status: "pending"}, "high").name, /배정 확인 전/);
  assert.ok(schoolFacts(s, {}, "elem").lines.includes("횡단보도 표시 없음 · 추정"));
  assert.ok(schoolFacts({...s, crossings: null}, {}, "elem").lines.includes("횡단보도 확인 전"));
  assert.ok(schoolFacts({...s, crossings: {n: 0, partial: true}}, {}, "elem").lines.includes("횡단보도 추가 확인 전"));
  assert.ok(schoolFacts({...s, crossings: {n: 2, partial: true}}, {}, "elem").lines.includes("횡단보도 표시 있음 · 일부 추정"));
  // TMAP으로 확인한 경로는 개수를 보여 주고 '추정' 표시를 뗀다
  const tm = schoolFacts({...s, crossings: {n: 2, partial: true, signals: 1}, tmap: {crosswalk: 2, footbridge: 1, underpass: 0, m: 1242, min: 17}}, {}, "elem").lines;
  assert.ok(tm.includes("1,242m · 걸어서 17분"));
  assert.ok(tm.includes("횡단보도 2곳 · 육교 1곳"));
  assert.ok(!tm.some((l) => /추정|추가 확인 전|신호등/.test(l)));
  assert.ok(schoolFacts({...s, tmap: {crosswalk: 0, footbridge: 0, underpass: 1, m: 90, min: 1}}, {}, "elem").lines.includes("횡단보도 0곳 · 육교 0곳 · 지하보도 1곳"));
  // TMAP이 경로를 거절한 학교는 직선거리만 보여 준다.
  const refused = schoolFacts({name: "서울둔촌초등학교", air: 12, tmap_refused: true, basis: "nearest"}, {}, "elem").lines;
  assert.equal(refused[0], "직선 12m");
  assert.ok(!refused.some((line) => line.includes("횡단보도")));
}
{
  const a = {basis: "radius", r500: 74, r1000: 1177, cluster_m: 1316, partial: false};
  assert.deepEqual(JSON.parse(JSON.stringify(academyFacts(a))), {text: "500m 74곳 · 1km 1,177곳 · 학원가 1,316m", note: []});
  assert.deepEqual([...academyFacts({...a, partial: true}).note], ["일부 누락 가능"]);
  const fa = academyFacts({...a, partial: true, famous: {name: "방이", air: 2124, m: 2761, min: 36}}).note;
  assert.deepEqual([...fa], ["가까운 유명 학원가: 방이 2.8km · 도보 36분", "일부 누락 가능"]);
  assert.deepEqual([...academyFacts({...a, famous: {name: "명일", air: 980}}).note], ["가까운 유명 학원가: 명일 직선 980m"]);
  assert.match(academyFacts({...a, cluster_m: null}).text, /학원가 1\.5km 밖$/);
  assert.equal(academyFacts({dong: "가락동", n: 3, prep: 1}), null);
}

{
  // 아들·딸 배정 후보: 같은 학교면 한 줄, 다르면 두 줄. 남·여 학교만 표시를 붙인다
  const co = {id: "a", name: "해누리중학교", gender: "공학", air: 471, basis: "zone_candidate", tmap: {m: 593, min: 8, crosswalk: 0}};
  const same = genderFacts({son: co, daughter: co}, {zones: [{name: "강동송파3학교군"}]}, "middle");
  assert.equal(same.name, "학교군 후보 · 개별 배정 확인 전");
  assert.deepEqual([...same.lines], ["아들·딸 모두 해누리중 593m · 횡단보도 0곳", "강동송파3학교군"]);
  const boy = {id: "b", name: "배재고등학교", gender: "남", air: 900, basis: "nearby"};
  const girl = {id: "c", name: "명일여자고등학교", gender: "여", air: 700, basis: "nearby", tmap: {m: 814, min: 11, crosswalk: 0}};
  const split = genderFacts({son: boy, daughter: girl}, {}, "high");
  assert.equal(split.name, "학군 자료가 없어 가까운 학교예요");
  assert.deepEqual([...split.lines], ["아들이면 배재고(남) 직선 900m", "딸이면 명일여자고(여) 814m · 횡단보도 0곳", "일반고·자공고만 골랐고 배정은 추첨이에요"]);
  const ap = applyFacts({jasa: {son: {...boy, tmap: {m: 1364, min: 19, crosswalk: 3}}, daughter: {id: "d", name: "현대고등학교", gender: "공학", air: 8125}},
                         special: {son: {id: "e", name: "한영외국어고등학교", gender: "공학", air: 1119, tmap: {m: 1986, min: 27}}, daughter: {id: "e", name: "한영외국어고등학교", gender: "공학", air: 1119, tmap: {m: 1986, min: 27}}}});
  assert.equal(ap.name, "지원해서 가는 학교예요");
  assert.deepEqual([...ap.lines], ["자사고 · 아들이면 배재고(남) 1.4km · 도보 19분", "자사고 · 딸이면 현대고 직선 8.1km", "특목고 · 한영외국어고 2.0km · 도보 27분"]);
  assert.equal(applyFacts(undefined), null);
}
