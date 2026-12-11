#!/bin/bash
# 더블클릭으로 수급 대시보드 실행
cd "$(dirname "$0")"
(sleep 2; open "http://localhost:8765") &
python3 server.py
