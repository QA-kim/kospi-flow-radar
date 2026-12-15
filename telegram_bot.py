"""텔레그램 알림: 평일 장중 5분마다 코스피 외국인·기관·개인 순매수 요약을 보낸다.

환경변수 (Render 대시보드 → Environment 에서 설정)
  TELEGRAM_BOT_TOKEN  @BotFather 에게 받은 봇 토큰 (없으면 이 기능은 꺼짐)
  TELEGRAM_CHAT_ID    알림 받을 채팅 id (여러 개면 쉼표로). 봇에게 /start 를 보내면 알려줌

봇 명령
  /start  내 채팅 id 확인 (+ TELEGRAM_CHAT_ID 가 비어 있으면 임시로 알림 등록)
  /now    지금 요약 바로 받기 (비트코인·BITX 시세 포함)
  /btc    비트코인·BITX 시세만 받기 (/bitx 도 같음)
  /stop   임시 등록 해제

비트코인 시세: 업비트(원화) 공개 시세 + 바이낸스(달러) 공개 시세, 키 필요 없음
BITX(비트코인 2배 ETF) 시세: 네이버 증권 해외주식. 정규장이 아니면 야간·프리·애프터 거래가
"""
import json
import os
import threading
import time
import urllib.request

API = os.environ.get("TELEGRAM_API", "https://api.telegram.org").rstrip("/")
UPBIT = os.environ.get("UPBIT_API", "https://api.upbit.com").rstrip("/")
BINANCE = os.environ.get("BINANCE_API", "https://api.binance.com").rstrip("/")
NAVER_WORLD = os.environ.get("NAVER_WORLD_API", "https://api.stock.naver.com").rstrip("/")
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


US_SESSION = {"OVERNIGHT": "야간거래", "PRE_MARKET": "프리마켓", "AFTER_MARKET": "애프터마켓"}


def bitx_text():
    """BITX(비트코인 2배 레버리지 ETF) 시세 한 줄. 실패하면 None."""
    def quote(x, key):
        rate = float(str(x["fluctuationsRatio"]).replace(",", ""))
        arrow = "▲" if rate > 0 else "▼" if rate < 0 else "-"
        return f"<b>${float(str(x[key]).replace(',', '')):,.2f}</b>  {arrow}{abs(rate):.2f}%"

    try:
        d = _get_json(f"{NAVER_WORLD}/stock/BITX.K/basic")
        if d.get("marketStatus") == "OPEN":
            return f"📈 BITX {quote(d, 'closePrice')} (정규장)"
        o = d.get("overMarketPriceInfo") or {}
        if o.get("overMarketStatus") == "OPEN" and o.get("overPrice"):
            name = US_SESSION.get(o.get("tradingSessionType"), "시간외")
            return f"📈 BITX {quote(o, 'overPrice')} ({name})  ·  정규장 종가 ${d['closePrice']}"
        return f"📈 BITX {quote(d, 'closePrice')} (정규장 종가)"
    except Exception as e:
        print("[telegram] BITX 시세 실패:", e)
        return None


def coin_text():
    """비트코인 + BITX. 하나가 실패해도 나머지는 보낸다."""
    return "\n".join(t for t in (btc_text(), bitx_text()) if t) or None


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
        coin = coin_text()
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
                    text = (m.get("text") or "").strip().split("@")[0]
                    if not chat:
                        continue
                    if text == "/start":
                        if chat in self.fixed:
                            self.send(chat, "✅ 이미 알림 대상입니다. 평일 09:05~15:30 5분마다 + 15:40 마감 요약을 보내드려요.\n/now 지금 요약 · /btc 비트코인·BITX 시세")
                        elif not self.fixed:
                            self.dynamic.add(chat)
                            self.send(chat, f"✅ 알림을 시작합니다 (임시 등록).\n\n내 채팅 id: <code>{chat}</code>\n서버가 재시작돼도 계속 받으려면 Render의 TELEGRAM_CHAT_ID 에 이 값을 넣어 주세요.\n\n/now 지금 요약 · /btc 비트코인·BITX · /stop 해제")
                        else:
                            self.send(chat, f"내 채팅 id: <code>{chat}</code>\n(이 봇은 등록된 채팅에만 알림을 보냅니다)")
                    elif text == "/now":
                        if chat in self.subscribers:
                            k = self.get_live()["KOSPI"]
                            self.send(chat, self.summary(k))
                    elif text in ("/btc", "/bitx"):
                        if chat in self.subscribers:
                            self.send(chat, coin_text() or "시세를 가져오지 못했어요. 잠시 후 다시 시도해 주세요.")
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
