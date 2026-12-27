#!/bin/bash
# 새 터미널에서 Claude Code를 홈 폴더에서 시작
cd ~
exec bash -ic "claude; exec bash"
