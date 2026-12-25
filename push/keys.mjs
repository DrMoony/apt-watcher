// node push/keys.mjs 저장할폴더 : 알림 서명 키와 발송 키를 만들어 파일로만 남긴다. 화면에는 공개키만 보인다.
import fs from "node:fs";
import path from "node:path";
const dir = process.argv[2];
if (!dir) { console.error("키를 둘 폴더를 적어 주세요 (저장소 밖)"); process.exit(1); }
const file = path.join(dir, "push.json");
if (fs.existsSync(file)) { console.error("이미 있습니다: " + file + " (키를 바꾸면 모든 기기가 알림을 다시 켜야 합니다)"); process.exit(1); }
const pair = await crypto.subtle.generateKey({ name: "ECDSA", namedCurve: "P-256" }, true, ["sign", "verify"]);
const { kty, crv, x, y, d } = await crypto.subtle.exportKey("jwk", pair.privateKey);
const publicKey = Buffer.concat([Buffer.from([4]), Buffer.from(x, "base64url"), Buffer.from(y, "base64url")]).toString("base64url");
fs.mkdirSync(dir, { recursive: true, mode: 0o700 });
fs.writeFileSync(file, JSON.stringify({ publicKey, VAPID_JWK: JSON.stringify({ kty, crv, x, y, d }), SEND_KEY: Buffer.from(crypto.getRandomValues(new Uint8Array(32))).toString("base64url") }, null, 1), { mode: 0o600 });
console.log("키 파일: " + file + "\n공개키(config push.key): " + publicKey);
