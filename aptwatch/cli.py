"""명령줄 진입점: python -m aptwatch <command>"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import subprocess
import sys
import time
from pathlib import Path
from typing import Dict, List

from . import db, molit, push, reb, report, web

ROOT = Path(__file__).resolve().parent.parent


def load_env(path: Path) -> None:
    """.env 파일의 KEY=VALUE를 환경변수로 (이미 있으면 덮어쓰지 않음)."""
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


def load_config(path: Path) -> Dict:
    if not path.exists():
        sys.exit(f"설정 파일이 없습니다: {path}\n config.example.json을 config.json으로 복사해 수정하세요.")
    return json.loads(path.read_text(encoding="utf-8"))


def service_key() -> str:
    key = os.environ.get("MOLIT_SERVICE_KEY", "").strip()
    if not key:
        sys.exit("MOLIT_SERVICE_KEY가 없습니다. .env 파일에 MOLIT_SERVICE_KEY=발급받은키 를 넣으세요.")
    return key


def db_path(cfg: Dict) -> str:
    p = Path(cfg.get("db_path", "data/aptwatch.db"))
    if not p.is_absolute():
        p = ROOT / p
    p.parent.mkdir(parents=True, exist_ok=True)
    return str(p)


def month_range(start: str, end: str) -> List[str]:
    """YYYYMM부터 YYYYMM까지 (양 끝 포함)."""
    y, m = int(start[:4]), int(start[4:])
    out = []
    while f"{y:04d}{m:02d}" <= end:
        out.append(f"{y:04d}{m:02d}")
        m += 1
        if m == 13:
            y, m = y + 1, 1
    return out


NEW_DISTRICT_MONTHS = 24


def cmd_collect(args, cfg) -> int:
    conn = db.connect(db_path(cfg))
    today = dt.date.today()
    if not os.environ.get("MOLIT_SERVICE_KEY", "").strip():
        # 대시보드 상태줄에 실패가 보이도록 기록을 남긴다
        db.log_failure(conn, "-", "-", today.isoformat(), "인증키(MOLIT_SERVICE_KEY)가 설정되지 않았습니다")
    key = service_key()
    if getattr(args, "from_ym", None):
        months = month_range(args.from_ym, args.to_ym or today.strftime("%Y%m"))
    else:
        months = args.ym or report.recent_months(today, args.months or cfg.get("refresh_months", 3))
    explicit = bool(getattr(args, "from_ym", None) or args.ym)
    lean = bool(getattr(args, "lean", False))
    failures = 0
    down = 0  # 연속 연결 실패 수. data.go.kr이 멈춘 날 재시도로 수십 분을 쓰지 않도록 끊는다.
    for d in cfg["districts"]:
        lawd = str(d["lawd_cd"])
        todo = months
        if not explicit and not conn.execute("SELECT 1 FROM trade WHERE lawd_cd=? LIMIT 1", (lawd,)).fetchone():
            todo = report.recent_months(today, max(NEW_DISTRICT_MONTHS, len(months)))  # 새로 넣은 구는 지난 기록부터 채운다
        for ym in todo:
            if down >= 2:
                db.log_failure(conn, lawd, ym, today.isoformat(), "data.go.kr 응답 없음: 연속 실패로 건너뜀")
                failures += 1
                continue
            try:
                res = molit.fetch_month(key, lawd, ym)
            except (molit.ApiError, ConnectionError) as exc:
                db.log_failure(conn, lawd, ym, today.isoformat(), str(exc))
                print(f"[실패] {d.get('name', lawd)} {ym}: {exc}", file=sys.stderr)
                failures += 1
                if isinstance(exc, molit.ApiError):
                    return 2  # 인증키 문제면 나머지도 같은 결과
                down += 1
                continue
            down = 0
            if lean:
                time.sleep(0.2)  # 과거 일괄 수집은 요청이 수백 번이라 천천히
            st = db.sync_month(conn, lawd, ym, res.items, res.total_count, today.isoformat(),
                               raw_pages=None if lean else res.raw_pages, lean=lean)
            flag = "" if st["complete"] else f"  ⚠ 불완전 ({st['received']}/{res.total_count})"
            print(f"{d.get('name', lawd)} {ym}: {st['received']}건, 신규 {st['new']},"
                  f" 해제 {st['cancelled']}, 사라짐 {st['removed']}{flag}")
    if getattr(args, "raw_keep_days", None):
        n = db.prune_raw(conn, args.raw_keep_days, today.isoformat())
        if n:
            print(f"오래된 원본 응답 {n}개 정리")
    return 1 if failures else 0


def cmd_collect_reb(args, cfg) -> int:
    """부동산원 주간 매매수급지수. 매주 목요일 발표라 6일 안에 받은 적이 있으면 건너뛴다."""
    conn = db.connect(db_path(cfg))
    today = dt.date.today()
    last = conn.execute("SELECT MAX(fetched_at) FROM fetch_log WHERE lawd_cd='reb'").fetchone()[0]
    if last and not args.force and (today - dt.date.fromisoformat(last)).days < 6:
        print(f"수급지수: {last}에 받았으므로 건너뜀 (--force로 강제)")
        return 0
    try:
        rows = reb.fetch_all(service_key())
    except (molit.ApiError, ConnectionError, OSError) as exc:
        db.log_failure(conn, "reb", "-", today.isoformat(), "수급지수: " + str(exc))
        print(f"[실패] 수급지수: {exc}", file=sys.stderr)
        return 1
    new = db.save_reb_rows(conn, "supply", rows, today.isoformat())
    with conn:
        conn.execute("INSERT INTO fetch_log (lawd_cd, deal_ym, fetched_at, status, total_count, received, new_rows)"
                     " VALUES ('reb','-',?,?,?,?,?)", (today.isoformat(), "ok", len(rows), len(rows), new))
    _, info = reb.series(rows, cfg.get("supply_regions", []), "2000-01-01")
    print(f"수급지수: {len(rows)}행, 신규 {new}. 열: {info['columns']} → 인식: {info['detected']}")
    return 0


def build_report(cfg, conn, today: dt.date):
    watches = report.load_watches(cfg)
    min_trades = cfg.get("min_trades", 3)
    summaries = [report.summarize(conn, w, today, min_trades) for w in watches]
    favs = set(db.favorites(conn))
    alerts: List[str] = []
    fav_alerts: List[str] = []
    for w in watches:
        fired = report.check_lines(conn, w, today)
        alerts += fired
        if w.complex_id in favs:
            fav_alerts += fired
    months = report.recent_months(today, 6)
    volumes = {str(d["lawd_cd"]): report.district_volume(conn, str(d["lawd_cd"]), months)
               for d in cfg["districts"]}
    names = {str(d["lawd_cd"]): d.get("name", str(d["lawd_cd"])) for d in cfg["districts"]}
    return report.render(summaries, alerts, volumes, names, today), fav_alerts


def notify_mac(title: str, text: str) -> None:
    script = f'display notification {json.dumps(text)} with title {json.dumps(title)}'
    try:
        subprocess.run(["osascript", "-e", script], check=False, timeout=10)
    except (FileNotFoundError, subprocess.TimeoutExpired):
        pass


def cmd_report(args, cfg) -> int:
    conn = db.connect(db_path(cfg))
    today = dt.date.today()
    text, alerts = build_report(cfg, conn, today)  # 알림 표시는 즐겨찾기 단지만
    out_dir = Path(db_path(cfg)).parent / "reports"
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / f"{today.isoformat()}.md").write_text(text, encoding="utf-8")
    print(text)
    if args.notify and alerts:
        notify_mac("실거래 알림", alerts[0] + (f" 외 {len(alerts) - 1}건" if len(alerts) > 1 else ""))
    return 0


def cmd_daily(args, cfg) -> int:
    rc = cmd_collect(argparse.Namespace(ym=None, months=None), cfg)
    cmd_report(args, cfg)
    cmd_export(argparse.Namespace(out=None), cfg)
    return rc


def cmd_serve(args, cfg) -> int:
    path = db_path(cfg)
    web.serve(lambda: db.connect(path), cfg, args.host, args.port)
    return 0


def cmd_export(args, cfg) -> int:
    conn = db.connect(db_path(cfg))
    today = dt.date.today()
    out = Path(args.out) if args.out else Path(db_path(cfg)).parent / "dashboard.html"
    data = web.build_dashboard(conn, cfg, today)
    out.write_text(web.render_html(data), encoding="utf-8")
    if getattr(args, "app", False):
        web.write_app_files(out.parent, data)
    if getattr(args, "events", None):
        events = push.build_events(conn, data, today)
        Path(args.events).write_text(json.dumps({"day": today.isoformat(), "events": events}, ensure_ascii=False), encoding="utf-8")
    print(f"대시보드 파일: {out}")
    return 0


def cmd_push(args, cfg) -> int:
    """export --events가 만든 목록을 구독 서버로 넘긴다. 구독 정보는 받지도 적지도 않는다."""
    api, key = (cfg.get("push") or {}).get("api"), os.environ.get("PUSH_SEND_KEY", "").strip()
    if not api or not key:
        print("알림 서버 설정이 없어 보내지 않습니다 (config push.api, PUSH_SEND_KEY)")
        return 0
    payload = json.loads(Path(args.events).read_text(encoding="utf-8"))
    if not payload["events"]:
        print("바뀐 일이 없어 보내지 않습니다")
        return 0
    r = push.send(api, key, payload)
    print(f"알림 보냄 {r['sent']}, 해당 없음 {r['skipped']}, 만료되어 지움 {r['removed']}, 실패 {r['failed']}")
    return 1 if r["failed"] and not r["sent"] else 0  # 몇 대만 실패하면 다음 날 이어서 보낸다


def cmd_names(args, cfg) -> int:
    conn = db.connect(db_path(cfg))
    sql = ("SELECT apt_nm, apt_seq, umd_nm, jibun, COUNT(*) n, MIN(excl_area) amin, MAX(excl_area) amax"
           " FROM trade WHERE lawd_cd=?")
    params = [args.lawd]
    if args.like:
        sql += " AND apt_nm LIKE ?"
        params.append(f"%{args.like}%")
    sql += " GROUP BY apt_nm, apt_seq ORDER BY n DESC LIMIT ?"
    params.append(args.limit)
    rows = conn.execute(sql, params).fetchall()
    if not rows:
        print("결과 없음. 먼저 collect를 실행했는지 확인하세요.")
    for r in rows:
        print(f"{r['apt_nm']}\tseq={r['apt_seq']}\t{r['umd_nm']} {r['jibun']}\t{r['n']}건"
              f"\t{r['amin']}–{r['amax']}㎡")
    return 0


def cmd_probe(args, cfg) -> int:
    """API 한 페이지를 받아 첫 거래의 필드를 그대로 보여준다. 명세 확인용."""
    page = molit.fetch_page(service_key(), args.lawd, args.ym, 1)
    print(f"totalCount={page.total_count}, 이번 페이지 {len(page.items)}건")
    if page.items:
        for k, v in page.items[0].items():
            print(f"  {k} = {v!r}")
    return 0


def cmd_asks_serve(args, cfg) -> int:
    from . import asks_recv
    asks_recv.serve(cfg, Path(args.repo).expanduser(), args.dash, args.port, push=not args.no_push)
    return 0


def main(argv=None) -> int:
    load_env(ROOT / ".env")
    p = argparse.ArgumentParser(prog="aptwatch", description="아파트 실거래가 수집기")
    p.add_argument("--config", default=str(ROOT / "config.json"))
    sub = p.add_subparsers(dest="cmd", required=True)

    c = sub.add_parser("collect", help="실거래가 수집 (기본: 최근 N개월 재수집)")
    c.add_argument("--months", type=int, help="최근 몇 개월을 받을지 (기본 refresh_months)")
    c.add_argument("--ym", nargs="*", help="특정 연월 지정, 예: 202501 202502")
    c.add_argument("--raw-keep-days", type=int, help="이 일수보다 오래된 원본 응답 삭제 (최신본은 유지)")
    c.add_argument("--from", dest="from_ym", help="이 연월부터 받기, 예: 201801 (과거 일괄 수집)")
    c.add_argument("--to", dest="to_ym", help="이 연월까지 (기본: 이번 달)")
    c.add_argument("--lean", action="store_true", help="원본 응답·거래별 원문을 저장하지 않음 (과거 일괄 수집용)")
    c.set_defaults(func=cmd_collect)

    r = sub.add_parser("report", help="관심 평형 요약과 알림")
    r.add_argument("--notify", action="store_true", help="알림이 있으면 macOS 알림 표시")
    r.set_defaults(func=cmd_report)

    d = sub.add_parser("daily", help="collect + report (launchd용)")
    d.add_argument("--notify", action="store_true")
    d.set_defaults(func=cmd_daily)

    sv = sub.add_parser("serve", help="대시보드 웹 서버")
    sv.add_argument("--host", default="127.0.0.1", help="같은 네트워크의 다른 기기에서 보려면 0.0.0.0")
    sv.add_argument("--port", type=int, default=8765)
    sv.set_defaults(func=cmd_serve)

    ex = sub.add_parser("export", help="데이터를 담은 대시보드 HTML 한 파일 만들기")
    ex.add_argument("--out", help="기본: data/dashboard.html")
    ex.add_argument("--app", action="store_true", help="설치용 파일(manifest·아이콘·서비스워커)도 같은 폴더에 쓰기")
    ex.add_argument("--events", help="아침 알림에 실을 바뀐 일 목록을 이 파일에 쓰기")
    ex.set_defaults(func=cmd_export)

    pu = sub.add_parser("push", help="바뀐 일 목록을 알림 서버로 넘기기 (환경 변수 PUSH_SEND_KEY)")
    pu.add_argument("--events", required=True)
    pu.set_defaults(func=cmd_push)

    ar = sub.add_parser("asks-serve", help="익스텐션의 호가 기록을 받는 로컬 서버 (맥미니용)")
    ar.add_argument("--repo", required=True, help="호가 저장소(apt-watcher-asks)를 받아 둔 폴더")
    ar.add_argument("--dash", default="DrMoony/apt-watcher", help="대시보드 저장소")
    ar.add_argument("--port", type=int, default=8766)
    ar.add_argument("--no-push", action="store_true", help="파일만 쓰고 GitHub에 올리지 않음")
    ar.set_defaults(func=cmd_asks_serve)

    rb = sub.add_parser("collect-reb", help="부동산원 주간 매매수급지수 수집")
    rb.add_argument("--force", action="store_true")
    rb.set_defaults(func=cmd_collect_reb)

    n = sub.add_parser("names", help="DB에 있는 단지명 찾기")
    n.add_argument("--lawd", required=True)
    n.add_argument("--like")
    n.add_argument("--limit", type=int, default=30)
    n.set_defaults(func=cmd_names)

    pr = sub.add_parser("probe", help="API 응답 필드 확인")
    pr.add_argument("--lawd", required=True)
    pr.add_argument("--ym", required=True)
    pr.set_defaults(func=cmd_probe)

    args = p.parse_args(argv)
    cfg = load_config(Path(args.config)) if args.cmd != "probe" else {}
    return args.func(args, cfg)


if __name__ == "__main__":
    sys.exit(main())
