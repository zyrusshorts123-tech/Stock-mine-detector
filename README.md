# 💣 급등주 지뢰 3초 판독기

**급등주 사기 전에, 공시 지뢰부터 확인하세요.**

종목명(또는 6자리 코드)을 넣으면 최근 공시 최대 150건을 훑어서
**유상증자 · 전환사채(CB) · BW · 관리종목 · 거래정지 · 횡령/배임** 같은
주가를 뒤집어 놓는 공시를 3초 안에 골라줍니다.

[![Deploy with Vercel](https://vercel.com/button)](https://vercel.com/new/clone?repository-url=https://github.com/zyrusshorts123-tech/Stock-mine-detector)

👉 원클릭 배포: <https://vercel.com/new/clone?repository-url=https://github.com/zyrusshorts123-tech/Stock-mine-detector>

무료 · 회원가입 없음 · 광고 없음.

---

## 무엇을 판독하나

| 구분 | 잡아내는 공시 |
|---|---|
| 🔴 **고위험** | 유상증자, 전환사채(CB), 신주인수권부사채(BW), 교환사채(EB), CB 전환청구(물량 출회), 전환가액 조정(리픽싱), 관리종목 지정/우려, 상장폐지, 매매거래정지, 불성실공시법인, 회생절차, 자본잠식, 감사의견, 횡령·배임 |
| 🟡 **주의** | 최대주주 변경, 임원·주요주주 지분 변동, 5% 이상 대량보유 변동, 단기과열종목, 투자경고/투자위험종목, 시황변동 조회공시, 공급계약 해지 |

최근 공시 목록에서 위 키워드가 걸린 건수에 따라 결과를 세 단계로 나눕니다.

- 🔴 **위험** — 고위험 공시가 1건 이상
- 🟡 **주의** — 주의 공시만 있음
- 🟢 **깨끗함** — 최근 공시에서 지뢰 키워드 미발견

## API

같은 서버를 그대로 API로 쓸 수 있습니다. (CORS 허용)

```bash
# 예시 종목 4종
GET /api/load

# 종목명 자동완성
GET /api/search?q=삼성

# 공시 판독 (코드 또는 종목명)
GET /api/check?code=005930
GET /api/check?q=에코프로
```

## 방문자 통계 (`/stats`)

오늘 몇 명이 왔는지 한 화면에서 보려면 <https://stock-mine-detector.vercel.app/stats> 를 엽니다.

- 기준: **한국 시간(Asia/Seoul)** 날짜. 매일 00:00(KST)에 새 날짜로 집계합니다.
- 보여주는 값: 오늘 **순 방문자(UV)**, 오늘 **조회수(PV)**, 오늘 **종목 판독 수**(`/api/check`), 오늘 **종목 검색 수**(`/api/search`), 최근 14일 추이, 누적 순 방문자.
- 순 방문자는 브라우저마다 다른 임의 ID(`localStorage` + 쿠키)를 HyperLogLog 로 중복 제거합니다. 봇·헬스체크·`/stats` 자신의 조회는 집계하지 않습니다.
- 숫자는 Vercel Marketplace 의 **Upstash for Redis 무료 플랜**(`KV_REST_API_URL` / `KV_REST_API_TOKEN`)에 90일 보관합니다. 서버리스 함수 메모리와 달리 재배포·콜드스타트에도 사라지지 않습니다.
- JSON 으로도 볼 수 있습니다: `GET /api/stats?fmt=json`

집계 엔드포인트: `GET /api/track?vid=<방문자ID>` (index.html 로드 시 1회 호출)

## 로컬 실행

`/api/check` 응답 예시:

```json
{
  "stock": { "code": "005930", "name": "삼성전자", "market": "코스피",
             "price": "71,200", "change_rate": "1.23", "compare_dir": "RISING" },
  "verdict": "clean | caution | danger",
  "verdict_title": "최근 공시 기준 지뢰 미발견",
  "verdict_desc": "…",
  "scanned_count": 150,
  "date_range": { "from": "2025-07-01", "to": "2025-12-04" },
  "tag_counts": [ { "tag": "유상증자", "count": 2 } ],
  "flagged": [ { "title": "…", "date": "…", "author": "…", "level": "high", "tags": ["…"] } ],
  "recent": [ … ]
}
```

## 로컬 실행

```bash
pip install -r requirements.txt
python app.py        # http://127.0.0.1:5000  (같은 서버가 페이지와 API 를 모두 제공)
```

Vercel 과 동일한 환경으로 돌려보려면:

```bash
npx vercel@latest dev
```

## 구조

```
app.py            Flask 앱 — 페이지 + API (/api/load, /api/search, /api/check) 한 파일
api/index.py      app.py 를 그대로 노출하는 래퍼 (Vercel `/api` 디렉터리 방식 대비)
public/index.html 단일 페이지 UI (빌드 없음, 순수 HTML/CSS/JS)
vercel.json       함수 maxDuration · 보안 헤더 설정
requirements.txt  flask, requests
```

프레임워크도 빌드 단계도 없습니다. HTML 한 장 + Flask 한 파일입니다.
Vercel 은 루트 `app.py` 의 Flask 앱을 감지해 모든 요청을 그 앱으로 보내고,
`public/` 아래 정적 파일은 CDN 에서 바로 서빙합니다.

## 데이터 출처

- 종목 기본 정보 · 공시 목록: 네이버 금융 공개 API (`m.stock.naver.com`)
- 공시 원문: [DART 전자공시시스템](https://dart.fss.or.kr)

## ⚠️ 면책

이 도구는 공시 **제목**을 키워드로 분류한 참고 자료입니다.
미상환 CB 잔액, 리픽싱 조건, 재무 상태, 공시 **본문 내용**은 반드시 DART에서 직접 확인하세요.
본 도구의 결과는 투자 권유가 아니며, 투자 판단과 그 결과의 책임은 투자자 본인에게 있습니다.

데이터의 정확성·완전성·실시간성을 보장하지 않습니다. 네이버 측 API 변경으로 동작이 중단될 수 있습니다.

## 만든 사람

유튜브 **세력주돌려차기** — 확률·통계 기반 매매기법
📢 무료 시황·상한가 팩트체크: [@sedolstock](https://t.me/sedolstock)
