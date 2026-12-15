"""맥미니에서 크롬 익스텐션의 호가 기록을 받아 주는 로컬 서버 (127.0.0.1 전용).

익스텐션에 GitHub 토큰을 넣지 않아도 되게 하려고 둔다. 익스텐션은 여기서 기록할 단지 목록을 받아 가고,
읽은 매물을 여기로 보낸다. 서버는 호가 저장소(비공개) 폴더에 파일로 쓰고, 한 바퀴가 끝나면 이 맥의
git·gh 로그인으로 올린 뒤 대시보드 다시 만들기를 요청한다.
"""
from __future__ import annotations

import datetime as dt
import json
import os
import re
import subprocess
import urllib.request
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Dict, List, Optional

from . import asks, report

MAX_BODY = 6_000_000
HEADER = "X-AW-Ext"  # 이 헤더가 있어야 쓴다. 일반 웹 페이지는 이 헤더를 붙인 요청을 보낼 수 없다 (CORS 사전 확인에서 막힘)


def watch_list(cfg: Dict, ids: Dict) -> List[Dict]:
    """기록할 단지. 단지번호를 아직 모르면 no 없이 검색어(query)만 준다."""
    out = []
    for c in cfg.get("complexes", []):
        nos = [str(x) for x in c.get("naver_ids", [])] or ([ids[c["id"]]["no"]] if c["id"] in ids else [])
        query = c.get("naver_query") or re.sub(r"\(.*?\)", "", c.get("label", "")).strip()
        for no in nos or [None]:
            out.append({"id": c["id"], "name": c.get("label", ""), "no": no, "query": query})
    return out


def name_ok(c: Dict, naver_name: Optional[str]) -> bool:
    """네이버 단지명이 관심 단지와 같은 곳으로 볼 만한지 (검색으로 찾은 번호를 기억해도 되는지)."""
    n = report.norm_name(naver_name or "")
    cands = {report.norm_name(x) for x in [c.get("label", ""), c.get("naver_query", "")] + list(c.get("apt_names", []))}
    cands.discard("")
    return bool(n) and any(n == x or n in x or x in n for x in cands)


class Receiver:
    def __init__(self, cfg: Dict, repo: Path, dash_repo: str, push: bool = True):
        self.cfg, self.repo, self.dash_repo, self.push = cfg, repo, dash_repo, push
        self.root = repo / "asks"
        self.lock = threading.Lock()

    def save(self, payload: Dict) -> Dict:
        arts = payload.get("articles")
        no = str(payload.get("complexNo") or "")
        if not isinstance(arts, list) or not arts or not no.isdigit():
            raise ValueError("매물 목록이나 단지번호가 없습니다")
        now = dt.datetime.now()
        day = now.date().isoformat()
        payload["localDate"] = day
        with self.lock:
            d = self.root / day
            d.mkdir(parents=True, exist_ok=True)
            (d / f"{no}-{now:%H%M%S}.json").write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")
            remembered = False
            c = next((c for c in self.cfg.get("complexes", []) if c["id"] == payload.get("watchId")), None)
            if c and not c.get("naver_ids") and name_ok(c, payload.get("complexName")):
                ids = asks.load_ids(self.root)
                ids[c["id"]] = {"no": no, "name": payload.get("complexName")}
                (self.root / asks.IDS_FILE).write_text(json.dumps(ids, ensure_ascii=False, indent=1), encoding="utf-8")
                remembered = True
        return {"ok": True, "n": len(arts), "remembered": remembered, "nameOk": bool(c is None or name_ok(c, payload.get("complexName")))}

    def done(self, summary: Dict) -> None:
        with self.lock:
            self.root.mkdir(parents=True, exist_ok=True)
            (self.root / "_last_run.json").write_text(json.dumps(summary, ensure_ascii=False, indent=1), encoding="utf-8")
        if self.push:
            threading.Thread(target=self._publish, daemon=True).start()

    def _publish(self) -> None:
        env = {k: v for k, v in os.environ.items() if k not in ("GITHUB_TOKEN", "GH_TOKEN")}  # 이 맥의 로그인(키체인)을 쓴다
        def run(*cmd):
            return subprocess.run(cmd, cwd=self.repo, env=env, capture_output=True, text=True, timeout=120)
        with self.lock:
            run("git", "add", "-A", "asks")
            if run("git", "diff", "--cached", "--quiet").returncode == 0:
                return
            run("git", "commit", "-q", "-m", f"호가 자동 기록 {dt.date.today().isoformat()}")
            r = run("git", "push", "-q")
            if r.returncode != 0:
                print("push 실패:", r.stderr.strip()[:300], flush=True)
                return
        # gh는 launchd 아래에서 키체인을 기다리다 멈출 수 있어서, push에 쓴 git 로그인으로 직접 요청한다.
        # 실패해도 매일 07:40 정기 실행이 호가를 반영하므로 기록만 남긴다.
        try:
            cred = subprocess.run(["git", "credential", "fill"], input="protocol=https\nhost=github.com\n\n", cwd=self.repo,
                                  env=dict(env, GIT_TERMINAL_PROMPT="0"), capture_output=True, text=True, timeout=30).stdout
            token = next((ln[9:] for ln in cred.splitlines() if ln.startswith("password=")), "")
            req = urllib.request.Request(
                f"https://api.github.com/repos/{self.dash_repo}/actions/workflows/pages.yml/dispatches",
                data=json.dumps({"ref": "main", "inputs": {"asks_only": "true"}}).encode(), method="POST",
                headers={"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json", "User-Agent": "aptwatch"})
            with urllib.request.urlopen(req, timeout=30) as res:
                print("대시보드 갱신 요청:", "됨" if res.status == 204 else res.status, flush=True)
        except Exception as e:  # noqa: BLE001
            print("대시보드 갱신 요청 실패(정기 실행이 반영함):", str(e)[:200], flush=True)


def make_handler(rc: Receiver):
    class H(BaseHTTPRequestHandler):
        def _send(self, code: int, obj) -> None:
            body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            if self.path == "/watch":
                return self._send(200, {"watch": watch_list(rc.cfg, asks.load_ids(rc.root))})
            self._send(404, {"error": "없는 주소"})

        def do_POST(self):
            if self.headers.get(HEADER) != "1":
                return self._send(403, {"error": "익스텐션 요청이 아닙니다"})
            n = int(self.headers.get("Content-Length") or 0)
            if n <= 0 or n > MAX_BODY:
                return self._send(413, {"error": "본문 크기"})
            try:
                data = json.loads(self.rfile.read(n).decode("utf-8"))
                if self.path == "/snapshot":
                    return self._send(200, rc.save(data))
                if self.path == "/done":
                    rc.done(data)
                    return self._send(200, {"ok": True})
            except (ValueError, KeyError) as e:
                return self._send(400, {"error": str(e)})
            self._send(404, {"error": "없는 주소"})

        def log_message(self, fmt, *args):
            print(f"{dt.datetime.now():%m-%d %H:%M:%S} {fmt % args}", flush=True)
    return H


def serve(cfg: Dict, repo: Path, dash_repo: str, port: int = 8766, push: bool = True) -> None:
    rc = Receiver(cfg, repo, dash_repo, push)
    httpd = ThreadingHTTPServer(("127.0.0.1", port), make_handler(rc))
    print(f"호가 기록 받는 중: http://127.0.0.1:{port} → {repo}", flush=True)
    httpd.serve_forever()
