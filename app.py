"""급등주 지뢰 3초 판독기 - Flask 앱 (Vercel Python 런타임)

네이버 금융 공개 API에서 종목 기본정보와 최근 공시 목록을 읽어
유상증자·CB/BW·관리종목·거래정지 등 '지뢰' 키워드를 골라냅니다.

엔드포인트
  GET /api/load                예시 종목 4종
  GET /api/search?q=삼성       종목명 자동완성
  GET /api/check?code=005930   공시 판독 (또는 ?q=종목명)
"""

import base64
import datetime as _dt
import os
import re as _re
import time
import uuid as _uuid

import requests
from flask import Flask, Response, jsonify, request, send_file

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
    if request.path.startswith(("/stats", "/track")):
        # 통계 페이지와 집계 엔드포인트는 절대 캐시하지 않는다(숫자가 바로 보이도록).
        resp.headers["Cache-Control"] = "no-store, max-age=0"
    else:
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
        items = search_stocks(q)
    except Exception as e:  # noqa: BLE001
        return jsonify(items=[], error=str(e)), 502
    if items:
        _record("search")
    return jsonify(items=items)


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
        _record("check")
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
    _record("check")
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


# --- 방문자 통계 (KST 기준, Upstash Redis 무료 플랜 / Vercel Marketplace) ----
#
# Vercel 서버리스 함수의 메모리·/tmp 는 인스턴스가 식으면 사라진다. 그래서 숫자는
# Vercel Marketplace 의 Upstash for Redis(무료 500,000 commands/월)에 남긴다.
# 연결 시 자동 주입되는 환경변수: KV_REST_API_URL, KV_REST_API_TOKEN
#
# 키 구조 (모두 mvd: 접두사, 90일 보관)
#   mvd:pv:{YYYY-MM-DD}      그날 페이지 조회수 (index.html 로드 시 /api/track)
#   mvd:uv:{YYYY-MM-DD}      그날 순 방문자 수 (vid 를 HyperLogLog 로 중복 제거)
#   mvd:scan:{YYYY-MM-DD}    그날 종목 판독 횟수 (/api/check 성공)
#   mvd:search:{YYYY-MM-DD}  그날 종목 검색 횟수 (/api/search 결과 있음)
#   mvd:uv:all               누적 순 방문자 (전체 기간 HLL)
#   mvd:days                 집계가 기록된 날짜 목록

_STATS_TTL = 90 * 24 * 60 * 60  # 90일
_STATS_PREFIX = "mvd:"
# KV 가 없거나 잠깐 죽었을 때 화면이 비지 않도록 두는 웜 인스턴스용 임시 집계
_MEM_STATS = {"pv": {}, "uv": {}, "scan": {}, "search": {}, "all": set()}
_UA_BOT = _re.compile(
    r"(bot|crawler|spider|slurp|headless|phantom|curl|wget|python-requests|"
    r"python-urllib|vercel-|healthcheck|uptime|monitor|facebookexternalhit|"
    r"preview|playwright|puppeteer|axios|go-http-client)",
    _re.I,
)
_VID_OK = _re.compile(r"^[A-Za-z0-9_-]{8,64}$")
_PIXEL_GIF = base64.b64decode(
    "R0lGODlhAQABAIAAAAAAAP///yH5BAEAAAAALAAAAAABAAEAAAIBRAA7"
)


def _kst_now():
    # 한국은 서머타임이 없어 고정 +9 오프셋이면 충분하다(tzdata 불필요).
    return _dt.datetime.now(_dt.timezone(_dt.timedelta(hours=9)))


def _kv_env():
    url = (
        os.environ.get("KV_REST_API_URL")
        or os.environ.get("UPSTASH_REDIS_REST_URL")
        or ""
    ).strip().rstrip("/")
    token = (
        os.environ.get("KV_REST_API_TOKEN")
        or os.environ.get("UPSTASH_REDIS_REST_TOKEN")
        or ""
    ).strip()
    read_token = (os.environ.get("KV_REST_API_READ_ONLY_TOKEN") or token).strip()
    return url, token, read_token


def _kv_pipeline(commands, read_only=False, timeout=1.8):
    """Upstash REST /pipeline 으로 여러 명령을 한 번에 보낸다."""
    url, token, read_token = _kv_env()
    if not (url and token):
        raise RuntimeError("KV_NOT_CONFIGURED")
    res = requests.post(
        url + "/pipeline",
        json=commands,
        headers={"Authorization": "Bearer " + (read_token if read_only else token)},
        timeout=timeout,
    )
    res.raise_for_status()
    data = res.json()
    out = []
    errors = []
    for item in data if isinstance(data, list) else []:
        if isinstance(item, dict):
            if item.get("error"):
                errors.append(item["error"])
            out.append(item.get("result"))
        else:
            out.append(None)
    if errors:
        app.logger.warning("kv command errors: %s", errors[:3])
    return out


def _is_bot() -> bool:
    ua = request.headers.get("User-Agent") or ""
    if not ua.strip():
        return True
    return bool(_UA_BOT.search(ua))


def _visitor_id():
    vid = (request.args.get("vid") or "").strip()
    if _VID_OK.match(vid):
        return vid
    cookie = (request.cookies.get("mvd_vid") or "").strip()
    if _VID_OK.match(cookie):
        return cookie
    return _uuid.uuid4().hex


def _record(kind, vid=None):
    """방문 이벤트 집계. 실패해도 서비스 응답에는 영향을 주지 않는다."""
    try:
        if _is_bot():
            return False
        day = _kst_now().strftime("%Y-%m-%d")
        p = _STATS_PREFIX
        if kind == "view":
            pv_key = p + "pv:" + day
            uv_key = p + "uv:" + day
            cmds = [["INCR", pv_key]]
            if vid:
                cmds.append(["PFADD", uv_key, vid])
                cmds.append(["PFADD", p + "uv:all", vid])
                _MEM_STATS["uv"].setdefault(day, set()).add(vid)
                _MEM_STATS["all"].add(vid)
            cmds.append(["SADD", p + "days", day])
            _MEM_STATS["pv"][day] = _MEM_STATS["pv"].get(day, 0) + 1
            res = _kv_pipeline(cmds)
            # 그날 첫 이벤트일 때만 만료 시간을 건다(명령 수 절약)
            try:
                if int(res[0] or 0) == 1:
                    _kv_pipeline([["EXPIRE", pv_key, _STATS_TTL], ["EXPIRE", uv_key, _STATS_TTL]])
            except Exception:  # noqa: BLE001
                pass
            return True
        if kind == "check":
            key = p + "scan:" + day
            _MEM_STATS["scan"][day] = _MEM_STATS["scan"].get(day, 0) + 1
        elif kind == "search":
            key = p + "search:" + day
            _MEM_STATS["search"][day] = _MEM_STATS["search"].get(day, 0) + 1
        else:
            return False
        res = _kv_pipeline([["INCR", key]])
        try:
            if int(res[0] or 0) == 1:
                _kv_pipeline([["EXPIRE", key, _STATS_TTL]])
        except Exception:  # noqa: BLE001
            pass
        return True
    except Exception as e:  # noqa: BLE001
        app.logger.warning("stats record failed (%s): %s", kind, e)
        return False


def _stats_snapshot(days=14):
    """오늘 + 최근 N일 통계. KV 장애 시에는 웜 인스턴스 메모리 집계로 대신한다."""
    today = _kst_now().date()
    dates = [today - _dt.timedelta(days=i) for i in range(days - 1, -1, -1)]
    p = _STATS_PREFIX
    info = {
        "storage": "none",
        "error": None,
        "generated_at": _kst_now().strftime("%Y-%m-%d %H:%M:%S"),
        "timezone": "Asia/Seoul",
        "days": [],
        "today": None,
        "all_uv": 0,
    }
    cmds = []
    for d in dates:
        ds = d.isoformat()
        cmds.append(["GET", p + "pv:" + ds])
        cmds.append(["PFCOUNT", p + "uv:" + ds])
        cmds.append(["GET", p + "scan:" + ds])
        cmds.append(["GET", p + "search:" + ds])
    cmds.append(["PFCOUNT", p + "uv:all"])
    try:
        res = _kv_pipeline(cmds, read_only=False, timeout=3.0)
        info["storage"] = "upstash"
    except Exception as e:  # noqa: BLE001
        info["storage"] = "memory"
        info["error"] = str(e)
        res = []
        for d in dates:
            ds = d.isoformat()
            res.extend(
                [
                    _MEM_STATS["pv"].get(ds, 0),
                    len(_MEM_STATS["uv"].get(ds, set())),
                    _MEM_STATS["scan"].get(ds, 0),
                    _MEM_STATS["search"].get(ds, 0),
                ]
            )
        res.append(len(_MEM_STATS["all"]))

    def _int(v):
        try:
            return int(v or 0)
        except (TypeError, ValueError):
            return 0

    rows = []
    for i, d in enumerate(dates):
        chunk = res[4 * i : 4 * i + 4]
        pv = _int(chunk[0]) if len(chunk) > 0 else 0
        uv = _int(chunk[1]) if len(chunk) > 1 else 0
        scan = _int(chunk[2]) if len(chunk) > 2 else 0
        search = _int(chunk[3]) if len(chunk) > 3 else 0
        rows.append(
            {
                "date": d.isoformat(),
                "label": f"{d.month}/{d.day}",
                "weekday": "월화수목금토일"[d.weekday()],
                "uv": uv,
                "pv": pv,
                "scan": scan,
                "search": search,
            }
        )
    info["days"] = rows
    info["today"] = rows[-1]
    info["all_uv"] = _int(res[-1]) if res else 0
    return info


def _render_stats(info, theme=""):
    t = info["today"] or {"uv": 0, "pv": 0, "scan": 0, "search": 0}
    max_uv = max([d["uv"] for d in info["days"]] + [1])

    def card(label, value, unit, hint=""):
        hint_html = f'<div class="hint">{hint}</div>' if hint else ""
        return (
            '<div class="stat">'
            f'<div class="stat-label">{label}</div>'
            f'<div class="stat-value">{value}<span class="unit">{unit}</span></div>'
            f"{hint_html}"
            "</div>"
        )

    cards = "".join(
        [
            card("오늘 방문자", t["uv"], "명", "중복 제거(UV)"),
            card("오늘 조회수", t["pv"], "회", "페이지 열린 횟수"),
            card("오늘 판독", t["scan"], "회", "/api/check"),
            card("오늘 종목검색", t["search"], "회", "/api/search"),
        ]
    )

    table_rows = []
    for d in reversed(info["days"]):
        pct = int(round(d["uv"] * 100 / max_uv)) if max_uv else 0
        is_today = d["date"] == (info["today"] or {}).get("date")
        cls = ' class="today"' if is_today else ""
        tag = ' <span class="badge">오늘</span>' if is_today else ""
        table_rows.append(
            f"<tr{cls}><td class=\"date\">{d['label']} ({d['weekday']}){tag}</td>"
            f'<td class="num">{d["uv"]}</td>'
            f'<td class="bar-cell"><span class="bar" style="width:{pct}%;min-width:{2 if pct else 0}px"></span></td>'
            f'<td class="num">{d["pv"]}</td>'
            f'<td class="num">{d["scan"]}</td>'
            f'<td class="num muted">{d["search"]}</td></tr>'
        )

    if info["storage"] == "upstash":
        storage_html = '<span class="ok">● 영구 저장 연결됨</span> <span class="muted">Upstash Redis (무료 플랜) · 90일 보관</span>'
    elif info["storage"] == "memory":
        storage_html = (
            '<span class="warn">● 임시 메모리 집계</span> '
            '<span class="muted">저장소에 연결하지 못했습니다 — 서버가 재시작되면 숫자가 초기화됩니다. '
            f'({info["error"] or "unknown"})</span>'
        )
    else:
        storage_html = '<span class="warn">● 저장소 미설정</span>'

    return """<!doctype html>
<html lang="ko" class="__THEME__">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover">
<meta name="robots" content="noindex,nofollow">
<title>방문자 통계 | 급등주 지뢰 3초 판독기</title>
<link rel="icon" href="data:image/svg+xml,<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 100 100'><text y='.9em' font-size='90'>💣</text></svg>">
<style>
  :root{
    --bg:#0b0e14;--card:#141923;--card2:#1b2230;--border:#263042;--text:#eef2f7;
    --muted:#8b98ad;--accent:#3b82f6;--clean:#10b981;--caution:#f59e0b;--danger:#ef4444;
  }
  @media (prefers-color-scheme: light){
    :root{--bg:#f4f6fa;--card:#fff;--card2:#f8fafc;--border:#e2e8f0;--text:#0f172a;
      --muted:#64748b;--accent:#2563eb;--clean:#059669;--caution:#b45309;--danger:#dc2626;}
  }
  *{box-sizing:border-box}
  body{margin:0;background:var(--bg);color:var(--text);
    font-family:Pretendard,-apple-system,BlinkMacSystemFont,"Apple SD Gothic Neo",system-ui,sans-serif;
    line-height:1.5;padding:18px 16px calc(28px + env(safe-area-inset-bottom));-webkit-text-size-adjust:100%}
  .wrap{max-width:760px;margin:0 auto}
  .brand{font-size:12px;color:var(--accent);font-weight:700;letter-spacing:.04em}
  h1{margin:4px 0 4px;font-size:22px;font-weight:800;letter-spacing:-.01em}
  .sub{font-size:12.5px;color:var(--muted);margin:0 0 16px}
  .stats{display:grid;grid-template-columns:repeat(auto-fit,minmax(140px,1fr));gap:10px;margin-bottom:14px}
  .stat{background:var(--card);border:1px solid var(--border);border-radius:16px;padding:14px 16px}
  .stat-label{font-size:12px;color:var(--muted);font-weight:600}
  .stat-value{font-size:30px;font-weight:800;letter-spacing:-.02em;margin-top:2px}
  .unit{font-size:13px;font-weight:600;color:var(--muted);margin-left:3px}
  .hint{font-size:11px;color:var(--muted);margin-top:2px}
  .card{background:var(--card);border:1px solid var(--border);border-radius:16px;padding:14px 16px;margin-bottom:12px}
  .card h2{margin:0 0 10px;font-size:14px;font-weight:700}
  table{width:100%;border-collapse:collapse;font-size:13px}
  th{font-size:11px;color:var(--muted);font-weight:600;text-align:right;padding:4px 6px;border-bottom:1px solid var(--border)}
  th:first-child{text-align:left}
  td{padding:7px 6px;border-bottom:1px solid var(--border);text-align:right;font-variant-numeric:tabular-nums}
  td.date{text-align:left;white-space:nowrap;color:var(--text)}
  td.num{font-weight:700}
  td.muted{color:var(--muted);font-weight:500}
  td.bar-cell{width:26%;padding-left:2px;padding-right:8px}
  .bar{display:block;height:7px;border-radius:99px;background:linear-gradient(90deg,var(--accent),#60a5fa);min-width:2px}
  tr.today td{background:rgba(59,130,246,.07)}
  tr:last-child td{border-bottom:0}
  .badge{font-size:10px;font-weight:700;color:#fff;background:var(--accent);border-radius:99px;padding:1px 6px;margin-left:2px;vertical-align:1px}
  .foot{font-size:11.5px;color:var(--muted);line-height:1.7}
  .foot a{color:var(--accent);text-decoration:none}
  .ok{color:var(--clean);font-weight:700}
  .warn{color:var(--caution);font-weight:700}
  .muted{color:var(--muted)}
  .refresh{display:inline-block;margin-left:8px;font-size:12px;color:var(--accent);text-decoration:none;font-weight:700}
  @media (max-width:520px){
    body{padding:14px 12px calc(24px + env(safe-area-inset-bottom))}
    h1{font-size:20px}
    .stat{padding:12px 13px}
    .stat-value{font-size:26px}
    table{font-size:12px}
    th:nth-child(6),td:nth-child(6){display:none}
    td.bar-cell{width:18%}
    .card{padding:12px 12px}
  }
  html.theme-dark{color-scheme:dark;--bg:#0b0e14;--card:#141923;--card2:#1b2230;--border:#263042;
    --text:#eef2f7;--muted:#8b98ad;--accent:#3b82f6;--clean:#10b981;--caution:#f59e0b;--danger:#ef4444}
  html.theme-light{color-scheme:light;--bg:#f4f6fa;--card:#fff;--card2:#f8fafc;--border:#e2e8f0;
    --text:#0f172a;--muted:#64748b;--accent:#2563eb;--clean:#059669;--caution:#b45309;--danger:#dc2626}
</style>
</head>
<body>
<div class="wrap">
  <div class="brand">세력주돌려차기</div>
  <h1>📊 방문자 통계 <a class="refresh" href="/stats">새로고침</a></h1>
  <p class="sub">한국 시간(Asia/Seoul) 기준 · 매일 00:00에 새 날짜로 집계 · 봇/헬스체크 제외</p>
  <div class="stats">__CARDS__</div>
  <div class="card">
    <h2>최근 __DAYS__일 추이</h2>
    <table>
      <thead><tr><th>날짜</th><th>방문자</th><th></th><th>조회수</th><th>판독</th><th>검색</th></tr></thead>
      <tbody>__ROWS__</tbody>
    </table>
  </div>
  <div class="foot">
    누적 방문자(중복 제거): <b>__ALL_UV__명</b><br>
    저장소: __STORAGE__<br>
    갱신: __GENERATED_AT__ KST · 기준 페이지 <a href="/">지뢰 판독기</a><br>
    ※ 이 페이지 조회는 방문 통계에 포함되지 않습니다.
  </div>
</div>
</body>
</html>""".replace("__CARDS__", cards).replace("__ROWS__", "".join(table_rows)).replace(
        "__DAYS__", str(len(info["days"]))
    ).replace("__ALL_UV__", str(info["all_uv"])).replace(
        "__STORAGE__", storage_html
    ).replace(
        "__GENERATED_AT__", info["generated_at"]
    ).replace("__THEME__", theme)


@app.get("/stats")
@app.get("/api/stats")
def stats_page():
    fmt = (request.args.get("fmt") or "").strip().lower()
    info = _stats_snapshot(days=14)
    if fmt == "json":
        return jsonify(info)
    theme = (request.args.get("theme") or "").strip().lower()
    theme = "theme-" + theme if theme in ("dark", "light") else ""
    return Response(_render_stats(info, theme=theme), mimetype="text/html")


@app.route("/track", methods=["GET", "POST"])
@app.route("/api/track", methods=["GET", "POST"])
def track_view():
    vid = _visitor_id()
    _record("view", vid)
    if (request.args.get("fmt") or "").strip().lower() == "json":
        resp = jsonify(ok=True, vid=vid)
    else:
        resp = Response(_PIXEL_GIF, mimetype="image/gif")
    if (request.cookies.get("mvd_vid") or "") != vid:
        resp.set_cookie(
            "mvd_vid", vid, max_age=2 * 365 * 24 * 3600, httponly=True, samesite="Lax"
        )
    return resp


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