#!/bin/bash
# 지금 상태를 깃허브에 올림: ./publish.sh v8 "바뀐 것 한 줄"   (설정만 바꿨으면 버전 대신 -)
set -euo pipefail
[ $# -eq 2 ] || { echo '사용법: ./publish.sh v8 "바뀐 것 한 줄"' >&2; exit 2; }
cd "$(dirname "$(readlink -f "$0")")"
mkdir -p local-bin && cp -p ~/.local/bin/ipad-deck-* local-bin/
git add -A
# 올릴 파일에 실제 키나 캘린더 주소가 들어 있으면 멈춤 (값은 안 보여줌)
python3 - <<'P'
import pathlib, subprocess, sys
keys = {}
for p in (pathlib.Path.home() / '.config/ipad-deck').iterdir():
    if p.suffix in ('.key', '.url'):
        v = p.read_text().strip()
        keys[p.name] = {x.encode() for x in (v, v.replace('-', ''), v.replace(' ', '')) if len(x) >= 12}
if not keys:
    sys.exit('키 파일을 못 찾아서 검사할 수 없음')
bad = []
for f in filter(None, subprocess.check_output(['git', 'ls-files', '-z']).decode().split('\0')):
    p = pathlib.Path(f)
    if p.exists():
        bad += ['%s 안에 %s' % (f, k) for k, vs in keys.items() if any(v in p.read_bytes() for v in vs)]
if bad:
    sys.exit('멈춤. 비밀 값이 들어 있음: ' + ', '.join(bad))
P
git diff --cached --quiet || git commit -qm "$([ "$1" = - ] || echo "$1: ")$2"
[ "$1" = - ] || git tag "$1"
git push -q origin main
[ "$1" = - ] || git push -q origin "$1"
git log --oneline -1
