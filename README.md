# 수급 레이더 — 코스피·코스닥 외국인/기관 매매동향

시장 전체 외국인·기관·개인 순매수, 장중 흐름, 최근 20거래일 추세,
종목별 순매수/순매도 상위(1·5·20일)를 보여주는 대시보드입니다.

## 클라우드 (무료 · 어디서나 접속)

| 역할 | 서비스 |
|---|---|
| 실시간 데이터 서버 (30초 갱신, 장중 1분 기록, 종목 순위 자동 수집) | **Render** 무료 웹 서비스 (`render.yaml`) |
| 서버 잠들지 않게 5분마다 접속 | **UptimeRobot** 무료 모니터 → `https://<render 주소>/healthz` |
| 화면 + 저장본(서버가 깨어나는 동안 표시) | **GitHub Pages** (`main`에 push하면 자동 배포) |

- Render 주소로 바로 접속해도 되고, GitHub Pages 주소로 접속하면 Render에서 실시간 데이터를 받아 옵니다.
- GitHub Pages가 쓸 Render 주소: 저장소 Settings → Secrets and variables → Actions → Variables → `API_URL`
- Render 무료 서버는 재시작되면 그날 장중 기록이 지워집니다 (실시간 수치·종목 순위는 곧바로 복구).

## 내 컴퓨터에서 (1분 간격 실시간)

```bash
python3 server.py
```
`start.command` 더블클릭으로도 실행됩니다. 같은 와이파이의 휴대폰은 터미널에 표시되는 주소로 접속하세요.

## 파일
- `server.py` — 데이터 수집·집계 + 로컬 서버
- `build.py` — GitHub Pages용 화면·저장본 생성 (server.py 함수 재사용)
- `render.yaml` — Render 배포 설정
- `web/index.html` — 화면 (로컬/클라우드 공용)
- `.github/workflows/update.yml` — GitHub Pages 배포

데이터: 네이버 증권(시장·종목 수급), 한국거래소 KIND(상장 종목 목록). 개인 참고용.

## 텔레그램 알림 (5분마다 코스피 수급 요약)
1. 텔레그램에서 **@BotFather** → `/newbot` → 봇 이름 정하기 → **토큰** 받기
2. Render → kospi-flow-radar → **Environment** → `TELEGRAM_BOT_TOKEN` 에 토큰 입력 → 저장(자동 재시작)
3. 만든 봇에게 `/start` → 답장에 나온 **채팅 id**를 `TELEGRAM_CHAT_ID` 에 입력 (재시작돼도 유지)
- 평일 09:05~15:30 5분마다 + 15:40 마감 요약 (비트코인 시세: 업비트 원화 + 바이낸스 달러). `/now` 즉시 요약, `/btc` 비트코인 시세만.
- 봇에게 종목명이나 코드를 보내면(예: `삼성전자`, `005930`) 현재가(실시간)와 외국인·기관·개인 수급(최근 거래일·5거래일, 확정치)을 답장. 그룹 채팅에서는 `/s 삼성전자`.
- 순위 표의 현재가·등락률은 네이버 실시간 시세 (`/api/prices`), 수급 금액은 전 거래일 확정치.
