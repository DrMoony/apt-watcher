// node tests/dashboard.test.js
// HTML에 들어 있는 계산 함수를 브라우저와 네트워크 없이 검증한다.
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const html = fs.readFileSync(path.join(__dirname, "../web/index.html"), "utf8");
const script = html.split("<script>")[1].split("</script>")[0];
const context = vm.createContext({ document: { getElementById: () => null } });
const { state, askStats, tradeMedian, askBase, money, gapChange, kbCheck } = vm.runInContext(
  script.slice(0, script.indexOf("(function theme()")) +
  "\n({ state, askStats, tradeMedian, askBase, money, gapChange, kbCheck })", context);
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
console.log("dashboard tests ok");
