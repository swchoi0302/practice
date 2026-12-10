"""DART OpenAPI 공시 수집 스크립트 (1차 버전).

관심종목 파일(watchlist.csv)에 적힌 국내 종목의 공시 목록을 DART OpenAPI에서 받아
data/disclosures.csv 에 누적 저장합니다. 이미 저장된 접수번호(rcept_no)는 건너뜁니다.

사용법:
    export DART_API_KEY=발급받은_인증키      # https://opendart.fss.or.kr 에서 무료 발급
    python dart_disclosures.py                 # 최근 7일
    python dart_disclosures.py --days 30
    python dart_disclosures.py --start 20261101 --end 20261208

표준 라이브러리만 사용하므로 별도 설치가 필요 없습니다 (Python 3.9+).
"""
from __future__ import annotations

import argparse
import csv
import io
import json
import os
import sys
import time
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
import zipfile
from datetime import date, datetime, timedelta
from pathlib import Path

API_BASE = "https://opendart.fss.or.kr/api"
VIEWER_URL = "https://dart.fss.or.kr/dsaf001/main.do?rcpNo={rcept_no}"
PAGE_COUNT = 100  # DART 최대값
CORP_CACHE_MAX_AGE_DAYS = 7

ROOT = Path(__file__).resolve().parent
DEFAULT_WATCHLIST = ROOT / "watchlist.csv"
DATA_DIR = ROOT / "data"
CORP_CACHE = DATA_DIR / "corp_codes.json"
DEFAULT_OUTPUT = DATA_DIR / "disclosures.csv"

OUTPUT_FIELDS = [
    "rcept_dt", "stock_code", "corp_name", "report_nm", "flr_nm",
    "corp_cls", "rm", "rcept_no", "corp_code", "url",
]


class DartError(RuntimeError):
    pass


# ---------------------------------------------------------------- HTTP
def http_get(url: str, params: dict, timeout: int = 30) -> bytes:
    full = f"{url}?{urllib.parse.urlencode(params)}"
    req = urllib.request.Request(full, headers={"User-Agent": "dart-disclosures/0.1"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read()


# ---------------------------------------------------------------- 고유번호
def load_corp_codes(api_key: str, refresh: bool = False, fetch=http_get) -> dict[str, dict]:
    """종목코드(6자리) -> {corp_code, corp_name} 매핑. 7일간 로컬 캐시."""
    if CORP_CACHE.exists() and not refresh:
        age = time.time() - CORP_CACHE.stat().st_mtime
        if age < CORP_CACHE_MAX_AGE_DAYS * 86400:
            return json.loads(CORP_CACHE.read_text(encoding="utf-8"))

    raw = fetch(f"{API_BASE}/corpCode.xml", {"crtfc_key": api_key})
    mapping = parse_corp_code_zip(raw)
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    CORP_CACHE.write_text(json.dumps(mapping, ensure_ascii=False), encoding="utf-8")
    return mapping


def parse_corp_code_zip(raw: bytes) -> dict[str, dict]:
    try:
        zf = zipfile.ZipFile(io.BytesIO(raw))
    except zipfile.BadZipFile:
        # 인증키 오류 등은 zip이 아니라 JSON/XML 오류 메시지로 옵니다.
        raise DartError(f"corpCode.xml 응답이 zip이 아닙니다: {raw[:200]!r}")
    xml_name = next(n for n in zf.namelist() if n.lower().endswith(".xml"))
    root = ET.fromstring(zf.read(xml_name))
    mapping: dict[str, dict] = {}
    for item in root.iter("list"):
        stock_code = (item.findtext("stock_code") or "").strip()
        if not stock_code:
            continue  # 비상장사
        mapping[stock_code] = {
            "corp_code": (item.findtext("corp_code") or "").strip(),
            "corp_name": (item.findtext("corp_name") or "").strip(),
        }
    return mapping


# ---------------------------------------------------------------- 관심종목
def load_watchlist(path: Path) -> list[dict]:
    """watchlist.csv: stock_code,name 형식. '#'으로 시작하는 줄은 무시."""
    rows = []
    with path.open(encoding="utf-8-sig") as f:
        lines = [ln for ln in f if ln.strip() and not ln.lstrip().startswith("#")]
    for row in csv.DictReader(lines):
        code = (row.get("stock_code") or "").strip()
        if not code:
            continue
        rows.append({"stock_code": code.zfill(6), "name": (row.get("name") or "").strip()})
    return rows


# ---------------------------------------------------------------- 공시목록
def fetch_disclosures(api_key: str, corp_code: str, start: str, end: str,
                      fetch=http_get, pause: float = 0.2) -> list[dict]:
    """한 회사의 기간 내 공시 목록 (모든 페이지)."""
    results: list[dict] = []
    page = 1
    while True:
        params = {
            "crtfc_key": api_key, "corp_code": corp_code,
            "bgn_de": start, "end_de": end,
            "page_no": page, "page_count": PAGE_COUNT,
        }
        data = json.loads(fetch(f"{API_BASE}/list.json", params).decode("utf-8"))
        status = data.get("status")
        if status == "013":  # 조회된 데이터 없음
            break
        if status != "000":
            raise DartError(f"DART 오류 {status}: {data.get('message')}")
        results.extend(data.get("list", []))
        if page >= int(data.get("total_page", 1)):
            break
        page += 1
        time.sleep(pause)
    return results


# ---------------------------------------------------------------- 저장
def load_seen(path: Path) -> set[str]:
    if not path.exists():
        return set()
    with path.open(encoding="utf-8-sig") as f:
        return {row["rcept_no"] for row in csv.DictReader(f)}


def append_rows(path: Path, rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    new_file = not path.exists()
    # utf-8-sig: 엑셀에서 한글이 깨지지 않도록
    with path.open("a", encoding="utf-8-sig" if new_file else "utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=OUTPUT_FIELDS, extrasaction="ignore")
        if new_file:
            w.writeheader()
        w.writerows(rows)


# ---------------------------------------------------------------- main
def resolve_api_key() -> str:
    key = os.environ.get("DART_API_KEY", "").strip()
    env_file = ROOT / ".env"
    if not key and env_file.exists():
        for line in env_file.read_text(encoding="utf-8").splitlines():
            if line.strip().startswith("DART_API_KEY="):
                key = line.split("=", 1)[1].strip().strip('"').strip("'")
    if not key:
        sys.exit("DART_API_KEY 환경변수(또는 .env 파일)에 OpenDART 인증키를 넣어 주세요.")
    return key


def parse_args(argv=None):
    p = argparse.ArgumentParser(description="관심종목 DART 공시 수집")
    p.add_argument("--watchlist", type=Path, default=DEFAULT_WATCHLIST)
    p.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    p.add_argument("--days", type=int, default=7, help="오늘 포함 최근 N일 (기본 7)")
    p.add_argument("--start", help="시작일 YYYYMMDD (지정 시 --days 무시)")
    p.add_argument("--end", help="종료일 YYYYMMDD (기본 오늘)")
    p.add_argument("--refresh-corp-codes", action="store_true", help="고유번호 캐시 새로 받기")
    return p.parse_args(argv)


def run(argv=None, fetch=http_get, api_key: str | None = None) -> int:
    args = parse_args(argv)
    api_key = api_key or resolve_api_key()
    end = args.end or date.today().strftime("%Y%m%d")
    start = args.start or (datetime.strptime(end, "%Y%m%d").date()
                           - timedelta(days=args.days - 1)).strftime("%Y%m%d")

    watchlist = load_watchlist(args.watchlist)
    corp_codes = load_corp_codes(api_key, args.refresh_corp_codes, fetch=fetch)
    seen = load_seen(args.output)

    new_rows: list[dict] = []
    for item in watchlist:
        info = corp_codes.get(item["stock_code"])
        label = f"{item['name'] or ''}({item['stock_code']})"
        if not info:
            print(f"[건너뜀] {label}: DART 고유번호를 찾을 수 없음", file=sys.stderr)
            continue
        try:
            rows = fetch_disclosures(api_key, info["corp_code"], start, end, fetch=fetch)
        except DartError as e:
            print(f"[오류] {label}: {e}", file=sys.stderr)
            continue
        fresh = [r for r in rows if r.get("rcept_no") not in seen]
        for r in fresh:
            r["url"] = VIEWER_URL.format(rcept_no=r["rcept_no"])
            r.setdefault("stock_code", item["stock_code"])
            seen.add(r["rcept_no"])
        new_rows.extend(fresh)
        print(f"{label}: {len(rows)}건 조회, 신규 {len(fresh)}건")

    new_rows.sort(key=lambda r: (r.get("rcept_dt", ""), r.get("rcept_no", "")))
    if new_rows:
        append_rows(args.output, new_rows)
    print(f"기간 {start}~{end}: 신규 공시 {len(new_rows)}건 -> {args.output}")
    for r in new_rows:
        print(f"  {r['rcept_dt']} {r.get('corp_name','')} | {r.get('report_nm','').strip()} | {r['url']}")
    return 0


if __name__ == "__main__":
    sys.exit(run())
