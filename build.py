#!/usr/bin/env python3
"""클라우드(GitHub Actions)용 정적 사이트 빌더.

GitHub Actions가 몇 분마다 이 스크립트를 실행해 최신 수급 데이터를 모으고,
site/ 폴더에 화면(index.html)과 데이터(JSON)를 만들어 GitHub Pages로 배포합니다.

이전 실행에서 쌓은 데이터(장중 기록, 종목 수집 결과)는 이미 배포된 사이트에서
다시 내려받아 이어 씁니다. 그래서 저장소에 데이터를 커밋하지 않아도 됩니다.

사용:  SITE_URL=https://<아이디>.github.io/<저장소>/ python3 build.py
"""
import gzip
import json
import os
import shutil
import sys
import urllib.request

import server as S  # 로컬 서버의 수집·집계 함수 재사용

OUT = os.path.join(S.BASE, "site")
SITE_URL = os.environ.get("SITE_URL", "").rstrip("/")
DAYS = (1, 5, 20)


def prev(name):
    """이미 배포된 사이트에서 이전 데이터를 받아온다 (없으면 None)."""
    if not SITE_URL:
        return None
    try:
        req = urllib.request.Request(f"{SITE_URL}/data/{name}", headers={"User-Agent": S.UA, "Cache-Control": "no-cache"})
        with urllib.request.urlopen(req, timeout=20) as r:
            raw = r.read()
        if raw[:2] == b"\x1f\x8b":
            raw = gzip.decompress(raw)
        return json.loads(raw.decode("utf-8"))
    except Exception as e:
        print(f"[prev] {name} 없음 ({e})")
        return None


def write(name, obj, gz=False):
    path = os.path.join(OUT, "data", name)
    data = json.dumps(obj, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    with open(path, "wb") as f:
        f.write(gzip.compress(data) if gz else data)


def main():
    if os.path.isdir(OUT):
        shutil.rmtree(OUT)
    os.makedirs(os.path.join(OUT, "data"))

    # 1) 시장 전체 실시간 수치 + 장중 기록
    live = {}
    try:
        S.poll_live()  # 로컬 data/intraday_*.json 에도 기록됨
        live = S.state["live"]
    except Exception as e:
        print("[live] 오류:", e)
        old = prev("live.json")
        live = (old or {}).get("markets", {})
    bizdate = (live.get("KOSPI") or {}).get("bizdate") or S.now().strftime("%Y%m%d")

    intra = prev("intraday.json") or {}
    snaps = intra.get("snaps", []) if intra.get("date") == bizdate else []
    # 실시간 서버가 1분마다 쌓은 기록이 더 길면 그것을 저장 (서버 재시작 때 복원용)
    api = os.environ.get("API_URL", "").rstrip("/")
    if api:
        try:
            d = S.fetch_json(f"{api}/api/intraday?date={bizdate}")
            if d.get("date") == bizdate and len(d.get("snaps", [])) > len(snaps):
                snaps = d["snaps"]
        except Exception as e:
            print("[intraday] 서버 기록 없음:", e)
    n = S.now()
    if live and bizdate == n.strftime("%Y%m%d") and (8, 55) <= (n.hour, n.minute) <= (15, 45):
        snap = {"t": n.strftime("%H:%M")}
        for m in S.MARKETS:
            x = live[m]
            snap[m] = [x["individual"], x["foreign"], x["institution"]]
        if not snaps or snaps[-1]["t"] != snap["t"]:
            snaps.append(snap)
    write("live.json", {"at": n.isoformat(timespec="seconds"), "markets": live, "scanProgress": None})
    write("intraday.json", {"date": bizdate, "snaps": snaps})

    # 2) 종목별 확정치: 새 거래일 데이터가 나왔을 때만 전 종목 재수집
    scan = prev("scan.json.gz")
    try:
        latest = S.latest_bizdate()
    except Exception as e:
        print("[scan] 기준일 확인 실패:", e)
        latest = scan["bizdate"] if scan else None
    if not scan or scan.get("bizdate") != latest or os.environ.get("FORCE_SCAN"):
        print(f"[scan] 새 기준일 {latest} → 전 종목 수집")
        S.run_scan()
        scan = S.state["scan"]
    else:
        print(f"[scan] 기준일 {latest} 그대로 → 재사용")
    S.state["scan"] = scan
    write("scan.json.gz", scan, gz=True)

    # 3) 화면에서 쓰는 순위 파일 (시장 × 기간)
    for m in S.MARKETS:
        for d in DAYS:
            write(f"ranking_{m}_{d}.json", S.build_ranking(m, d, 100))

    # 4) 화면
    with open(os.path.join(S.BASE, "web", "index.html"), encoding="utf-8") as f:
        html = f.read()
    api = os.environ.get("API_URL", "")
    html = html.replace('<html lang="ko">', f'<html lang="ko" data-static="1" data-api="{api}">', 1)
    with open(os.path.join(OUT, "index.html"), "w", encoding="utf-8") as f:
        f.write(html)
    open(os.path.join(OUT, ".nojekyll"), "w").close()
    print(f"[build] 완료 → {OUT}  (스냅샷 {len(snaps)}건, 종목 {len(scan['stocks'])}개)")


if __name__ == "__main__":
    sys.exit(main())
