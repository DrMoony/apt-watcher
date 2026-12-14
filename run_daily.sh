#!/bin/bash
# launchd가 매일 실행하는 스크립트. 실거래가를 수집하고 요약·알림을 만든다.
set -u
cd "$(dirname "$0")"
mkdir -p data/logs
PY="${APTWATCH_PYTHON:-/usr/bin/python3}"
{
  echo "=== $(date '+%Y-%m-%d %H:%M:%S') ==="
  "$PY" -m aptwatch daily --notify
  echo "exit=$?"
} >> "data/logs/daily.log" 2>&1
