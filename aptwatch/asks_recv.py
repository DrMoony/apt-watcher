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
from urllib.parse import urlsplit

from . import asks, report

MAX_BODY = 6_000_000
HEADER = "X-AW-Ext"  # 이 헤더가 있어야 쓴다. 일반 웹 페이지는 이 헤더를 붙인 요청을 보낼 수 없다 (CORS 사전 확인에서 막힘)
MIN_VOLUME_RATIO = 0.3
COMPLEX_HOSTS = {"new.land.naver.com", "fin.land.naver.com", "m.land.naver.com"}


def bounded(fn, default, seconds: float = 2.0):
    """파일 읽기가 멈춰도(외장·드라이브 폴더가 잠시 응답하지 않을 때) seconds 안에 답한다. (값, 제때 읽었는지)"""
    box: Dict = {}
    t = threading.Thread(target=lambda: box.setdefault("v", fn()), daemon=True)
    t.start()
    t.join(seconds)
    return (box["v"], True) if "v" in box else (default, False)


def _count(path: Path) -> Tuple[int, bool]:
    try:
        d = json.loads(path.read_text(encoding="utf-8"))
        return len(d.get("articles") or []), d.get("complete") is not False
    except (OSError, ValueError):
        return 0, False


def done_today(root: Path) -> set:
    """오늘 이미 제대로 저장한 단지번호 (다시 돌릴 때 같은 단지를 또 읽지 않으려고).

    끝까지 못 읽었다고 표시됐거나, 바로 앞 기록의 30%에도 못 미치는 기록은 덜 읽힌 것으로 보고 다시 읽게 둔다.
    """
    today = dt.date.today().isoformat()
    d = root / today
    if not d.is_dir():
        return set()
    prev: Dict[str, int] = {}
    for day in sorted(p for p in root.iterdir() if p.is_dir() and p.name < today and p.name[:2] == "20")[-3:]:
        for p in day.glob("*.json"):
            prev[p.name.split("-")[0]] = max(_count(p)[0], 0)
    best: Dict[str, int] = {}
    for p in d.glob("*.json"):
        no = p.name.split("-")[0]
        n, complete = _count(p)
        if complete:
            best[no] = max(best.get(no, 0), n)
    return {no for no, n in best.items() if n >= MIN_VOLUME_RATIO * prev.get(no, 0)}


def page_number(url: str) -> Optional[str]:
    try:
        page = urlsplit(url or "")
        if page.scheme != "https" or page.hostname not in COMPLEX_HOSTS:
            return None
    except ValueError:
        return None
    match = re.fullmatch(r"/complexes/([0-9]+)/?", page.path)
    return match[1] if match else None


def previous_day_count(root: Path, day: dt.date, no: str) -> Optional[int]:
    yesterday = root / (day - dt.timedelta(days=1)).isoformat()
    counts = (_count(path) for path in yesterday.glob(f"{no}-*.json"))
    return max((n for n, complete in counts if complete and n > 0), default=None)


def watch_list(cfg: Dict, ids: Dict, done: Optional[set] = None) -> List[Dict]:
    """기록할 단지. 단지번호를 아직 모르면 no 없이 검색어(query)만 준다. done에 든 번호는 뺀다."""
    out = []
    known = lambda c: [str(x) for x in c.get("naver_ids", [])] or ([ids[c["id"]]["no"]] if c["id"] in ids else [])  # noqa: E731
    for c in cfg.get("complexes", []):
        nos = known(c)
        query = c.get("naver_query") or re.sub(r"\(.*?\)", "", c.get("label", "")).strip()
        for no in nos or [None]:
            if no and done and no in done:
                continue
            row = {"id": c["id"], "name": c.get("label", ""), "no": no, "query": query}
            if not no:  # 검색이 안 될 때 지도에서 찾아볼 수 있게, 같은 지역에서 번호를 아는 단지를 모두 알려 준다
                near = [known(o)[0] for o in cfg.get("complexes", []) if o is not c and o.get("region") == c.get("region") and known(o)]
                if near:
                    row["near"] = near
            out.append(row)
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
        self.last_ids: Dict = {}

    def save(self, payload: Dict) -> Dict:
        arts = payload.get("articles")
        no = str(payload.get("complexNo") or "")
        if not isinstance(arts, list) or not arts or not no.isdigit():
            raise ValueError("매물 목록이나 단지번호가 없습니다")
        now = dt.datetime.now()
        day = now.date().isoformat()
        payload["localDate"] = day
        nearby = payload.pop("nearby", None) or {}
        raw_name = payload.get("complexName")
        missing_name = raw_name is None or (isinstance(raw_name, str) and not raw_name.strip())
        with self.lock:
            ids = asks.load_ids(self.root)
            before = json.dumps(ids, sort_keys=True)
            c = next((c for c in self.cfg.get("complexes", []) if c["id"] == payload.get("watchId")), None)
            cached_no = str(ids.get(c["id"], {}).get("no", "")) if c else ""
            configured = {str(number) for number in c.get("naver_ids", [])} if c else set()
            if missing_name:
                # Use the lookup from before this submission. Nearby markers in
                # this response must not establish the identity of these listings.
                if cached_no != no or page_number(payload.get("url")) != no or (configured and no not in configured):
                    raise ValueError("단지 이름이 없고 기존 단지번호와 페이지를 확인하지 못했습니다")
                payload["complexNameMissing"] = True

            # 지도에 같이 뜬 주변 단지 가운데 이름이 똑같은 관심 단지가 있으면 그 번호도 기억한다
            for o in self.cfg.get("complexes", []):
                if o.get("naver_ids") or o["id"] in ids:
                    continue
                want = {report.norm_name(x) for x in [o.get("label", ""), o.get("naver_query", "")] + list(o.get("apt_names", []))} - {""}
                hit = next((n for n in nearby if report.norm_name(n) in want), None)
                if hit and str(nearby[hit]).isdigit():
                    ids[o["id"]] = {"no": str(nearby[hit]), "name": hit}
            name_matches = not missing_name and (c is None or name_ok(c, raw_name))
            good = missing_name or name_matches
            remembered = False
            if c and not configured and not missing_name:
                if name_matches:
                    ids[c["id"]] = {"no": no, "name": raw_name}
                    remembered = True
                elif ids.get(c["id"], {}).get("no") == no:
                    del ids[c["id"]]  # 기억해 둔 번호가 다른 단지였다
            if json.dumps(ids, sort_keys=True) != before:
                self.root.mkdir(parents=True, exist_ok=True)
                (self.root / asks.IDS_FILE).write_text(json.dumps(ids, ensure_ascii=False, indent=1), encoding="utf-8")
            if not good:
                raise ValueError(f"단지 이름이 다릅니다: {raw_name}")
            prior, _ = bounded(lambda: previous_day_count(self.root, now.date(), no), None)
            volume = {"previousDayCount": prior,
                      "largeDrop": len(arts) < MIN_VOLUME_RATIO * prior if prior else None}
            payload["volumeCheck"] = volume
            d = self.root / day
            d.mkdir(parents=True, exist_ok=True)
            (d / f"{no}-{now:%H%M%S}.json").write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")
        if missing_name or volume["largeDrop"]:
            print(f"{now:%m-%d %H:%M:%S} 호가 점검 {no} name_missing={missing_name} "
                  f"count={len(arts)} previous_day_count={prior} large_drop={volume['largeDrop']}", flush=True)
        return {"ok": True, "n": len(arts), "remembered": remembered, "nameOk": name_matches,
                "complexNameMissing": missing_name, "volumeCheck": volume}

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
                # 12-19 아침에 단지번호 파일 읽기가 1시간 넘게 멈춰 익스텐션(제한 시간 있음)이 그날 기록을 포기했다.
                # 늦으면 마지막으로 읽은 번호와 "오늘 한 것 없음"으로 바로 답하고, 남는 차이는 다음 실행이 메운다.
                ids, fresh = bounded(lambda: asks.load_ids(rc.root), getattr(rc, "last_ids", {}))
                if fresh:
                    rc.last_ids = ids
                done, fresh_done = bounded(lambda: done_today(rc.root), set())
                if not (fresh and fresh_done):
                    print("목록 파일 읽기가 늦어 기억해 둔 값으로 답함", flush=True)
                return self._send(200, {"watch": watch_list(rc.cfg, ids, done)})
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
