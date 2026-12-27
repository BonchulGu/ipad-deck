"""다른 컴퓨터(DGX 같은)나 이 PC의 도커 안에서 도는 Claude Code 세션을 읽어 옴.

이 PC에서 이미 되는 ssh나 docker exec로 들어가, claude_jump.py를 그쪽 파이썬에 글자로 흘려 넣고 4초마다 목록만 받음.
그쪽에 파일을 만들거나 고치지 않고, 연결이 끊기면 그쪽 프로그램도 같이 끝남.
비밀번호는 묻지도 저장하지도 않음 (키로 들어가지는 곳만 됨).
"""
import json
import os
import re
import select
import shlex
import subprocess
import time

HERE = os.path.dirname(os.path.abspath(__file__))
BOX_NAME = re.compile(r'^[A-Za-z0-9][A-Za-z0-9_.-]{0,100}$')
BOX_USER = re.compile(r'^[A-Za-z0-9_][A-Za-z0-9_.-]{0,40}(:[A-Za-z0-9_.-]{1,40})?$')
SSH_NAME = re.compile(r'^[A-Za-z0-9_][A-Za-z0-9_.@-]{0,100}$')
START = 'import sys\nn=int(sys.stdin.buffer.readline())\nexec(compile(sys.stdin.buffer.read(n).decode(),"deck","exec"),{"__name__":"deck_far"})'
# ssh로 바로 부른 명령은 경로가 짧아서 흔한 자리를 더함. 맥에 개발 도구가 없으면 python3가 설치 창을 띄우니까 안 부름
SHELL = ('PATH="$PATH:$HOME/.local/bin:/opt/homebrew/bin:/usr/local/bin"; export PATH; p=$(command -v python3) || { echo "no python3" >&2; exit 127; }; '
         'if [ "$(uname)" = Darwin ] && [ "$p" = /usr/bin/python3 ] && ! xcode-select -p >/dev/null 2>&1; then echo "no python3" >&2; exit 127; fi; '
         'exec "$p" -u -c ')
# 그쪽에서 도는 부분. 입력이 닫히거나 60초 동안 아무 말이 없으면 끝남
LOOP = '''
import select as _s
heard = [time.time()]
def _far():
    while True:
        rows = list_sessions()
        out = {'now': time.time(), 'ok': rows is not None, 'rows': []}
        for r in rows or []:
            rid = remote_from_file(r['pid'])
            t = talk_of(r['sessionId'], rid)
            cwd = str(r.get('cwd') or '')
            if not t or not t['typed'] or '/.claude-mem' in cwd or '/.claude-mem' in t['cwd']:
                continue
            out['rows'].append({'id': r['sessionId'], 'name': label(t, str(r.get('name') or ''), cwd)[:60], 'typed': t['typed'],
                                'status': r.get('status'), 'permission': 'permission' in str(r.get('waitingFor')), 'remote': rid})
        sys.stdout.write(json.dumps(out) + '\\n')
        sys.stdout.flush()
        end = time.time() + 4
        while time.time() < end:
            if _s.select([0], [], [], max(0, end - time.time()))[0]:
                if not os.read(0, 4096):
                    return            # 연결이 닫힘
                heard[0] = time.time()
        if time.time() - heard[0] > 60:
            return                    # 저쪽이 말없이 사라짐
_far()
'''


def bad(m):
    """config의 machines 한 칸이 이상하면 True."""
    if not isinstance(m, dict) or not re.match(r'^[^"\\\\\x00-\x1f]{1,24}$', str(m.get('name', '')).strip()):
        return True
    if ('ssh' in m) == ('docker' in m):
        return True
    if 'ssh' in m:
        return not SSH_NAME.match(str(m['ssh']))
    return not BOX_NAME.match(str(m['docker'])) or 'user' in m and not BOX_USER.match(str(m['user']))


def command(m):
    inner = SHELL + shlex.quote(START)
    if m.get('docker'):
        return ['docker', 'exec', '-i'] + (['-u', str(m['user'])] if m.get('user') else []) + [str(m['docker']), 'sh', '-c', inner]
    return ['ssh', '-T', '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=5', '-o', 'ServerAliveInterval=5', '-o', 'ServerAliveCountMax=2',
            '-o', 'ClearAllForwardings=yes', '-o', 'PermitLocalCommand=no', str(m['ssh']), 'exec sh -c ' + shlex.quote(inner)]


def script():
    with open(os.path.join(HERE, 'claude_jump.py'), encoding='utf-8') as f:
        s = f.read()
    b = ('import sys\n' + s + LOOP).encode()
    return b'%d\n' % len(b) + b


KEY = 'ssh 키로 안 들어가져'
OFF = '꺼져 있거나 연결이 안 돼'
LATER = (OFF, '컨테이너가 꺼져 있어', '컨테이너가 멈춰 있어', '그런 이름을 못 찾았어', 'ssh를 안 받아', '답이 없어')   # 켜지면 될 수도 있는 것


def pause(why, tries):
    """다시 해 볼 때까지 몇 초. 꺼진 컴퓨터는 점점 뜸하게 5분까지, 키가 안 맞는 곳은 자꾸 두드리면 막힐 수 있어서 30분."""
    return 1800 if why == KEY else min(300, 30 * 2 ** max(0, tries - 1))


def reason(err):
    """ssh가 남긴 말을 짧게."""
    e = err.decode('utf-8', 'replace').lower()
    for k, v in (('docker daemon', 'docker를 쓸 권한이 없거나 docker가 꺼져 있어'), ('docker.sock', 'docker를 쓸 권한이 없거나 docker가 꺼져 있어'),
                 ('no such container', '그런 컨테이너가 없어'), ('is not running', '컨테이너가 꺼져 있어'), ('is paused', '컨테이너가 멈춰 있어'),
                 ('unable to find user', '컨테이너에 그런 사용자가 없어'), ('permission denied', KEY), ('host key verification', '처음 보는 컴퓨터라 ssh로 한 번 직접 들어가 봐야 해'),
                 ('could not resolve', '그런 이름을 못 찾았어'), ('timed out', OFF), ('no route', OFF),
                 ('refused', 'ssh를 안 받아'), ('python3', '그쪽에 python3가 없어')):
        if k in e:
            return v
    return '연결이 끊겼어'


def watch(m, got, alive, first=12, quiet=20):
    """연결 하나를 유지하면서 목록이 올 때마다 got(목록)을 부름. alive()가 거짓이면 끊음. 끝난 이유를 돌려줌."""
    try:
        p = subprocess.Popen(command(m), stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, start_new_session=True)
    except OSError:
        return '이 PC에 %s가 없어' % ('docker' if m.get('docker') else 'ssh')
    os.set_blocking(p.stderr.fileno(), False)
    buf, end, why, beat = b'', time.time() + first, '', time.time() + 10
    try:
        try:
            p.stdin.write(script())
            p.stdin.flush()
        except OSError:
            pass
        while alive():
            if time.time() > beat:   # 아직 있다고 알림
                beat = time.time() + 10
                try:
                    p.stdin.write(b'\n')
                    p.stdin.flush()
                except OSError:
                    pass
            if select.select([p.stdout], [], [], 1)[0]:
                part = os.read(p.stdout.fileno(), 65536)
                if not part:
                    break
                buf += part
                if len(buf) > 2_000_000:
                    return '답이 이상해'
                *lines, buf = buf.split(b'\n')
                for ln in lines:
                    try:
                        d = json.loads(ln)
                        rows = clean(d)
                    except (ValueError, TypeError, KeyError, AttributeError):
                        continue   # 로그인할 때 찍히는 인사말 같은 것
                    end = time.time() + quiet
                    if not d.get('ok'):
                        why = '그쪽에서 claude를 못 찾았어'
                    got(rows)
            elif time.time() > end:
                return why or '답이 없어'
        else:
            return ''
        try:
            p.wait(2)
        except subprocess.TimeoutExpired:
            pass
        return why or reason(p.stderr.read() or b'')
    finally:
        for f in (p.stdin, p.stdout, p.stderr):
            try:
                f.close()
            except OSError:
                pass
        try:   # 입력이 닫히면 그쪽 프로그램이 스스로 끝남. 그걸 잠깐 기다림
            p.wait(2)
        except subprocess.TimeoutExpired:
            p.terminate()
            try:
                p.wait(3)
            except subprocess.TimeoutExpired:
                p.kill()


def clean(d):
    """그쪽에서 온 값은 모양을 확인하고 씀. 시계가 다르면 이 PC 시계로 맞춤."""
    off = time.time() - float(d['now'])
    off = 0 if abs(off) < 5 else off
    out = []
    for r in d['rows'][:60]:
        sid, rid = str(r['id']), r.get('remote')
        if re.match(r'^[0-9a-f-]{36}$', sid):
            out.append({'id': sid, 'name': str(r.get('name') or '')[:60], 'typed': float(r['typed']) + off, 'permission': bool(r.get('permission')),
                        'status': str(r.get('status')), 'local': str(r['local']) if re.match(r'^[0-9a-fA-F-]{36}$', str(r.get('local'))) else None, 'remote': rid if isinstance(rid, str) and re.match(r'^[A-Za-z0-9_-]{4,80}$', rid) else None})
    return out
