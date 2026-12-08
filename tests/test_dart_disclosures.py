import csv
import io
import json
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import dart_disclosures as dd  # noqa: E402

CORP_XML = """<?xml version="1.0" encoding="UTF-8"?>
<result>
  <list><corp_code>00126380</corp_code><corp_name>삼성전자</corp_name><stock_code>005930</stock_code><modify_date>20240101</modify_date></list>
  <list><corp_code>99999999</corp_code><corp_name>비상장사</corp_name><stock_code> </stock_code><modify_date>20240101</modify_date></list>
</result>"""


def corp_zip():
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("CORPCODE.xml", CORP_XML)
    return buf.getvalue()


def item(no, dt="20261201", nm="주요사항보고서"):
    return {"corp_code": "00126380", "corp_name": "삼성전자", "stock_code": "005930",
            "corp_cls": "Y", "report_nm": nm, "rcept_no": no, "flr_nm": "삼성전자",
            "rcept_dt": dt, "rm": ""}


class FakeDart:
    def __init__(self, pages):
        self.pages = pages
        self.calls = []

    def __call__(self, url, params):
        self.calls.append((url, dict(params)))
        if url.endswith("corpCode.xml"):
            return corp_zip()
        page = params["page_no"]
        if not self.pages:
            return json.dumps({"status": "013", "message": "조회된 데이타가 없습니다."}).encode()
        return json.dumps({"status": "000", "message": "정상", "page_no": page,
                           "total_page": len(self.pages),
                           "list": self.pages[page - 1]}).encode()


class Tests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        patcher = mock.patch.multiple(dd, DATA_DIR=self.tmp, CORP_CACHE=self.tmp / "corp.json")
        patcher.start()
        self.addCleanup(patcher.stop)
        mock.patch.object(dd.time, "sleep").start()
        self.addCleanup(mock.patch.stopall)
        self.wl = self.tmp / "wl.csv"
        self.wl.write_text("# c\nstock_code,name\n5930,삼성전자\n123456,없는회사\n", encoding="utf-8")
        self.out = self.tmp / "out.csv"

    def args(self):
        return ["--watchlist", str(self.wl), "--output", str(self.out),
                "--start", "20261201", "--end", "20261208"]

    def test_parse_corp_zip_skips_unlisted(self):
        m = dd.parse_corp_code_zip(corp_zip())
        self.assertEqual(m, {"005930": {"corp_code": "00126380", "corp_name": "삼성전자"}})

    def test_bad_zip_raises(self):
        with self.assertRaises(dd.DartError):
            dd.parse_corp_code_zip(b'{"status":"010"}')

    def test_watchlist_pads_codes(self):
        self.assertEqual([r["stock_code"] for r in dd.load_watchlist(self.wl)], ["005930", "123456"])

    def test_pagination_and_dedupe_across_runs(self):
        fake = FakeDart([[item("1"), item("2")], [item("3", dt="20261202")]])
        dd.run(self.args(), fetch=fake, api_key="k")
        list_calls = [c for c in fake.calls if c[0].endswith("list.json")]
        self.assertEqual([c[1]["page_no"] for c in list_calls], [1, 2])
        self.assertEqual(list_calls[0][1]["corp_code"], "00126380")
        with self.out.open(encoding="utf-8-sig") as f:
            rows = list(csv.DictReader(f))
        self.assertEqual([r["rcept_no"] for r in rows], ["1", "2", "3"])
        self.assertTrue(rows[0]["url"].endswith("rcpNo=1"))

        # 두 번째 실행: 신규 1건만 추가
        fake2 = FakeDart([[item("1"), item("2"), item("4", dt="20261203")]])
        dd.run(self.args(), fetch=fake2, api_key="k")
        with self.out.open(encoding="utf-8-sig") as f:
            rows = list(csv.DictReader(f))
        self.assertEqual([r["rcept_no"] for r in rows], ["1", "2", "3", "4"])
        # 캐시가 있으므로 corpCode.xml은 다시 받지 않음
        self.assertFalse(any(c[0].endswith("corpCode.xml") for c in fake2.calls))

    def test_no_data(self):
        dd.run(self.args(), fetch=FakeDart([]), api_key="k")
        self.assertFalse(self.out.exists())

    def test_api_error_is_reported_not_fatal(self):
        def fetch(url, params):
            if url.endswith("corpCode.xml"):
                return corp_zip()
            return json.dumps({"status": "020", "message": "요청 제한 초과"}).encode()
        self.assertEqual(dd.run(self.args(), fetch=fetch, api_key="k"), 0)


if __name__ == "__main__":
    unittest.main()
