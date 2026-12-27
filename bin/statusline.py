#!/usr/bin/env python3
"""Claude Code 상태줄에서 사용량만 버튼판에 적어 두고, 원래 쓰던 상태줄 명령은 그대로 실행함.

settings.json의 statusLine command를 이렇게 감쌈
  python3 ~/ipad-deck/bin/statusline.py '원래 명령'
원래 상태줄이 없었으면 뒤를 비워 둠.
"""
import json
import os
import subprocess
import sys

STATE_DIR = os.environ.get('IPAD_DECK_STATE') or os.path.expanduser('~/.config/ipad-deck')
data = sys.stdin.buffer.read()
try:
    lim = json.loads(data).get('rate_limits') or {}
    keep = {k: {n: lim[k].get(n) for n in ('used_percentage', 'resets_at')} for k in ('five_hour', 'seven_day') if isinstance(lim.get(k), dict)}
    if keep and os.path.isdir(STATE_DIR):
        path = os.path.join(STATE_DIR, 'usage.json')
        tmp = '%s.%d' % (path, os.getpid())
        with open(tmp, 'w') as f:
            json.dump(keep, f)
        os.replace(tmp, path)
except Exception:  # 상태줄이 이것 때문에 깨지면 안 됨
    pass
if len(sys.argv) > 1:
    sys.exit(subprocess.run(['bash', '-c', ' '.join(sys.argv[1:])], input=data).returncode)
