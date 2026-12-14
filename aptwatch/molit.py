"""국토교통부 아파트 매매 실거래가 상세 자료 API 클라이언트.

엔드포인트와 필드 이름은 data.go.kr 서비스 15126468 기준이다.
네트워크 호출(transport)은 주입할 수 있어서 테스트에서 가짜 응답을 쓸 수 있다.
"""
from __future__ import annotations

import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from typing import Callable, Dict, List, Optional

ENDPOINT = (
    "https://apis.data.go.kr/1613000/RTMSDataSvcAptTradeDev/getRTMSDataSvcAptTradeDev"
)
SUCCESS_CODES = {"000", "00"}
PAGE_SIZE = 1000

Transport = Callable[[str, float], bytes]


class ApiError(Exception):
    """API가 오류 응답을 돌려줬을 때 (인증키 오류, 트래픽 초과 등)."""


@dataclass
class Page:
    items: List[Dict[str, str]]
    total_count: int
    page_no: int
    raw: bytes


@dataclass
class MonthResult:
    lawd_cd: str
    deal_ym: str
    items: List[Dict[str, str]] = field(default_factory=list)
    total_count: int = 0
    raw_pages: List[bytes] = field(default_factory=list)

    @property
    def complete(self) -> bool:
        return len(self.items) == self.total_count


def default_transport(url: str, timeout: float) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": "aptwatch/0.1"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read()


def normalize_key(service_key: str) -> str:
    """data.go.kr는 Encoding/Decoding 두 가지 키를 준다. 어느 쪽이든 Decoding 형태로 맞춘다."""
    key = service_key.strip()
    if "%" in key:
        key = urllib.parse.unquote(key)
    return key


def build_url(service_key: str, lawd_cd: str, deal_ym: str, page_no: int,
              num_rows: int = PAGE_SIZE) -> str:
    params = {
        "serviceKey": normalize_key(service_key),
        "LAWD_CD": lawd_cd,
        "DEAL_YMD": deal_ym,
        "pageNo": str(page_no),
        "numOfRows": str(num_rows),
    }
    return ENDPOINT + "?" + urllib.parse.urlencode(params)


def _text(node: Optional[ET.Element], path: str) -> str:
    if node is None:
        return ""
    found = node.find(path)
    return (found.text or "").strip() if found is not None else ""


def parse_page(raw: bytes) -> Page:
    try:
        root = ET.fromstring(raw)
    except ET.ParseError as exc:
        snippet = raw[:200].decode("utf-8", "replace")
        raise ApiError(f"XML이 아닌 응답: {snippet!r}") from exc

    if root.tag == "OpenAPI_ServiceResponse":
        header = root.find("cmmMsgHeader")
        msg = _text(header, "returnAuthMsg") or _text(header, "errMsg")
        code = _text(header, "returnReasonCode")
        raise ApiError(f"API 오류 {code}: {msg}")

    code = _text(root, "header/resultCode")
    if code not in SUCCESS_CODES:
        raise ApiError(f"API 오류 {code}: {_text(root, 'header/resultMsg')}")

    body = root.find("body")
    items: List[Dict[str, str]] = []
    if body is not None:
        for item in body.findall("items/item"):
            items.append({child.tag: (child.text or "").strip() for child in item})
    total = _text(body, "totalCount")
    page_no = _text(body, "pageNo")
    return Page(
        items=items,
        total_count=int(total) if total else len(items),
        page_no=int(page_no) if page_no else 1,
        raw=raw,
    )


def fetch_page(service_key: str, lawd_cd: str, deal_ym: str, page_no: int,
               transport: Transport = default_transport, timeout: float = 30.0,
               retries: int = 4, backoff: float = 2.0,
               sleep: Callable[[float], None] = time.sleep) -> Page:
    url = build_url(service_key, lawd_cd, deal_ym, page_no)
    last_exc: Optional[Exception] = None
    for attempt in range(retries + 1):
        try:
            return parse_page(transport(url, timeout))
        except ApiError:
            raise  # 인증키 오류 같은 응답은 재시도해도 같다
        except (urllib.error.URLError, TimeoutError, ConnectionError, OSError) as exc:
            last_exc = exc
            if attempt < retries:
                sleep(backoff * (2 ** attempt))
    raise ConnectionError(f"{lawd_cd} {deal_ym} p{page_no} 연결 실패: {last_exc}")


def fetch_month(service_key: str, lawd_cd: str, deal_ym: str,
                transport: Transport = default_transport, **kwargs) -> MonthResult:
    result = MonthResult(lawd_cd=lawd_cd, deal_ym=deal_ym)
    page_no = 1
    while True:
        page = fetch_page(service_key, lawd_cd, deal_ym, page_no, transport=transport, **kwargs)
        result.items.extend(page.items)
        result.raw_pages.append(page.raw)
        result.total_count = page.total_count
        if not page.items or len(result.items) >= page.total_count:
            break
        page_no += 1
    return result
