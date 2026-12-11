# 수급 레이더 — 코스피·코스닥 외국인/기관 매매동향

시장 전체 외국인·기관·개인 순매수, 장중 흐름, 최근 20거래일 추세,
종목별 순매수/순매도 상위(1·5·20일)를 보여주는 대시보드입니다.

## 클라우드 (GitHub Pages, 무료 · 어디서나 접속)

GitHub Actions가 평일 장중 5분마다 데이터를 모아 GitHub Pages에 올립니다.

1. 이 폴더를 GitHub의 **공개(Public)** 저장소에 올립니다.
2. 저장소 **Settings → Pages → Build and deployment → Source** 를 **GitHub Actions** 로 바꿉니다.
3. **Actions → update → Run workflow** 로 첫 실행 (1~2분).
4. 주소: `https://<아이디>.github.io/<저장소이름>/`

- 갱신 간격: 장중 약 5~15분 (GitHub 예약 실행은 몇 분씩 밀릴 수 있음)
- 종목별 순위는 전 거래일 확정치이며, 장 마감 후(16:30/18:00/20:00) 자동 갱신
- 수동 갱신: Actions → update → Run workflow (`force_scan` 체크 시 전 종목 재수집)

## 내 컴퓨터에서 (1분 간격 실시간)

```bash
python3 server.py
```
`start.command` 더블클릭으로도 실행됩니다. 같은 와이파이의 휴대폰은 터미널에 표시되는 주소로 접속하세요.

## 파일
- `server.py` — 데이터 수집·집계 + 로컬 서버
- `build.py` — 클라우드용 정적 사이트 생성 (server.py 함수 재사용)
- `web/index.html` — 화면 (로컬/클라우드 공용)
- `.github/workflows/update.yml` — 자동 수집·배포 일정

데이터: 네이버 증권(시장·종목 수급), 한국거래소 KIND(상장 종목 목록). 개인 참고용.
