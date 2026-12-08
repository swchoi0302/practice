# 주식정보: 국내 공시 수집

`watchlist.csv` 에 적은 국내 종목의 DART 공시 목록을 받아 `data/disclosures.csv` 에 누적 저장합니다.

## 준비
1. [OpenDART](https://opendart.fss.or.kr) 에서 인증키(무료)를 발급받습니다.
2. `.env.example` 을 `.env` 로 복사하고 키를 넣거나, `DART_API_KEY` 환경변수를 설정합니다.
3. `watchlist.csv` 에 `종목코드,이름` 을 한 줄씩 적습니다.

## 실행
```bash
python dart_disclosures.py            # 최근 7일
python dart_disclosures.py --days 30  # 최근 30일
python dart_disclosures.py --start 20261101 --end 20261208
```
- 이미 저장한 공시(접수번호 기준)는 다시 저장하지 않으므로 매일 실행해도 중복이 생기지 않습니다.
- 결과 CSV에는 공시 원문 링크(`url`)가 들어가며, 엑셀에서 바로 열 수 있습니다(UTF-8 BOM).
- 종목코드→DART 고유번호 매핑은 `data/corp_codes.json` 에 7일간 캐시됩니다 (`--refresh-corp-codes` 로 갱신).

## 테스트
```bash
python -m unittest discover -s tests
```
