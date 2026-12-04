"""급등주 지뢰 3초 판독기 - Flask 앱 (Vercel Python 런타임)

네이버 금융 공개 API에서 종목 기본정보와 최근 공시 목록을 읽어
유상증자·CB/BW·관리종목·거래정지 등 '지뢰' 키워드를 골라냅니다.

엔드포인트
  GET /api/load                예시 종목 4종
  GET /api/search?q=삼성       종목명 자동완성
  GET /api/check?code=005930   공시 판독 (또는 ?q=종목명)
"""

import os
import time

import requests
from flask import Flask, jsonify, request, send_file

app = Flask(__name__)

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Linux; Android 13) AppleWebKit/537.36",
    "Accept": "application/json",
}

EXAMPLES = [
    {"code": "005930", "name": "삼성전자", "market": "코스피"},
    {"code": "000660", "name": "SK하이닉스", "market": "코스피"},
    {"code": "035720", "name": "카카오", "market": "코스피"},
    {"code": "086520", "name": "에코프로", "market": "코스닥"},
]

HIGH_RISK_RULES = [
    ("유상증자", "유상증자"),
    ("전환사채", "전환사채(CB)"),
    ("신주인수권부사채", "BW(신주인수권부사채)"),
    ("교환사채", "교환사채(EB)"),
    ("전환청구권", "CB 전환청구(물량 출회)"),
    ("전환가액", "전환가액 조정(리픽싱)"),
    ("관리종목", "관리종목 지정/우려"),
    ("상장폐지", "상장폐지 관련"),
    ("매매거래정지", "거래정지"),
    ("불성실공시", "불성실공시법인"),
    ("회생절차", "회생절차"),
    ("자본잠식", "자본잠식"),
    ("감사의견", "감사의견 관련"),
    ("횡령", "횡령·배임"),
    ("배임", "횡령·배임"),
]

CAUTION_RULES = [
    ("최대주주변경", "최대주주 변경"),
    ("최대주주 변경", "최대주주 변경"),
    ("소유상황보고서", "임원·주요주주 지분 변동"),
    ("대량보유상황보고서", "5% 이상 대량보유 변동"),
    ("단기과열", "단기과열종목"),
    ("투자경고", "투자경고종목"),
    ("투자위험", "투자위험종목"),
    ("현저한시황변동", "시황변동 조회공시"),
    ("조회공시요구", "조회공시 요구"),
    ("단일판매ㆍ공급계약해지", "공급계약 해지"),
    ("계약해지", "계약 해지"),
]

# 같은 종목을 연달아 조회할 때 네이버 쪽 부하를 줄이는 짧은 캐시 (웜 인스턴스 기준)
_CACHE = {}
_CACHE_TTL = 180  # seconds


def _cache_get(key):
    hit = _CACHE.get(key)
    if hit and time.time() - hit[0] < _CACHE_TTL:
        return hit[1]
    return None


def _cache_set(key, value):
    if len(_CACHE) > 200:
        _CACHE.clear()
    _CACHE[key] = (time.time(), value)


# 제목에 이 표현이 들어가면 키워드가 걸려도 지뢰로 보지 않는 오탐 방지 규칙
# 예) 삼성전자의 "해외증권시장주권등상장폐지"는 해외 DR 상장폐지 절차 공시로 국내 상장과 무관
EXCLUDE_RULES = [
    (("해외증권시장",), "상장폐지 관련"),
]


def search_stocks(query: str):
    q = (query or "").strip()
    if not q:
        return []
    key = f"search:{q}"
    cached = _cache_get(key)
    if cached is not None:
        return cached
    r = requests.get(
        "https://ac.stock.naver.com/ac",
        params={"q": q, "target": "stock"},
        headers=HEADERS,
        timeout=5,
    )
    r.raise_for_status()
    items = r.json().get("items") or []
    out = []
    for it in items:
        nation = it.get("nationCode")
        type_code = it.get("typeCode")
        if nation == "KOR" and type_code in ("KOSPI", "KOSDAQ", "KONEX"):
            out.append(
                {
                    "code": it.get("code", ""),
                    "name": it.get("name", ""),
                    "market": it.get("typeName") or type_code,
                }
            )
    out = out[:10]
    _cache_set(key, out)
    return out


def _excluded(title: str, label: str) -> bool:
    for hits, bad_label in EXCLUDE_RULES:
        if bad_label == label and all(h in title for h in hits):
            return True
    return False


def classify_disclosure(title: str):
    t = title or ""
    matched_high = []
    matched_caution = []
    for kw, label in HIGH_RISK_RULES:
        if kw in t and label not in matched_high:
            matched_high.append(label)
    for kw, label in CAUTION_RULES:
        if kw in t and label not in matched_caution:
            matched_caution.append(label)
    if matched_high:
        matched_high = [lb for lb in matched_high if not _excluded(t, lb)]
    if matched_caution:
        matched_caution = [lb for lb in matched_caution if not _excluded(t, lb)]
    if matched_high:
        return "high", matched_high + matched_caution
    if matched_caution:
        return "caution", matched_caution
    return "normal", []


# --- 응답 공통 처리 -------------------------------------------------------


@app.after_request
def _add_headers(resp):
    resp.headers["Access-Control-Allow-Origin"] = "*"
    resp.headers["Access-Control-Allow-Methods"] = "GET, OPTIONS"
    resp.headers["Access-Control-Allow-Headers"] = "Content-Type"
    resp.headers["Cache-Control"] = "public, max-age=60"
    return resp


# --- 라우팅 ---------------------------------------------------------------
# Vercel Python 런타임은 요청 경로를 그대로 Flask 에 넘기기도 하고,
# vercel.json rewrite 로 /api/index 로 모아 넘기기도 합니다.
# 그래서 (1) 경로에 붙은 /api 접두사를 떼고 (2) ?fn= 파라미터가 있으면
# 그것을 엔드포인트 이름으로 씁니다. 어느 쪽으로 들어와도 동작합니다.


class _ApiPrefixMiddleware:
    def __init__(self, wsgi_app):
        self.wsgi_app = wsgi_app

    def __call__(self, environ, start_response):
        path = environ.get("PATH_INFO", "") or "/"
        if path.startswith("/api/"):
            path = path[4:]
        elif path == "/api":
            path = "/"
        environ["PATH_INFO"] = path or "/"
        return self.wsgi_app(environ, start_response)


app.wsgi_app = _ApiPrefixMiddleware(app.wsgi_app)


def _endpoint_name() -> str:
    """?fn= / ?ep= 또는 경로 마지막 조각에서 엔드포인트 이름을 찾는다."""
    valid = ("load", "search", "check")
    for key in ("fn", "ep", "endpoint"):
        v = (request.args.get(key) or "").strip().lower()
        if v in valid:
            return v
    seg = (request.path or "").rstrip("/").rsplit("/", 1)[-1].lower()
    if seg.endswith(".py"):
        seg = seg[:-3]
    return seg


def _load_payload():
    return jsonify(examples=EXAMPLES)


def _search_payload():
    q = request.args.get("q", "").strip()
    if not q:
        return jsonify(items=[])
    try:
        return jsonify(items=search_stocks(q))
    except Exception as e:  # noqa: BLE001
        return jsonify(items=[], error=str(e)), 502


def _check_payload():
    code = request.args.get("code", "").strip()
    q = request.args.get("q", "").strip()

    if not code and q:
        try:
            matches = search_stocks(q)
            if matches:
                code = matches[0]["code"]
        except Exception as e:  # noqa: BLE001
            return jsonify(error=f"종목 검색 실패: {e}"), 502

    if not code or len(code) != 6 or not code.isdigit():
        return jsonify(error="국내 상장 종목명 또는 6자리 종목코드를 입력해 주세요."), 400

    key = f"check:{code}"
    cached = _cache_get(key)
    if cached is not None:
        return jsonify(cached)

    try:
        basic_res = requests.get(
            f"https://m.stock.naver.com/api/stock/{code}/basic",
            headers=HEADERS,
            timeout=5,
        )
        if basic_res.status_code != 200:
            return jsonify(error="종목 기본 정보를 불러오지 못했습니다."), 404
        basic = basic_res.json()

        disclosures = []
        for page in (1, 2, 3):
            d_res = requests.get(
                f"https://m.stock.naver.com/api/stock/{code}/disclosure",
                params={"pageSize": 50, "page": page},
                headers=HEADERS,
                timeout=5,
            )
            if d_res.status_code != 200:
                break
            chunk = d_res.json()
            if not isinstance(chunk, list) or not chunk:
                break
            disclosures.extend(chunk)
            if len(chunk) < 50:
                break
    except Exception as e:  # noqa: BLE001
        return jsonify(error=f"공시 조회 중 오류: {e}"), 502

    high_items = []
    caution_items = []
    all_items = []
    tag_counts = {}

    for d in disclosures:
        if not isinstance(d, dict):
            continue
        title = d.get("title", "") or ""
        dt = (d.get("datetime") or "")[:10]
        author = d.get("author", "") or ""
        level, tags = classify_disclosure(title)
        row = {
            "title": title,
            "date": dt,
            "author": author,
            "level": level,
            "tags": tags,
        }
        all_items.append(row)
        if level == "high":
            high_items.append(row)
        elif level == "caution":
            caution_items.append(row)
        for tg in tags:
            tag_counts[tg] = tag_counts.get(tg, 0) + 1

    if high_items:
        verdict = "danger"
        verdict_title = f"고위험 지뢰 {len(high_items)}건 발견"
        verdict_desc = "유상증자·CB/BW·관리/거래정지 등 물량 희석 또는 리스크 공시가 최근 내역에 있습니다."
    elif caution_items:
        verdict = "caution"
        verdict_title = f"주의 공시 {len(caution_items)}건 발견"
        verdict_desc = "최대주주/주요주주 지분 변동 또는 단기과열·투자경고 등 변동성 공시가 확인됩니다."
    else:
        verdict = "clean"
        verdict_title = "최근 공시 기준 지뢰 미발견"
        verdict_desc = f"최근 공시 {len(all_items)}건에서 유증·CB·관리종목 등 주요 지뢰 키워드가 보이지 않습니다."

    oldest_date = all_items[-1]["date"] if all_items else ""
    newest_date = all_items[0]["date"] if all_items else ""

    market_name = (
        (basic.get("stockExchangeType") or {}).get("name")
        or basic.get("marketCode")
        or ""
    )
    payload = {
        "stock": {
            "code": basic.get("itemCode", code),
            "name": basic.get("stockName", code),
            "market": market_name,
            "price": basic.get("closePrice", "-"),
            "change_rate": basic.get("fluctuationsRatio", "0"),
            "compare_dir": (basic.get("compareToPreviousPrice") or {}).get("name", "EVEN"),
        },
        "verdict": verdict,
        "verdict_title": verdict_title,
        "verdict_desc": verdict_desc,
        "scanned_count": len(all_items),
        "date_range": {"from": oldest_date, "to": newest_date},
        "tag_counts": [
            {"tag": k, "count": v}
            for k, v in sorted(tag_counts.items(), key=lambda x: -x[1])
        ],
        "flagged": (high_items + caution_items)[:40],
        "recent": all_items[:30],
    }
    _cache_set(key, payload)
    return jsonify(payload)


_DISPATCH = {
    "load": _load_payload,
    "search": _search_payload,
    "check": _check_payload,
}


def _handle():
    name = _endpoint_name()
    handler = _DISPATCH.get(name)
    if handler:
        return handler()
    if name in ("", "index", "index.html", "root"):
        # 로컬에서 `python app.py` 로 띄웠을 때 루트/페이지 경로는 HTML 을 보여준다.
        if request.path in ("/", "", "/index.html") and _html_exists():
            return send_file(_HTML_PATH, mimetype="text/html")
        return jsonify(
            service="급등주 지뢰 3초 판독기",
            endpoints=["/api/load", "/api/search?q=", "/api/check?code="],
        )
    return jsonify(error=f"알 수 없는 엔드포인트: /{name}"), 404


@app.get("/load")
@app.get("/api/load")
@app.get("/search")
@app.get("/api/search")
@app.get("/check")
@app.get("/api/check")
@app.get("/")
@app.get("/index")
@app.get("/index.html")
@app.get("/api/index")
def router():
    return _handle()


@app.route("/<path:_any>")
def _catch_all(_any):
    return _handle()


@app.errorhandler(404)
def _not_found(_e):
    return jsonify(error="not found"), 404


@app.errorhandler(500)
def _server_error(_e):
    return jsonify(error="서버 오류가 발생했습니다."), 500


# --- 정적 페이지 폴백 -----------------------------------------------------
# Vercel 이 public/ 을 정적으로 서빙하지만, 혹시 루트가 함수로 들어오는 경우에도
# index.html 을 그대로 돌려줘서 페이지가 뜨게 합니다.

_HTML_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "public", "index.html")


def _html_exists():
    return os.path.exists(_HTML_PATH)


@app.get("/__page")
def page():
    if _html_exists():
        return send_file(_HTML_PATH, mimetype="text/html")
    return jsonify(error="index.html not found"), 404


if __name__ == "__main__":
    app.run(host="127.0.0.1", port=5000, debug=True)