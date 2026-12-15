#!/usr/bin/env python3
"""코스피·코스닥 외국인/기관 수급 대시보드 - 로컬 서버 (파이썬 기본 라이브러리만 사용, 무료)

데이터 출처
  - 시장 전체 투자자별 순매수(장중 실시간): 네이버 증권 모바일
  - 종목별 투자자 순매수(일별 확정치):      네이버 증권 모바일
  - 상장 종목 목록:                          한국거래소 KIND

실행:  python3 server.py   →  브라우저에서 http://localhost:8765
"""
import json
import os
import re
import threading
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from html import unescape
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

PORT = int(os.environ.get("PORT", "8765"))
BASE = os.path.dirname(os.path.abspath(__file__))
DATA = os.path.join(BASE, "data")
os.makedirs(DATA, exist_ok=True)
KST = timezone(timedelta(hours=9))
UA = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 Chrome/120 Safari/537.36"
MARKETS = ("KOSPI", "KOSDAQ")
LIVE_POLL_SEC = 30          # 시장 수급 갱신 간격 (장중 기록은 1분에 1건)
SCAN_CHECK_SEC = 30 * 60    # 새 거래일 확정 데이터 확인 간격
SCAN_WORKERS = 6
HISTORY_DAYS = 20

lock = threading.Lock()
state = {"scan": None, "scan_progress": None, "live": {}, "live_at": None}


def now():
    return datetime.now(KST)


def fetch(url, encoding="utf-8", timeout=8):
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Referer": "https://m.stock.naver.com/"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read().decode(encoding, errors="replace")


def fetch_json(url):
    return json.loads(fetch(url))


def num(s):
    if s is None:
        return 0.0
    s = str(s).replace(",", "").replace("%", "").strip()
    try:
        return float(s)
    except ValueError:
        return 0.0


def load_json(path, default):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return default


def save_json(path, obj):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False)
    os.replace(tmp, path)


# ---------------------------------------------------------------- 시장 전체 (실시간)
def poll_live():
    out = {}
    for m in MARKETS:
        t = fetch_json(f"https://m.stock.naver.com/api/index/{m}/trend")
        b = fetch_json(f"https://m.stock.naver.com/api/index/{m}/basic")
        out[m] = {
            "bizdate": t.get("bizdate"),
            "individual": num(t.get("personalValue")),
            "foreign": num(t.get("foreignValue")),
            "institution": num(t.get("institutionalValue")),
            "index": num(b.get("closePrice")),
            "change": abs(num(b.get("compareToPreviousClosePrice"))) *(-1 if (b.get("compareToPreviousPrice") or {}).get("code") in ("4", "5") else 1),
            "rate": num(b.get("fluctuationsRatio")),
            "status": b.get("marketStatus"),
            "tradedAt": b.get("localTradedAt"),
        }
    with lock:
        state["live"] = out
        state["live_at"] = now().isoformat(timespec="seconds")
    # 장중 스냅샷 기록 (그날 흐름 차트용)
    n = now()
    # 휴장일이나 네이버가 아직 날짜를 넘기지 않았을 때는 전 거래일 값이 오므로 기록하지 않는다
    bizdate = out["KOSPI"]["bizdate"]
    if bizdate == n.strftime("%Y%m%d") and (8, 55) <= (n.hour, n.minute) <= (15, 45):
        path = os.path.join(DATA, f"intraday_{bizdate}.json")
        snaps = load_json(path, [])
        snap = {"t": n.strftime("%H:%M")}
        for m in MARKETS:
            snap[m] = [out[m]["individual"], out[m]["foreign"], out[m]["institution"]]
        if not snaps or snaps[-1]["t"] != snap["t"]:
            snaps.append(snap)
            save_json(path, snaps)
    return out


def seed_intraday():
    """재시작으로 오늘 장중 기록이 사라졌을 때 GitHub Pages 저장본으로 되살린다 (오늘 것만)."""
    url, today = os.environ.get("SEED_URL"), now().strftime("%Y%m%d")
    path = os.path.join(DATA, f"intraday_{today}.json")
    if not url or os.path.exists(path):
        return
    try:
        d = fetch_json(f"{url.rstrip('/')}/data/intraday.json?t={int(time.time())}")
        if d.get("date") == today and d.get("snaps"):
            save_json(path, d["snaps"])
            print(f"[live] 오늘 장중 기록 {len(d['snaps'])}건 복원")
    except Exception as e:
        print("[live] 장중 기록 복원 실패:", e)


def live_loop():
    while True:
        try:
            poll_live()
        except Exception as e:
            print("[live] 오류:", e)
        time.sleep(LIVE_POLL_SEC)


# ---------------------------------------------------------------- 종목별 (일별 확정치)
def load_listing():
    """KIND 상장법인목록에서 시장별 종목코드/이름.

    KIND는 해외 서버(GitHub Actions 등) 접속을 막으므로, 실패하면 저장소에 함께 둔
    stocks.json 을 쓴다. 이 컴퓨터에서 실행할 때마다 stocks.json 이 최신으로 갱신된다.
    """
    cache = os.path.join(DATA, "listing.json")
    bundled = os.path.join(BASE, "stocks.json")
    c = load_json(cache, None)
    if c and c.get("date") == now().strftime("%Y%m%d"):
        return c["items"]
    items = []
    try:
        for m, mt in (("KOSPI", "stockMkt"), ("KOSDAQ", "kosdaqMkt")):
            html = fetch(f"https://kind.krx.co.kr/corpgeneral/corpList.do?method=download&marketType={mt}", "euc-kr", 30)
            for row in re.findall(r"<tr>(.*?)</tr>", html, re.S):
                tds = [unescape(re.sub(r"<[^>]+>", "", x)).strip() for x in re.findall(r"<td[^>]*>(.*?)</td>", row, re.S)]
                if len(tds) >= 3 and re.fullmatch(r"[0-9A-Z]{6}", tds[2]):
                    name = tds[0]
                    if "스팩" in name:
                        continue
                    items.append({"code": tds[2], "name": name, "market": m})
    except Exception as e:
        print("[listing] KIND 접속 실패 → 저장된 종목 목록 사용:", e)
        items = []
    if items:
        listing = {"date": now().strftime("%Y%m%d"), "items": items}
        save_json(cache, listing)
        save_json(bundled, listing)
        return items
    if c:
        return c["items"]
    return load_json(bundled, {"items": []})["items"]


def fetch_stock(item):
    for attempt in range(3):
        try:
            rows = fetch_json(f"https://m.stock.naver.com/api/stock/{item['code']}/trend?pageSize={HISTORY_DAYS}&page=1")
            hist = []
            for r in rows:
                hist.append([
                    r.get("bizdate"),
                    num(r.get("foreignerPureBuyQuant")),
                    num(r.get("organPureBuyQuant")),
                    num(r.get("individualPureBuyQuant")),
                    num(r.get("closePrice")),
                    num(r.get("accumulatedTradingVolume")),
                    num(r.get("foreignerHoldRatio")),
                ])
            return {**item, "h": hist}
        except Exception:
            time.sleep(1 + attempt)
    return None


def latest_bizdate():
    rows = fetch_json("https://m.stock.naver.com/api/stock/005930/trend?pageSize=1&page=1")
    return rows[0]["bizdate"] if rows else None


def run_scan():
    items = load_listing()
    total = len(items)
    print(f"[scan] {total}개 종목 수급 수집 시작")
    results, done = [], 0
    with ThreadPoolExecutor(SCAN_WORKERS) as ex:
        for r in ex.map(fetch_stock, items):
            done += 1
            if r and r["h"]:
                results.append(r)
            if done % 100 == 0 or done == total:
                with lock:
                    state["scan_progress"] = {"done": done, "total": total}
    bizdate = max((r["h"][0][0] for r in results), default=None)
    scan = {"bizdate": bizdate, "at": now().isoformat(timespec="seconds"), "stocks": results}
    save_json(os.path.join(DATA, "scan.json"), scan)
    with lock:
        state["scan"] = scan
        state["scan_progress"] = None
    print(f"[scan] 완료: {len(results)}개, 기준일 {bizdate}")


def seed_scan():
    """클라우드에서 서버가 새로 켜졌을 때: GitHub Pages에 저장된 수집본으로 바로 순위를 보여준다.
    (최신 기준일이 아니면 scan_loop 가 곧바로 다시 수집)"""
    url = os.environ.get("SEED_URL")
    if not url:
        return None
    try:
        import gzip
        req = urllib.request.Request(url.rstrip("/") + "/data/scan.json.gz", headers={"User-Agent": UA})
        with urllib.request.urlopen(req, timeout=30) as r:
            raw = r.read()
        if raw[:2] == b"\x1f\x8b":
            raw = gzip.decompress(raw)
        scan = json.loads(raw.decode("utf-8"))
        print(f"[scan] 저장본 불러옴: 기준일 {scan.get('bizdate')}")
        return scan
    except Exception as e:
        print("[scan] 저장본 없음:", e)
        return None


def scan_loop():
    with lock:
        state["scan"] = load_json(os.path.join(DATA, "scan.json"), None) or seed_scan()
    while True:
        try:
            cur = state["scan"]["bizdate"] if state["scan"] else None
            if latest_bizdate() != cur:
                run_scan()
        except Exception as e:
            print("[scan] 오류:", e)
            with lock:
                state["scan_progress"] = None
        time.sleep(SCAN_CHECK_SEC)


# ---------------------------------------------------------------- 집계
def build_ranking(market, days, top):
    scan = state["scan"]
    if not scan:
        return None
    rows = []
    daily = {}  # 시장 전체 일별 순매수(억원, 종목 합산 추정치)
    for s in scan["stocks"]:
        if s["market"] != market:
            continue
        h = s["h"]
        for d in h:
            agg = daily.setdefault(d[0], [0.0, 0.0, 0.0])
            agg[0] += d[1] * d[4] / 1e8
            agg[1] += d[2] * d[4] / 1e8
            agg[2] += d[3] * d[4] / 1e8
        hh = h[:days]
        if not hh:
            continue
        f_amt = sum(d[1] * d[4] for d in hh) / 1e8
        o_amt = sum(d[2] * d[4] for d in hh) / 1e8
        close = h[0][4]
        prev = h[1][4] if len(h) > 1 else close   # 전일 대비 등락 (기간과 무관)
        # 연속 순매수 일수
        def streak(idx):
            n = 0
            sign = 1 if h[0][idx] > 0 else -1 if h[0][idx] < 0 else 0
            if sign == 0:
                return 0
            for d in h:
                if (d[idx] > 0 and sign > 0) or (d[idx] < 0 and sign < 0):
                    n += 1
                else:
                    break
            return n * sign
        rows.append({
            "code": s["code"], "name": s["name"], "close": close,
            "rate": round((close / prev - 1) * 100, 2) if prev else 0,
            "foreign": round(f_amt, 1), "institution": round(o_amt, 1),
            "foreignQty": sum(d[1] for d in hh), "institutionQty": sum(d[2] for d in hh),
            "fStreak": streak(1), "oStreak": streak(2), "holdRatio": h[0][6],
        })

    def pick(key, rev):
        return sorted(rows, key=lambda r: r[key], reverse=rev)[:top]

    both = [r for r in rows if r["foreign"] > 0 and r["institution"] > 0]
    both.sort(key=lambda r: r["foreign"] + r["institution"], reverse=True)
    both_sell = [r for r in rows if r["foreign"] < 0 and r["institution"] < 0]
    both_sell.sort(key=lambda r: r["foreign"] + r["institution"])
    hist = [{"date": k, "foreign": round(v[0]), "institution": round(v[1]), "individual": round(v[2])}
            for k, v in sorted(daily.items())]
    return {
        "bizdate": scan["bizdate"], "at": scan["at"], "market": market, "days": days,
        "foreignBuy": pick("foreign", True), "foreignSell": pick("foreign", False),
        "institutionBuy": pick("institution", True), "institutionSell": pick("institution", False),
        "bothBuy": both[:top], "bothSell": both_sell[:top], "history": hist,
    }


# ---------------------------------------------------------------- 종목 현재가 (실시간)
PRICE_TTL = 20
price_cache = {}   # code -> (가져온 시각, {...})
CODE_RE = re.compile(r"^[0-9A-Z]{6}$")


def fetch_prices(codes):
    """네이버 실시간 시세를 100종목씩 묶어 조회. 20초 동안은 캐시 사용."""
    t = time.time()
    need = [c for c in codes if c not in price_cache or t - price_cache[c][0] > PRICE_TTL]
    for i in range(0, len(need), 100):
        chunk = need[i:i + 100]
        try:
            d = fetch_json("https://polling.finance.naver.com/api/realtime/domestic/stock/" + ",".join(chunk))
        except Exception as e:
            print("[prices] 조회 실패:", e)
            continue
        for x in d.get("datas", []):
            code = x.get("itemCode")
            if not code:
                continue
            sign = -1 if str((x.get("compareToPreviousPrice") or {}).get("code")) in ("4", "5") else 1
            price_cache[code] = (t, {
                "price": num(x.get("closePrice")),
                "change": sign * abs(num(x.get("compareToPreviousClosePrice"))),
                "rate": sign * abs(num(x.get("fluctuationsRatio"))),
                "status": x.get("marketStatus"),
                "at": x.get("localTradedAt"),
            })
    return {c: price_cache[c][1] for c in codes if c in price_cache}


# ---------------------------------------------------------------- HTTP
class Handler(SimpleHTTPRequestHandler):
    def __init__(self, *a, **k):
        super().__init__(*a, directory=os.path.join(BASE, "web"), **k)

    def log_message(self, *a):
        pass

    def send_json(self, obj, code=200):
        body = json.dumps(obj, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Access-Control-Allow-Origin", "*")  # 공개 시세 데이터 (읽기 전용)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        u = urlparse(self.path)
        q = {k: v[0] for k, v in parse_qs(u.query).items()}
        try:
            if u.path in ("/healthz", "/api/health"):
                return self.send_json({"ok": True, "scan": (state["scan"] or {}).get("bizdate"), "live": state["live_at"]})
            if u.path == "/api/live":
                if not state["live"]:
                    poll_live()
                with lock:
                    return self.send_json({"at": state["live_at"], "markets": state["live"], "scanProgress": state["scan_progress"]})
            if u.path == "/api/intraday":
                bizdate = q.get("date") or (state["live"].get("KOSPI", {}).get("bizdate")) or now().strftime("%Y%m%d")
                return self.send_json({"date": bizdate, "snaps": load_json(os.path.join(DATA, f"intraday_{bizdate}.json"), [])})
            if u.path == "/api/ranking":
                market = q.get("market", "KOSPI").upper()
                days = max(1, min(HISTORY_DAYS, int(q.get("days", "1"))))
                top = max(5, min(100, int(q.get("top", "20"))))
                r = build_ranking(market, days, top)
                if r is None:
                    return self.send_json({"loading": True, "progress": state["scan_progress"]}, 202)
                return self.send_json(r)
            if u.path == "/api/prices":
                codes = [c for c in q.get("codes", "").upper().split(",") if CODE_RE.match(c)][:300]
                return self.send_json({"at": now().isoformat(timespec="seconds"), "prices": fetch_prices(list(dict.fromkeys(codes)))})
            if u.path == "/api/rescan":
                if self.client_address[0] != "127.0.0.1":
                    return self.send_json({"error": "이 컴퓨터에서만 실행할 수 있습니다"}, 403)
                threading.Thread(target=run_scan, daemon=True).start()
                return self.send_json({"ok": True})
        except Exception as e:
            return self.send_json({"error": str(e)}, 500)
        return super().do_GET()


def lan_ip():
    """같은 와이파이의 휴대폰이 접속할 이 컴퓨터의 내부 IP."""
    import socket
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("10.255.255.255", 1))
        ip = s.getsockname()[0]
        s.close()
        return ip
    except Exception:
        return None


def main():
    seed_intraday()
    threading.Thread(target=live_loop, daemon=True).start()
    threading.Thread(target=scan_loop, daemon=True).start()
    import telegram_bot
    telegram_bot.start_from_env(poll_live, now)
    # HOST=127.0.0.1 로 실행하면 이 컴퓨터에서만 볼 수 있습니다.
    host = os.environ.get("HOST", "0.0.0.0")
    srv = ThreadingHTTPServer((host, PORT), Handler)
    print(f"수급 대시보드 실행 중   (종료: Ctrl+C)")
    print(f"  이 컴퓨터:  http://localhost:{PORT}")
    ip = lan_ip()
    if host != "127.0.0.1" and ip:
        print(f"  휴대폰(같은 와이파이):  http://{ip}:{PORT}")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
