#!/bin/bash
# 닫힌 세션을 새 터미널에서 이어서 엶. claude-open.sh 세션번호 폴더
cd "$2" 2>/dev/null || cd ~
exec bash -ic 'claude --resume "$0"; exec bash' "$1"
