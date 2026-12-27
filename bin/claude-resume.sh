#!/bin/bash
# 전에 하던 Claude Code 세션을 골라서 이어가기
cd ~
exec bash -ic "claude --resume; exec bash"
