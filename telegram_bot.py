"""텔레그램 알림: 평일 장중 5분마다 코스피 외국인·기관·개인 순매수 요약을 보낸다.

환경변수 (Render 대시보드 → Environment 에서 설정)
  TELEGRAM_BOT_TOKEN  @BotFather 에게 받은 봇 토큰 (없으면 이 기능은 꺼짐)
  TELEGRAM_CHAT_ID    알림 받을 채팅 id (여러 개면 쉼표로). 봇에게 /start 를 보내면 알려줌

봇 명령
  /start  내 채팅 id 확인 (+ TELEGRAM_CHAT_ID 가 비어 있으면 임시로 알림 등록)
  종목명 또는 종목코드  그 종목의 현재가와 외국인·기관·개인 수급 (예: 삼성전자, 005930)
                        그룹 채팅에서는 /s 삼성전자 처럼 보낸다
  /now    지금 요약 바로 받기 (비트코인 시세 포함)
  /btc    비트코인 시세만 받기
  /stop   임시 등록 해제

비트코인 시세: 업비트(원화) 공개 시세 + 바이낸스(달러) 공개 시세, 키 필요 없음
종목 조회: 네이버 증권. 현재가는 실시간, 종목별 수급은 장 마감 뒤 확정되는 일별 수치
"""
import difflib
import html
import json
import os
import re
import threading
import time
import unicodedata
import urllib.parse
import urllib.request

API = os.environ.get("TELEGRAM_API", "https://api.telegram.org").rstrip("/")
UPBIT = os.environ.get("UPBIT_API", "https://api.upbit.com").rstrip("/")
BINANCE = os.environ.get("BINANCE_API", "https://api.binance.com").rstrip("/")
NAVER = os.environ.get("NAVER_API", "https://m.stock.naver.com").rstrip("/")
NAVER_POLL = os.environ.get("NAVER_POLL_API", "https://polling.finance.naver.com").rstrip("/")
INTERVAL_MIN = 5


def _get_json(url, timeout=6):
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0", "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode())


def btc_text():
    """비트코인 실시간 시세 한 줄. 실패하면 None (요약 전송은 계속)."""
    parts = []
    try:
        u = _get_json(f"{UPBIT}/v1/ticker?markets=KRW-BTC")[0]
        rate = u["signed_change_rate"] * 100
        arrow = "▲" if rate > 0 else "▼" if rate < 0 else "-"
        parts.append(f"<b>{u['trade_price']:,.0f}</b>원  {arrow}{abs(rate):.2f}%")
    except Exception as e:
        print("[telegram] 업비트 시세 실패:", e)
    try:
        b = _get_json(f"{BINANCE}/api/v3/ticker/24hr?symbol=BTCUSDT")
        parts.append(f"${float(b['lastPrice']):,.0f} ({float(b['priceChangePercent']):+.2f}%, 24h)")
    except Exception as e:
        print("[telegram] 바이낸스 시세 실패:", e)
    if not parts:
        return None
    return "₿ 비트코인 " + "  ·  ".join(parts)


def _num(x):
    try:
        return float(str(x).replace(",", "").replace("%", ""))
    except ValueError:
        return 0.0


# 네이버 검색이 못 찾거나 엉뚱한 종목을 주는 이름: 줄임말, 옛 회사 이름, 한글 표기
ALIASES = {
    "005380": "현대자동차 현차 현대자동차그룹",
    "000270": "기아자동차 기아차",
    "005930": "삼전 삼성전자주식회사",
    "000660": "하닉 하이닉스 하이닉스반도체",
    "373220": "엘지엔솔 LG엔솔 엔솔",
    "207940": "삼바 삼성바이오",
    "006400": "삼성에스디아이",
    "105560": "케이비금융 KB금융지주 케이비금융지주",
    "015760": "한국전력공사 한전",
    "033780": "케이티앤지 담배인삼공사",
    "010950": "에쓰오일 에스오일 SOIL",
    "036570": "엔씨소프트 엔씨 NC소프트",
    "329180": "현대중공업 에이치디현대중공업 현중 현대미포 현대미포조선 미포조선",
    "042660": "대우조선해양 대우조선 한화해양",
    "047810": "한국항공우주산업 카이 KAI",
    "012450": "한화에어로 한에어로 한화테크윈",
    "034020": "두산중공업 두빌 두에빌 두산에너빌",
    "383220": "에프앤에프 FNF",
    "005830": "디비손해보험 디비손보 DB손보 동부화재",
    "003670": "포스코케미칼 포스코케미컬 포퓨엠",
    "047050": "포스코대우 대우인터내셔널",
    "035420": "네이버",
    "035720": "다음카카오",
    "010130": "고려아연",
    "009540": "한국조선해양 현대조선해양",
    "267250": "현대중공업지주 에이치디현대",
    "267270": "두산인프라코어 현대두산인프라코어 현대건설기계",
    "068270": "셀트리온헬스케어",
    "006800": "미래에셋대우 대우증권",
    "086790": "하나금융 하나은행",
    "055550": "신한은행 신한금융",
    "316140": "우리은행 우리금융",
    "035900": "제이와이피 JYP엔터 JYP엔터테인먼트",
    "041510": "에스엠엔터 SM엔터 에스엠엔터테인먼트 SM엔터테인먼트",
    "122870": "와이지엔터 YG엔터 와이지엔터테인먼트",
    "352820": "빅히트 방탄 하이브엔터",
    "028260": "제일모직",
    "018260": "삼성SDS",
    "066570": "엘지전자",
    "064350": "현대로템 로템",
    "079550": "넥스원 LIG넥스원 엘아이지넥스원",
}


def _norm(x):
    """비교용 이름: 공백·기호·회사 표기를 빼고 대문자로."""
    x = re.sub(r"주식회사|\(주\)|㈜", "", str(x)).upper()
    x = re.sub(r"우선주$", "우", re.sub(r"[\s·.,'\"()\-]", "", x))
    return x


ALIAS_CODE = {_norm(nm): code for code, names in ALIASES.items() for nm in names.split()}
_listing = None


def _local_stocks():
    """저장소에 함께 둔 상장 종목 목록 [{code, name(거래소 정식 이름), market}]."""
    global _listing
    if _listing is None:
        try:
            with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "stocks.json"), encoding="utf-8") as f:
                _listing = json.load(f)["items"]
        except Exception as e:
            print("[telegram] 종목 목록 읽기 실패:", e)
            _listing = []
    return _listing


def _by_code(code):
    for x in _local_stocks():
        if x["code"] == code:
            return {"code": code, "name": x["name"], "typeName": "코스피" if x["market"] == "KOSPI" else "코스닥"}
    return {"code": code, "name": code, "typeName": ""}


def _naver_search(query):
    q = urllib.parse.urlencode({"query": query, "target": "stock"})
    items = _get_json(f"{NAVER}/front-api/search/autoComplete?{q}")["result"]["items"]
    kr = [x for x in items if x.get("nationCode") == "KOR" and x.get("category") == "stock"]
    return kr, bool(items) and not kr


def _similar(key, limit=5):
    """오타 대비: 자모 단위로 비슷한 이름 순 [(비슷한 정도, 코드)]."""
    jamo = unicodedata.normalize("NFD", key)
    m = difflib.SequenceMatcher(None, autojunk=False)
    m.set_seq2(jamo)
    best = {}
    names = [(_norm(x["name"]), x["code"]) for x in _local_stocks()] + list(ALIAS_CODE.items())
    for nm, code in names:
        m.set_seq1(unicodedata.normalize("NFD", nm))
        if m.real_quick_ratio() > 0.6 and m.quick_ratio() > 0.6:
            r = m.ratio()
            if r > max(0.6, best.get(code, 0)):
                best[code] = r
    return sorted(((r, c) for c, r in best.items()), reverse=True)[:limit]


def find_stock(query):
    """종목명·코드 검색 → (후보 목록, 상태). 후보의 맨 앞이 답할 종목.

    상태: "ok" 찾음 / "guess" 비슷한 이름으로 추정 / "suggest" 확신이 없어 후보만 / "overseas" 해외 종목 / "none"
    순서: 별칭 → 거래소 정식 이름 → 네이버 검색 → 정식 이름의 일부 → 오타 추정
    """
    key = _norm(query)
    if not key:
        return [], "none"
    if key in ALIAS_CODE:
        return [_by_code(ALIAS_CODE[key])], "ok"
    local = [(_norm(x["name"]), x["code"]) for x in _local_stocks()]
    same = [c for nm, c in local if key in (nm, c)]
    if same:
        return [_by_code(same[0])], "ok"
    kr, overseas, err = [], False, None
    for q in dict.fromkeys((query, key)):       # 입력 그대로, 그다음 회사 표기·기호를 뺀 이름
        try:
            kr, overseas = _naver_search(q)
        except Exception as e:                  # 네이버가 안 되더라도 저장된 목록으로 찾아본다
            err = e
        if kr:
            kr.sort(key=lambda x: key not in (_norm(x["name"]), x["code"].upper()))
            return kr, "ok"
    if overseas:
        return [], "overseas"
    if len(key) >= 2:
        part = sorted((len(nm), nm, c) for nm, c in local if key in nm)
        if part:
            return [_by_code(c) for _, _, c in part[:5]], "ok"
    if len(key) >= 3:
        near = _similar(key)
        if near:
            sure = near[0][0] >= 0.85 and (len(near) == 1 or near[0][0] - near[1][0] >= 0.03)
            return [_by_code(c) for _, c in near], "guess" if sure else "suggest"
    if err:
        raise err
    return [], "none"


def _price_lines(x, today):
    """실시간 시세 → 현재가 줄들."""
    def quote(d, key):
        # 등락 방향은 부호가 아니라 코드로 온다 (4 하한가, 5 하락)
        down = str((d.get("compareToPreviousPrice") or {}).get("code")) in ("4", "5")
        chg, rate = abs(_num(d.get("compareToPreviousClosePrice"))), abs(_num(d.get("fluctuationsRatio")))
        arrow = "-" if not chg else "▼" if down else "▲"
        return f"<b>{_num(d.get(key)):,.0f}</b>원  {arrow}{chg:,.0f} ({'-' if down and rate else '+' if rate else ''}{rate:.2f}%)"

    at = x.get("localTradedAt") or ""
    when = f"{at[5:7]}/{at[8:10]} {at[11:16]}" if len(at) >= 16 else ""
    if x.get("marketStatus") == "OPEN":
        out = [f"현재가 {quote(x, 'closePrice')}", f"<i>{when} 실시간</i>"]
    else:
        out = [f"종가 {quote(x, 'closePrice')}", f"<i>{at[5:7]}/{at[8:10]} 정규장 마감</i>"]
        o = x.get("overMarketPriceInfo") or {}
        if o.get("overMarketStatus") == "OPEN" and _num(o.get("overPrice")):
            out.insert(0, f"시간외(NXT) {quote(o, 'overPrice')}")
    if (x.get("tradeStopType") or {}).get("name") not in (None, "TRADING"):
        out.append("⚠️ 거래정지 상태")
    if at[:10] == today and _num(x.get("accumulatedTradingVolume")):
        out.append(f"거래량 {x['accumulatedTradingVolume']}주 · 거래대금 {x.get('accumulatedTradingValue', '-')}")
    return out


def _flow_lines(rows, today):
    """일별 확정 수급 → 최근 거래일 / 5거래일 합계 / 연속 일수. 금액은 순매수 수량 × 종가 추정."""
    who = (("🌏 외국인", "foreignerPureBuyQuant"), ("🏦 기관　", "organPureBuyQuant"), ("👤 개인　", "individualPureBuyQuant"))
    if not rows:
        return ["수급 정보가 없습니다."]

    def won(rs, key):
        v = sum(_num(r.get(key)) * _num(r.get("closePrice")) for r in rs) / 1e8
        return f"{v:+,.0f}" if abs(v) >= 10 else f"{v:+,.1f}" if round(v, 1) else "0"

    def streak(key):
        first = _num(rows[0].get(key))
        n = 0
        for r in rows:
            if _num(r.get(key)) * first <= 0:
                break
            n += 1
        if n < 2:
            return ""
        more = "+" if n == len(rows) else ""
        return f"  <i>{n}{more}일 연속 {'매수' if first > 0 else '매도'}</i>"

    day = rows[0]["bizdate"]
    five = rows[:5]
    out = [f"<b>{day[4:6]}/{day[6:]} 하루 순매수</b> (확정)"]
    out += [f"{nm} <b>{won(rows[:1], k)}</b>억{streak(k)}" for nm, k in who]
    out += ["", f"<b>최근 {len(five)}거래일 합계</b>"]
    out += [f"{nm} <b>{won(five, k)}</b>억" for nm, k in who]
    out.append("")
    if rows[0].get("foreignerHoldRatio"):
        out.append(f"외국인 보유 비중 {rows[0]['foreignerHoldRatio']}")
    out.append("<i>금액은 순매수 수량×종가 추정" + ("" if day == today else ". 오늘 종목별 수급은 장 마감 후 저녁에 확정") + "</i>")
    return out


def stock_text(query, now):
    """종목명/코드 → 현재가 + 수급 메시지."""
    try:
        found, how = find_stock(query)
    except Exception as e:
        print("[telegram] 종목 검색 실패:", e)
        return "종목을 검색하지 못했어요. 잠시 후 다시 시도해 주세요."
    q = html.escape(query)
    if how == "overseas":
        return f"'{q}'은(는) 해외 종목이라 수급을 볼 수 없어요. 국내 종목만 조회할 수 있습니다."
    if how == "none":
        return f"'{q}' 종목을 찾지 못했어요. 종목명이나 6자리 코드로 보내 주세요.\n예: 삼성전자, 005930"
    if how == "suggest":
        return (f"'{q}' 종목을 찾지 못했어요. 혹시 이 중에 있나요?\n"
                + "\n".join(f"· {html.escape(o['name'])} (<code>{o['code']}</code>)" for o in found))
    s, today = found[0], now.strftime("%Y-%m-%d")
    name, price = s["name"], []
    try:
        x = _get_json(f"{NAVER_POLL}/api/realtime/domestic/stock/{s['code']}")["datas"][0]
        name = x.get("stockName") or name       # 거래소 정식 이름 대신 증권 앱에서 보이는 이름으로
        price = _price_lines(x, today)
    except Exception as e:
        print("[telegram] 종목 시세 실패:", e)
        price = ["현재가를 가져오지 못했어요."]
    lines = [f"🔎 <b>{html.escape(name)}</b>  {s['code']} · {s.get('typeName', '')}"] + price
    if how == "guess":
        lines.insert(0, f"<i>'{q}'와(과) 가장 비슷한 종목입니다</i>")
    lines.append("")
    try:
        rows = _get_json(f"{NAVER}/api/stock/{s['code']}/trend?pageSize=20&page=1")
        lines += _flow_lines(rows, today.replace("-", ""))
    except Exception as e:
        print("[telegram] 종목 수급 실패:", e)
        lines.append("수급 정보를 가져오지 못했어요.")
    exact = _norm(query) in (_norm(s["name"]), s["code"].upper())
    if not exact and len(found) > 1:
        lines += ["", "다른 후보: " + ", ".join(html.escape(o["name"]) for o in found[1:5])]
    return "\n".join(lines)


class TelegramNotifier:
    def __init__(self, token, chat_ids, get_live, now):
        self.base = f"{API}/bot{token}"
        self.fixed = {c.strip() for c in chat_ids.split(",") if c.strip()}
        self.dynamic = set()
        self.get_live = get_live      # () -> {"KOSPI": {...}, ...}  (최신 값으로 새로 조회)
        self.now = now                # () -> KST datetime
        self.prev = None              # 직전에 보낸 수치 (변화량 계산용)
        self.prev_day = None          # 그 수치의 거래일 (날이 바뀌면 비교하지 않음)
        self.last_slot = None
        self.offset = 0

    # ------------------------------------------------------------ Telegram API
    def call(self, method, payload, timeout=40):
        req = urllib.request.Request(
            f"{self.base}/{method}",
            data=json.dumps(payload).encode(),
            headers={"Content-Type": "application/json"},
        )
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read().decode())

    def send(self, chat_id, text):
        try:
            self.call("sendMessage", {"chat_id": chat_id, "text": text, "parse_mode": "HTML",
                                      "disable_web_page_preview": True}, 15)
        except Exception as e:
            print(f"[telegram] 전송 실패 ({chat_id}):", e)

    @property
    def subscribers(self):
        return self.fixed | self.dynamic

    # ------------------------------------------------------------ 메시지
    def summary(self, k, final=False):
        n = self.now()
        day = k.get("bizdate") or n.strftime("%Y%m%d")
        today = day == n.strftime("%Y%m%d")
        prev = self.prev if self.prev_day == day else None   # 어제 수치와는 비교하지 않는다

        def line(label, key):
            v = k[key]
            s = f"{label} <b>{v:+,.0f}</b>억"
            if prev is not None:
                d = v - prev[key]
                s += f"  <i>({d:+,.0f})</i>" if d else "  <i>(변동 없음)</i>"
            return s

        arrow = "▲" if k["change"] > 0 else "▼" if k["change"] < 0 else "-"
        f, o, i = k["foreign"], k["institution"], k["individual"]
        buyers = [nm for nm, v in (("외국인", f), ("기관", o), ("개인", i)) if v > 0]
        sellers = [nm for nm, v in (("외국인", f), ("기관", o), ("개인", i)) if v < 0]
        verdict = f"매수 {'·'.join(buyers) or '없음'} / 매도 {'·'.join(sellers) or '없음'}"
        head = "📊 <b>코스피 장 마감 수급</b>" if final else "📊 <b>코스피 수급</b>"
        msg = (
            f"{head}  {n:%m/%d %H:%M}\n"
            + ("<i>오늘 장 시작부터 지금까지 누적 순매수</i>\n" if today
               else f"<i>아직 오늘 수급이 없어 {day[4:6]}/{day[6:]} 마감 수치입니다</i>\n") +
            f"지수 {k['index']:,.2f}  {arrow}{abs(k['change']):,.2f} ({k['rate']:+.2f}%)\n\n"
            f"{line('🌏 외국인', 'foreign')}\n"
            f"{line('🏦 기관　', 'institution')}\n"
            f"{line('👤 개인　', 'individual')}\n\n"
            f"{verdict}"
        )
        if prev is not None and not final:
            msg += f"\n<i>괄호: {INTERVAL_MIN}분 전 대비</i>"
        coin = btc_text()
        if coin:
            msg += f"\n\n{coin}"
        return msg

    def broadcast(self, final=False):
        if not self.subscribers:
            return
        k = self.get_live()["KOSPI"]
        if k.get("bizdate") != self.now().strftime("%Y%m%d"):
            return                    # 휴장일: 전 거래일 수치를 오늘 것처럼 보내지 않는다
        text = self.summary(k, final)
        for c in self.subscribers:
            self.send(c, text)
        self.prev = {x: k[x] for x in ("foreign", "institution", "individual")}
        self.prev_day = k["bizdate"]

    # ------------------------------------------------------------ 루프
    def schedule_loop(self):
        while True:
            try:
                n = self.now()
                mins = n.hour * 60 + n.minute
                if n.weekday() < 5:
                    if 9 * 60 + 5 <= mins <= 15 * 60 + 30 and n.minute % INTERVAL_MIN == 0:
                        slot = n.strftime("%Y%m%d%H%M")
                        if slot != self.last_slot:
                            self.last_slot = slot
                            self.broadcast()
                    elif mins == 15 * 60 + 40:          # 장 마감(종가 반영) 후 최종 요약
                        slot = n.strftime("%Y%m%d") + "close"
                        if slot != self.last_slot:
                            self.last_slot = slot
                            self.broadcast(final=True)
                            self.prev = None            # 다음 날은 새로 시작
            except Exception as e:
                print("[telegram] 요약 오류:", e)
            time.sleep(15)

    def command_loop(self):
        while True:
            try:
                r = self.call("getUpdates", {"offset": self.offset, "timeout": 30,
                                             "allowed_updates": ["message"]}, 40)
                for u in r.get("result", []):
                    self.offset = u["update_id"] + 1
                    m = u.get("message") or {}
                    chat = str((m.get("chat") or {}).get("id", ""))
                    raw = (m.get("text") or "").strip()
                    text = raw.split("@")[0]
                    cmd, _, arg = raw.partition(" ")
                    if not chat:
                        continue
                    if text == "/start":
                        if chat in self.fixed:
                            self.send(chat, "✅ 이미 알림 대상입니다. 평일 09:05~15:30 5분마다 + 15:40 마감 요약을 보내드려요.\n종목명을 보내면 현재가와 수급을 알려드려요 (예: 삼성전자)\n/now 지금 요약 · /btc 비트코인 시세")
                        elif not self.fixed:
                            self.dynamic.add(chat)
                            self.send(chat, f"✅ 알림을 시작합니다 (임시 등록).\n\n내 채팅 id: <code>{chat}</code>\n서버가 재시작돼도 계속 받으려면 Render의 TELEGRAM_CHAT_ID 에 이 값을 넣어 주세요.\n\n종목명을 보내면 현재가와 수급을 알려드려요 (예: 삼성전자)\n/now 지금 요약 · /btc 비트코인 · /stop 해제")
                        else:
                            self.send(chat, f"내 채팅 id: <code>{chat}</code>\n(이 봇은 등록된 채팅에만 알림을 보냅니다)")
                    elif text == "/now":
                        if chat in self.subscribers:
                            k = self.get_live()["KOSPI"]
                            self.send(chat, self.summary(k))
                    elif text == "/btc":
                        if chat in self.subscribers:
                            self.send(chat, btc_text() or "시세를 가져오지 못했어요. 잠시 후 다시 시도해 주세요.")
                    elif cmd.split("@")[0] == "/s" or (raw and raw[0] != "/" and (m.get("chat") or {}).get("type") == "private"):
                        # 그룹에서는 일반 대화에 끼어들지 않도록 /s 로 시작할 때만 답한다
                        query = " ".join((arg if raw[0] == "/" else raw).split())[:30]
                        if chat in self.subscribers:
                            self.send(chat, stock_text(query, self.now()) if query else "종목명을 함께 보내 주세요. 예: /s 삼성전자")
                    elif text == "/stop":
                        self.dynamic.discard(chat)
                        self.send(chat, "알림을 해제했습니다." if chat not in self.fixed else "TELEGRAM_CHAT_ID 에 등록된 채팅은 Render 설정에서 지워야 해제됩니다.")
            except Exception as e:
                print("[telegram] 명령 수신 오류:", e)
                time.sleep(5)

    def start(self):
        threading.Thread(target=self.schedule_loop, daemon=True).start()
        threading.Thread(target=self.command_loop, daemon=True).start()
        print(f"[telegram] 알림 켜짐 (등록 채팅 {len(self.fixed)}개)")


def start_from_env(get_live, now):
    token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    if not token:
        return None
    t = TelegramNotifier(token, os.environ.get("TELEGRAM_CHAT_ID", ""), get_live, now)
    t.start()
    return t
