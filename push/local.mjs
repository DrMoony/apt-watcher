// 구독 서버를 이 맥에서 시험한다. node push/local.mjs 키폴더 대시보드출처 [포트]
// D1 대신 메모리 SQLite를 쓰므로 끄면 구독이 사라진다.
import fs from "node:fs";
import http from "node:http";
import path from "node:path";
import { DatabaseSync } from "node:sqlite";
import { handle } from "./worker.js";

export function localDb() {
  const db = new DatabaseSync(":memory:");
  db.exec(fs.readFileSync(new URL("./schema.sql", import.meta.url), "utf8"));
  const prepare = (sql) => {
    const st = db.prepare(sql);
    const bound = (args) => ({
      first: async () => st.get(...args) ?? null,
      all: async () => ({ results: st.all(...args) }),
      run: async () => ({ meta: { changes: Number(st.run(...args).changes) } }),
      bind: (...next) => bound(next),
    });
    return bound([]);
  };
  return { prepare, batch: async (list) => { db.exec("BEGIN"); try { const out = []; for (const s of list) out.push(await s.run()); db.exec("COMMIT"); return out; } catch (e) { db.exec("ROLLBACK"); throw e; } } };
}

if (import.meta.main) {
  const [dir, origin, port = "8788"] = process.argv.slice(2);
  const env = { ...JSON.parse(fs.readFileSync(path.join(dir, "push.json"), "utf8")), DB: localDb(), ORIGIN: origin, REGISTER_CODE: process.env.REGISTER_CODE };
  http.createServer(async (req, res) => {
    const chunks = []; for await (const c of req) chunks.push(c);
    const body = Buffer.concat(chunks);
    const r = await handle(new Request("http://127.0.0.1" + req.url, { method: req.method, headers: req.headers, body: body.length ? body : undefined }), env);
    console.log(req.method, req.url, r.status);
    res.writeHead(r.status, Object.fromEntries(r.headers)); res.end(Buffer.from(await r.arrayBuffer()));
  }).listen(Number(port), "127.0.0.1", () => console.log("구독 서버(시험): http://127.0.0.1:" + port));
}
