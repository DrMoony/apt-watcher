// node tests/extension_parse.test.js
const assert = require("assert");
const AW = require("../extension/parse.js");
const fx = require("./fixtures/naver_articles.json");
assert.strictEqual(AW.parsePrice("24억 5,000"), 245000);
assert.strictEqual(AW.parsePrice("23억"), 230000);
assert.strictEqual(AW.parsePrice("9,500"), 9500);
assert.strictEqual(AW.parsePrice(2450000000), 245000);
const arts = AW.extractArticles(fx);
assert.strictEqual(arts.length, 4, "전세는 빠진다");
assert.deepStrictEqual(arts.map((a) => a.price), [245000, 245000, 230000, 198000]);
assert.strictEqual(arts[0].floor, "12"); assert.strictEqual(arts[0].floors, 25); assert.strictEqual(arts[0].area, 84);
assert.strictEqual(AW.dedupe(arts).length, 3, "같은 집 두 중개사는 하나로");
const red = JSON.stringify(AW.redact(fx));
assert.ok(!red.includes("공인중개사") && !red.includes("cpPc"), "중개사 정보 삭제");
assert.deepStrictEqual(AW.extractComplex({ complexDetail: { complexNo: 123, complexName: "고덕그라시움" } }), { no: "123", name: "고덕그라시움" });
// fin.land 단지 매물 목록 (12-24 진단에서 확인한 필드 이름, 값은 지어낸 것)
const fin = (id, o = {}) => ({ articleNumber: id, complexNumber: 111, complexName: "가", dongName: "125", tradeType: "A1", priceInfo: { dealPrice: 2450000000, warrantyPrice: 0 }, spaceInfo: { exclusiveSpace: 84.97 },
  articleDetail: { articleFeatureDescription: "세안고", direction: "SS", floorInfo: "중/29", floorDetailInfo: { targetFloor: "", totalFloor: "29" } }, verificationInfo: { articleConfirmDate: "2026-12-23" }, ...o });
const path = "/front-api/v1/complex/article/list";
const pageOf = (list) => AW.extractListPage(path, { result: { list, hasNextPage: false, totalCount: list.length } });
let lp = pageOf([
  { representativeArticleInfo: fin("1"), duplicatedArticleInfo: { realtorCount: 2, articleInfoList: [fin("1"), fin("2", { articleDetail: { floorDetailInfo: { targetFloor: "12", totalFloor: "29" } } })] } },
  { representativeArticleInfo: fin("3") },
  { representativeArticleInfo: fin("4", { tradeType: "B1", priceInfo: { dealPrice: 0, warrantyPrice: 900000000 } }) },
]);
assert.deepStrictEqual(lp.groups.map((g) => g.articles.map((a) => a.id)), [["1", "2"], ["3"], []], "대표와 묶음의 같은 번호는 한 번, 단독 매물도 들어간다");
assert.deepStrictEqual(lp.groups.map((g) => g.unparsed), [0, 0, 0]);
const { desc, ...one } = lp.groups[0].articles[0];
assert.strictEqual(desc, "세안고");
assert.deepStrictEqual(one, { tags: null, dir: "남향", id: "1", price: 245000, area: 84, floor: "중", floors: 29, dong: "125동", confirmed: "20261223", same: 2, complexNo: "111", sale: true });
assert.deepStrictEqual([lp.groups[0].articles[1].floor, lp.groups[0].articles[1].floors, lp.groups[1].articles[0].same], ["12", 29, 1]);
lp = pageOf([{ representativeArticleInfo: fin("5", { priceInfo: null }) }, { representativeArticleInfo: fin("6", { tradeType: null }) }, { other: 1 }]);
assert.deepStrictEqual(lp.groups.map((g) => g.unparsed), [1, 1, 1], "읽지 못한 매물은 세어 둔다");
assert.strictEqual(AW.extractListPage("/front-api/v1/complex/asking-price", { result: { list: [] } }), null);
const look = (o) => { const a = pageOf([{ representativeArticleInfo: fin("7", o) }]).groups[0].articles[0]; return [a.dong, a.dir]; };
const facing = (direction) => ({ articleDetail: { direction, floorInfo: "3/9" } });
assert.deepStrictEqual(["ES", "WS", "EE", "WW", "NN", "EN", "WN", "XX", "남향"].map((d) => look(facing(d))[1]), ["남동향", "남서향", "동향", "서향", "북향", "북동향", "북서향", "XX", "남향"], "확인 안 된 코드는 그대로 둔다");
assert.deepStrictEqual(["101", "101동", "가동", null].map((dongName) => look({ dongName })[0]), ["101동", "101동", "가동", null]);
assert.deepStrictEqual(AW.oddValues([{ dir: "남향", dong: "1동" }, { dir: "EN", dong: "가동" }, { dir: "EN", dong: null }]), { dir: { EN: 2 }, dong: { "가동": 1, null: 1 } });
console.log("parse tests ok");
