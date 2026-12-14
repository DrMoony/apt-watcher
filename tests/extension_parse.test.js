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
console.log("parse tests ok");
