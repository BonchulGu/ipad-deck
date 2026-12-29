#!/usr/bin/env python3
"""아이패드 버튼판과 메모 서버. 파이썬 표준 라이브러리만 씀 (3.8 이상).

  python3 deck.py            서버 실행
  python3 deck.py pair       아이패드 연결용 QR과 주소 보기
  python3 deck.py check      config.json 검사
  python3 deck.py sessions   클로드 세션 버튼이 어디로 열리는지 보기 (이름을 붙이면 열어 봄)
  python3 deck.py newmain    메인 페이지만 새 배치로 바꾸기 (나머지 설정은 그대로, 전 파일은 따로 남김)
  python3 deck.py newcal     아래 탭에 캘린더 쪽 넣기 (다른 설정은 그대로)
  python3 deck.py machine DGX ssh이름      다른 컴퓨터의 세션도 보여주기 (되는지 해 보고 등록. 꺼져 있으면 끝에 '나중에')
  python3 deck.py docker ROS 컨테이너 [사용자]   이 PC의 도커 안 세션도 보여주기
  python3 deck.py machines   등록한 컴퓨터가 읽히는지 한 번에 보기
  python3 deck.py newmail    아래 탭에 메일 쪽 넣고, 썬더버드에 넣을 파일 만들기
  python3 deck.py windows    윈도우 PC를 붙일 때 넣을 연결 코드 보기 (끝에 off를 붙이면 끊음)
  python3 deck.py calendar   캘린더의 비공개 주소 넣기 (이 PC에만 저장, 화면에 안 보임)
  python3 deck.py usage      아이패드에 나올 Claude 사용량 보기
  python3 deck.py newkey     연결 키 새로 만들기 (전에 연결한 기기는 끊김)

안전 규칙
  - 버튼은 config.json에 적힌 것만 실행한다. 아이패드는 "몇 쪽 몇 번"이나 "어느 세션"만 보내고 명령은 못 보낸다.
  - 모든 요청에 연결 키로 만든 서명이 있어야 한다. 키 자체는 네트워크로 나가지 않는다.
  - config.json의 allow에 적힌 네트워크에서 온 접속만 받는다.
  - 메모는 memo_dir 안에만 저장하고, 파일 이름은 서버가 정한다. 있는 메모를 지우거나 덮어쓰지 않는다.
  - 윈도우 PC에는 정해진 일(주소, 창, 시작 메뉴의 프로그램, 단축키, 소리, 잠금, 세션)만 시키고, 오가는 글은 따로 만든 연결 코드로 서명하고 암호화한다.
  - 캘린더는 읽기만 한다. 제목, 시간, 장소만 아이패드로 보내고 설명은 버린다.
"""
import base64
import binascii
import datetime
import getpass
import hashlib
import hmac
import ipaddress
import json
import os
import re
import secrets
import select
import shutil
import signal
import socket
import subprocess
import sys
import threading
import time
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import claude_jump
import lab_calendar
import other_pc
import windows_pc

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))   # 저장소 맨 위 폴더
WEB = os.path.join(HERE, 'web')
CONF = os.environ.get('IPAD_DECK_CONFIG') or os.path.join(HERE, 'config.json')
STATE_DIR = os.environ.get('IPAD_DECK_STATE') or os.path.expanduser('~/.config/ipad-deck')
ALPHABET = 'abcdefghjkmnpqrstuvwxyz23456789'  # 헷갈리는 글자(i l o 0 1) 뺌
STATIC = {
    '/': ('index.html', 'text/html; charset=utf-8'),
    '/app.js': ('app.js', 'text/javascript; charset=utf-8'),
    '/style.css': ('style.css', 'text/css; charset=utf-8'),
    '/icons.json': ('icons.json', 'application/json'),
    '/icon.png': ('icon.png', 'image/png'),
    '/awake.mp4': ('awake.mp4', 'video/mp4'),
}
# 버튼에 "icon": "logo:이름"으로 쓰는 그림. web/logos/이름.png
if os.path.isdir(os.path.join(WEB, 'logos')):
    STATIC.update({'/logos/' + f: ('logos/' + f, 'image/png') for f in os.listdir(os.path.join(WEB, 'logos')) if f.endswith('.png')})
ACTIONS = ('url', 'view', 'keys', 'run', 'focus', 'claude', 'show')
MEM_ALERT = os.path.join(STATE_DIR, 'mem_alert.json')
CAL_WEB = 'https://calendar.google.com'
MAIL_WEB = 'https://outlook.office.com/mail/'
CLAUDE_DO = ('next', 'talk', 'stop', 'answer1', 'answer2', 'answer3', 'answer4')
OPEN_IN = ('app', 'web', 'terminal')
KEY_RE = re.compile(r'^[A-Za-z0-9_]+(\+[A-Za-z0-9_]+)*$')
MAX_TEXT = 12000
CLOCK_SKEW = 60


def log(*a):
    print(time.strftime('%H:%M:%S'), *a, flush=True)


# ---------------------------------------------------------------- 키

def read_secret(name, make):
    path = os.path.join(STATE_DIR, name)
    try:
        with open(path) as f:
            v = f.read().strip()
        if v:
            return v
    except FileNotFoundError:
        pass
    return write_secret(name, make())


def peek_secret(name):
    try:
        with open(os.path.join(STATE_DIR, name), encoding='utf-8') as f:
            return f.read().strip()
    except OSError:
        return ''


def seal(key, data, way='mail'):
    """메일 목록은 연결 키로 암호화해서 보냄. http라 같은 네트워크에서 그냥 엿보는 걸 막으려고.
    HMAC-SHA256으로 만든 열쇠 줄기와 XOR하고, 끝에 확인표를 붙임. nonce는 매번 새로 뽑음."""
    ek, mk = (hmac.new(key.encode(), b'ipad-deck ' + w, hashlib.sha256).hexdigest().encode() for w in ((way + '-enc').encode(), (way + '-mac').encode()))
    n = secrets.token_hex(16)
    pad = b''.join(hmac.new(ek, ('%s:%d' % (n, i)).encode(), hashlib.sha256).digest() for i in range(len(data) // 32 + 1))
    box = bytes(a ^ b for a, b in zip(data, pad)).hex()
    return {'n': n, 'box': box, 'tag': hmac.new(mk, (n + ':' + box).encode(), hashlib.sha256).hexdigest()}


def unseal(key, d, way):
    """seal을 거꾸로. 확인표가 안 맞으면 ValueError."""
    ek, mk = (hmac.new(key.encode(), b'ipad-deck ' + w, hashlib.sha256).hexdigest().encode() for w in ((way + '-enc').encode(), (way + '-mac').encode()))
    n, box = str(d['n']), str(d['box'])
    if not hmac.compare_digest(hmac.new(mk, (n + ':' + box).encode(), hashlib.sha256).hexdigest().encode(), str(d['tag']).encode()):
        raise ValueError('tag')
    data = bytes.fromhex(box)
    pad = b''.join(hmac.new(ek, ('%s:%d' % (n, i)).encode(), hashlib.sha256).digest() for i in range(len(data) // 32 + 1))
    return bytes(a ^ b for a, b in zip(data, pad))


def write_secret(name, value):
    os.makedirs(STATE_DIR, mode=0o700, exist_ok=True)
    path = os.path.join(STATE_DIR, name)
    tmp = path + '.tmp'
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, 'w') as f:
        f.write(value + '\n')
    os.replace(tmp, path)
    return value


def new_deck_key():
    return ''.join(secrets.choice(ALPHABET) for _ in range(24))


def deck_key():
    return read_secret('deck.key', new_deck_key)


def hook_key():
    return read_secret('hook.key', lambda: secrets.token_urlsafe(32))


# ---------------------------------------------------------------- 설정

class ConfigError(Exception):
    pass


def load_config(path=CONF):
    with open(path, encoding='utf-8') as f:
        raw = f.read()
    # 줄 맨 앞의 // 는 메모로 본다 (줄 수는 그대로 둬서 오류 줄 번호가 맞음)
    raw = '\n'.join('' if ln.lstrip().startswith('//') else ln for ln in raw.split('\n'))
    try:
        c = json.loads(raw)
    except json.JSONDecodeError as e:
        raise ConfigError('%d번째 줄 근처 문법 오류: %s' % (e.lineno, e.msg))
    if not isinstance(c, dict) or not isinstance(c.get('pages'), list) or not c['pages']:
        raise ConfigError('pages가 비어 있음')
    try:
        c['_allow'] = [ipaddress.ip_network(a, strict=False) for a in c.get('allow', [])]
    except ValueError as e:
        raise ConfigError('allow 주소가 이상함: %s' % e)
    c.setdefault('port', 8790)
    c.setdefault('approve_wait', 120)
    c.setdefault('memo_dir', '~/ipad-memo')
    if not isinstance(c['memo_dir'], str) or not os.path.isabs(expand(c['memo_dir'])):
        raise ConfigError('memo_dir은 "~/ipad-memo"처럼 전체 경로로 적어야 함')
    c['pc_name'] = str(c.get('pc_name') or socket.gethostname().split('.')[0]).strip()[:24]   # 세션 버튼 아래에 나올 이 PC의 이름
    if '"' in c['pc_name'] or not c['pc_name'].isprintable():
        raise ConfigError('pc_name은 따옴표 없는 24자까지의 이름이어야 함')
    c.setdefault('session_open', 'app')
    c['app_talk_key'] = str(c.get('app_talk_key', '105'))   # 105는 오른쪽 Ctrl 자리. 자판이 한글이라 한자 키로 바뀌어 있어도 같은 자리
    if not re.match(r'^[A-Za-z0-9_]{1,30}(\+[A-Za-z0-9_]{1,30}){0,3}$', c['app_talk_key']):
        raise ConfigError('app_talk_key는 105(오른쪽 Ctrl) 같은 키 번호나 Control_R 같은 키 이름이어야 함')
    if c['session_open'] not in OPEN_IN:
        raise ConfigError('session_open은 %s 중 하나여야 함' % ', '.join(OPEN_IN))
    ms = c.setdefault('machines', [])
    if not isinstance(ms, list) or len(ms) > 16 or any(other_pc.bad(m) for m in ms) or len({str(m['name']).strip() for m in ms}) != len(ms):
        raise ConfigError('machines는 [{"name": "DGX", "ssh": "ssh에 쓰는 이름"}, {"name": "ROS", "docker": "컨테이너 이름"}] 모양이어야 함 (16대까지, 이름은 24자까지)')
    ls = c.setdefault('linked', [])
    if not isinstance(ls, list) or len(ls) > 20 or any(not isinstance(x, dict) or not str(x.get('name', '')).strip() or not link_id(x.get('link')) for x in ls):
        raise ConfigError('linked는 [{"name": "이름", "link": "https://claude.ai/code/session_..."}] 모양이어야 함')
    for x in ls:
        if x.get('used') and not used_at(x):
            raise ConfigError('linked의 used는 "2026-12-23 11:38" 모양이어야 함')
    links = c.setdefault('app_links', {})
    if not isinstance(links, dict) or any(k not in claude_jump.LINKS or not re.match(r'^claude://\S*\{id\}\S*$', str(v)) for k, v in links.items()):
        raise ConfigError('app_links는 {"remote": "claude://...{id}"} 모양이어야 함')
    n = 0
    for pi, p in enumerate(c['pages']):
        if not isinstance(p, dict) or not isinstance(p.get('buttons'), list):
            raise ConfigError('%d쪽에 buttons가 없음' % (pi + 1))
        ns = p.setdefault('sessions', 0)
        if type(ns) is not int or not 0 <= ns <= 20:
            raise ConfigError('"%s" 쪽 sessions는 0에서 20 사이 숫자여야 함' % p.get('name', pi + 1))
        for k in ('calendar', 'mail'):
            if not isinstance(p.setdefault(k, False), bool) or p[k] and (ns or p['buttons'] or p['calendar'] and p.get('mail')):
                raise ConfigError('"%s" 쪽: %s는 true만 되고, 그 쪽에는 버튼이나 세션을 못 넣음' % (p.get('name', pi + 1), k))
        if len(p['buttons']) + ns > 20:
            raise ConfigError('"%s" 쪽 버튼이 (세션 자리까지) 20개를 넘음' % p.get('name', pi + 1))
        for bi, b in enumerate(p['buttons']):
            where = '"%s" 쪽 %d번 버튼' % (p.get('name', pi + 1), bi + 1)
            if b is None or b == {}:
                continue
            if not isinstance(b, dict) or not str(b.get('label', '')).strip():
                raise ConfigError(where + ': label이 없음')
            kinds = [k for k in ACTIONS if k in b]
            if len(kinds) != 1:
                raise ConfigError('%s (%s): %s 중 하나만 있어야 함' % (where, b['label'], ', '.join(ACTIONS)))
            k = kinds[0]
            v = b[k]
            if k in ('url', 'view') and not re.match(r'^https?://\S+$', str(v)):
                raise ConfigError('%s: 주소는 http:// 나 https:// 로 시작해야 함' % where)
            if k == 'keys' and not (isinstance(v, str) and all(KEY_RE.match(x) for x in v.split()) and v.split()):
                raise ConfigError('%s: 단축키는 "ctrl+Tab"처럼 적어야 함' % where)
            if k == 'run' and not (isinstance(v, list) and v and all(isinstance(x, str) for x in v)):
                raise ConfigError('%s: run은 ["프로그램", "인자"] 목록이어야 함' % where)
            if k == 'focus' and not (isinstance(v, list) and len(v) == 2 and all(isinstance(x, str) for x in v)
                                     and re.match(r'^https?://\S+$', v[1])):
                raise ConfigError('%s: focus는 ["창 제목 일부", "https://..."] 이어야 함' % where)
            if k == 'claude' and v not in CLAUDE_DO:
                raise ConfigError('%s: claude는 %s 중 하나여야 함' % (where, ', '.join(CLAUDE_DO)))
            if 'win' in b and windows_pc.bad(b['win']):
                raise ConfigError('%s: win은 {"app": "시작 메뉴 이름"}, {"keys": "ctrl+c"}, {"url": "https://..."}, {"focus": ["창 제목 일부", "https://..."]} 중 하나나 false여야 함' % where)
            if k == 'show' and v != 'calendar':
                raise ConfigError('%s: show는 "calendar"만 있음' % where)
            n += 1
    c['_count'] = n
    return c


def link_id(v):
    m = re.match(r'^(?:https://claude\.ai/code/)?session_([A-Za-z0-9]{4,80})$', str(v or ''))
    return m.group(1) if m else None


def used_at(x):
    """config의 linked에 적은 마지막으로 쓴 때. 이 PC의 시간대로 읽음."""
    try:
        return time.mktime(time.strptime(str(x.get('used') or ''), '%Y-%m-%d %H:%M'))
    except (ValueError, OverflowError):
        return 0.0


def expand(arg):
    return os.path.expanduser(arg.replace('{here}', HERE))


def missing_program(b):
    """버튼에 필요한 프로그램이 없으면 이름을 돌려줌."""
    if 'keys' in b:
        need = 'xdotool'
    elif 'focus' in b:
        need = 'wmctrl'
    elif 'run' in b:
        need = expand(b['run'][0])
    elif 'url' in b:
        need = 'xdg-open'
    elif b.get('claude') and b['claude'] != 'next':
        need = 'xdotool' if not shutil.which('xdotool') else 'wmctrl'
    else:
        return None
    return None if shutil.which(need) else os.path.basename(need)


# ---------------------------------------------------------------- 버튼 실행

def spawn(argv):
    p = subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL, start_new_session=True, cwd=os.path.expanduser('~'))
    threading.Thread(target=p.wait, daemon=True).start()
    return p


def run_wait(argv, timeout=5):
    claude_jump.ours(argv)
    try:
        return subprocess.run(argv, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE, timeout=timeout)
    finally:
        claude_jump.ours(argv, True)


def open_page(url, on):
    """고른 PC의 브라우저에서 열기."""
    if on == 'win':
        return HUB.win.ask({'do': 'url', 'url': url})
    spawn(['xdg-open', url])
    return True, ''


def press(b, on='here'):
    """config의 버튼 하나를 고른 PC에서 실행. (성공, 보여줄 말)"""
    if on == 'win' and 'claude' not in b:
        cmd, why = windows_pc.act(b) if 'show' not in b else ({'do': 'url', 'url': CAL_WEB}, '')
        return HUB.win.ask(cmd) if cmd else (False, why or '아이패드에서 여는 버튼')
    miss = missing_program(b) if on == 'here' else None
    if miss:
        return False, miss + ' 설치 필요'
    try:
        if 'claude' in b:
            return HUB.claude_button(b['claude'], on)
        if 'url' in b or 'show' in b:   # 캘린더는 아이패드에 뜨고, 그 안의 'PC에서 열기'가 여기로 옴
            spawn(['xdg-open', b.get('url', CAL_WEB)])
        elif 'focus' in b:
            title, url = b['focus']
            if run_wait(['wmctrl', '-a', title]).returncode != 0:
                spawn(['xdg-open', url])
        elif 'keys' in b:
            r = run_wait(['xdotool', 'key', '--clearmodifiers'] + b['keys'].split())
            if r.returncode != 0 or b'No such key' in r.stderr:
                return False, '키 입력 실패'
        elif 'run' in b:
            p = spawn([expand(a) for a in b['run']])
            try:  # 바로 죽는 경우만 잡아서 알려줌
                if p.wait(0.4) != 0:
                    return False, '실행했는데 바로 꺼졌어'
            except subprocess.TimeoutExpired:
                pass
        else:
            return False, '아이패드에서 여는 버튼'
    except (OSError, subprocess.SubprocessError) as e:
        return False, '실행 실패: %s' % type(e).__name__
    return True, ''


# ---------------------------------------------------------------- 메모

MEMO_LOCK = threading.Lock()
MEMO_SEEN = {}   # 저장은 됐는데 답이 안 가서 다시 온 메모를 두 번 적지 않으려고 기억
MEMO_MAX = 20000
NOT_TEXT = re.compile('[\x00-\x08\x0b-\x1f\x7f]')


def check_png(b):
    """끝까지 멀쩡한 PNG인지 확인."""
    if b[:8] != b'\x89PNG\r\n\x1a\n' or b[12:16] != b'IHDR':
        return False
    i = 8
    while i + 12 <= len(b):
        n = int.from_bytes(b[i:i + 4], 'big')
        kind = b[i + 4:i + 8]
        i += 12 + n
        if i > len(b) or binascii.crc32(b[i - 8 - n:i - 4]) != int.from_bytes(b[i - 4:i], 'big'):
            return False
        if kind == b'IEND':
            return i == len(b)
    return False


def memo_file(folder, now):
    return os.path.join(folder, time.strftime('%Y-%m-%d', now) + '.txt')


def save_memo(folder, d):
    """메모 하나를 오늘 파일 끝에 덧붙임. 손글씨는 PNG로 저장하고 파일 이름을 적음. (성공, 보여줄 말)"""
    mid = str(d.get('id') or '')[:64]
    kind = d.get('kind')
    if kind == 'text':
        text = d.get('text')
        if not isinstance(text, str) or not text.strip():
            return False, '빈 메모야'
        if len(text) > MEMO_MAX:
            return False, '메모가 너무 길어. 나눠서 저장해줘'
        text = NOT_TEXT.sub('', text.replace('\r\n', '\n').replace('\r', '\n')).strip('\n')
        png = None
    elif kind == 'ink':
        try:
            png = base64.b64decode(str(d.get('png') or ''), validate=True)
        except (ValueError, binascii.Error):
            png = b''
        if not check_png(png):
            return False, '그림이 깨져서 저장 못 했어'
    else:
        return False, '모르는 메모야'
    with MEMO_LOCK:
        if mid and mid in MEMO_SEEN:
            return True, MEMO_SEEN[mid]
        now = time.localtime()
        os.makedirs(folder, mode=0o700, exist_ok=True)
        if png is not None:
            stem = time.strftime('%Y-%m-%d_%H%M%S', now)
            for n in range(1, 100):
                name = stem + ('' if n == 1 else '_%d' % n) + '.png'
                try:
                    fd = os.open(os.path.join(folder, name), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
                    break
                except FileExistsError:
                    continue
            else:
                return False, '잠시 뒤에 다시 저장해줘'
            with os.fdopen(fd, 'wb') as f:
                f.write(png)
            text = '손글씨 ' + name
        fd = os.open(memo_file(folder, now), os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
        with os.fdopen(fd, 'a', encoding='utf-8') as f:
            f.write('[%s]\n%s\n\n' % (time.strftime('%H:%M', now), text))
            f.flush()
            os.fsync(f.fileno())
        msg = time.strftime('%H:%M', now) + ' PC에 저장했어'
        if mid:
            if len(MEMO_SEEN) > 500:
                MEMO_SEEN.clear()
            MEMO_SEEN[mid] = msg
        return True, msg


def open_memo(folder):
    if not shutil.which('xdg-open'):
        return False, 'xdg-open 설치 필요'
    today = memo_file(folder, time.localtime())
    if os.path.exists(today):
        spawn(['xdg-open', today])
    elif os.path.isdir(folder):
        spawn(['xdg-open', folder])
    else:
        return False, '아직 저장한 메모가 없어'
    return True, 'PC에 열었어'


# ---------------------------------------------------------------- Claude Code 상태

HIDDEN = re.compile('[\u0000-\u0008\u000b-\u001f\u007f-\u009f\u200b-\u200f\u2028-\u202e\u2060-\u2069\ufeff]')


def visible(s):
    """안 보이는 글자나 글자 방향을 뒤집는 글자는 코드로 드러냄."""
    return HIDDEN.sub(lambda m: '⟦U+%04X⟧' % ord(m.group()), s)


def describe(tool, ti):
    """허용할지 정하는 데 필요한 내용 전부. (제목, 본문, 나머지, 잘렸는지)"""
    ti = dict(ti) if isinstance(ti, dict) else {'input': ti}
    note = str(ti.pop('description', '') or '')
    if 'command' in ti:
        body = str(ti.pop('command'))
    elif 'file_path' in ti or 'notebook_path' in ti:
        body = str(ti.pop('file_path', None) or ti.pop('notebook_path', ''))
        if 'old_string' in ti:
            body += '\n\n' + '\n'.join('- ' + x for x in str(ti.pop('old_string')).split('\n'))
            body += '\n' + '\n'.join('+ ' + x for x in str(ti.pop('new_string', '')).split('\n'))
        elif 'content' in ti:
            body += '\n\n' + str(ti.pop('content'))
    elif 'url' in ti:
        body = str(ti.pop('url'))
    else:
        body = json.dumps(ti, ensure_ascii=False, indent=2)
        ti = {}
    extra = '\n'.join('%s: %s' % (k, json.dumps(v, ensure_ascii=False)) for k, v in ti.items()
                      if v not in (None, False, ''))
    cut = len(body) + len(extra) > MAX_TEXT
    return visible(note)[:400], visible(body)[:MAX_TEXT], visible(extra)[:MAX_TEXT], cut


def web_build():
    """화면 파일이 바뀌면 달라지는 값. 바뀌면 아이패드가 알아서 새로 불러옴."""
    h = hashlib.sha256()
    for name in ('index.html', 'app.js', 'style.css', 'icons.json', 'awake.mp4'):
        try:
            with open(os.path.join(WEB, name), 'rb') as f:
                h.update(f.read())
        except OSError:
            pass
    return h.hexdigest()[:12]


def read_opened():
    """{리모트 번호: [연 때, 처음 본 때]}"""
    try:
        with open(os.path.join(STATE_DIR, 'links.json'), encoding='utf-8') as f:
            d = json.load(f)
        return {k: [float(v[0]), float(v[1])] for k, v in d.items()}
    except (OSError, ValueError, TypeError, AttributeError, IndexError, KeyError):
        return {}


SORT_EVERY = 3600   # 세션 자리를 저절로 다시 세우는 간격(초). web/app.js의 값과 같게


class Hub:
    """세션 상태, 허용 요청, 아이패드에 보낼 화면 상태."""

    def __init__(self):
        self.cv = threading.Condition()
        self.version = 1
        self.sessions = {}
        self.requests = {}
        self.last_poll = 0.0
        self.polling = 0
        self.stats = {}
        self.config = None
        self.config_error = ''
        self.config_mtime = None
        self.missing = {}
        self.build = web_build()
        self.sel = None          # 마지막으로 연 세션
        self.usage = None
        self.far = {}            # 다른 컴퓨터마다 연결 상태
        self.touched = 0.0       # 사람이 이 PC를 마지막으로 만진 때
        self.here = 0.0          # 사람이 마지막으로 PC를 만지거나 Claude한테 말한 때
        self.mail = {}           # 썬더버드가 보내 준 메일 목록. 메모리에만 두고 파일이나 기록에 안 씀
        self.opened = read_opened()   # 링크로 넣은 세션을 마지막으로 연 때
        self.mail_v, self.mail_known, self.mail_shown = 0, set(), set()   # 목록이 바뀐 횟수, 받은 적 있는 메일, 아이패드에서 본 메일
        self.news, self.mail_late = None, True
        self.stats_at = 0.0
        self.app_mark, self.saved_links = None, None
        self.parked = {}         # 연결이 끊긴 동안 맡아 둔 세션 상태. 다시 붙으면 이어서 씀
        self.cal, self.cal_text, self.cal_next, self.cal_made = {'ready': None}, None, 0.0, {}
        self.cal_look = 0.0      # 아이패드가 캘린더를 마지막으로 본 때
        self.jump_lock = threading.Lock()
        self.poll_ok = None
        self.slots = []          # 세션 버튼 자리. 자리마다 세션 번호
        self.closed = {}         # 최근에 쓰고 닫은 세션
        self.sorted = time.time()   # 자리를 마지막으로 최근 순서로 세운 때
        self.settle = 0.0        # 켠 뒤 자리를 처음 정한 때. 다른 컴퓨터까지 모여 한 번 다시 세우고 나면 None
        self.mem, self.mem_at = None, 0   # ipad-deck-mem이 남긴 메모리 경고
        self.used = {}
        self.talking = None      # 앱에 말하는 중이면 (누르고 있는 키, 저절로 뗄 때)
        self.talk_lock = threading.Lock()
        self.win = windows_pc.Peer()   # 같이 붙어 있는 윈도우 PC
        self.paired = bool(peek_secret('win.key'))
        m = peek_secret('pc_mode')
        self.pc_mode = m if m in ('here', 'win', 'auto') else 'auto'
        self.pc_auto, self.pc_was = 'here', None

    def bump(self):
        self.version += 1
        self.cv.notify_all()

    # 아이패드가 지금 보고 있는지
    def watching(self):
        return self.polling > 0 or time.time() - self.last_poll < 6

    def on(self):
        """지금 버튼이 눌릴 PC. here는 이 리눅스, win은 윈도우."""
        return 'here' if not self.paired else self.pc_auto if self.pc_mode == 'auto' else self.pc_mode

    def who(self, mine=None):
        """자동일 때는 마지막으로 사람이 만진 PC로. 1초 안쪽 차이는 무시해서 왔다 갔다 하지 않음."""
        with self.cv:
            up, was = self.win.alive(), self.pc_auto
            if mine:
                self.touched = max(self.touched, mine)
            if not up:
                self.pc_auto = 'here'
            elif self.win.touched > self.touched + 1:
                self.pc_auto = 'win'
            elif self.touched > self.win.touched + 1:
                self.pc_auto = 'here'
            now = (self.paired, self.on(), up, self.win.locked and up, self.win.name)
            if now != self.pc_was:
                self.pc_was = now
                self.bump()
            to = self.pc_auto
        if was != to:   # 엉뚱하게 넘어갈 때 까닭을 찾을 수 있게
            why = '윈도우를 만짐' if to == 'win' else '윈도우가 끊김' if not up else '입력 장치: %s' % (claude_jump.text(['xinput', 'list', '--name-only', str(claude_jump.LAST_DEVICE)]) or claude_jump.LAST_DEVICE)
            log('자동 전환: %s (%s)' % ('윈도우' if to == 'win' else '리눅스', why))

    def reload_config(self, force=False):
        try:
            m = os.stat(CONF).st_mtime_ns
        except OSError:
            m = None
        if not force and m == self.config_mtime:
            return
        self.config_mtime = m
        try:
            c = load_config()
            miss = {}
            for pi, p in enumerate(c['pages']):
                for bi, b in enumerate(p['buttons']):
                    if b:
                        x = missing_program(b)
                        if x:
                            miss[(pi, bi)] = x
            with self.cv:
                self.config, self.config_error, self.missing = c, '', miss
                self.bump()
            log('설정 읽음: 버튼 %d개%s' % (c['_count'], ', 프로그램 없는 버튼 %d개' % len(miss) if miss else ''))
        except (ConfigError, OSError, UnicodeDecodeError) as e:
            with self.cv:
                self.config_error = str(e)
                self.bump()
            log('설정 오류 (전 설정을 계속 씀):', e)

    def session(self, d):
        sid = str(d.get('session_id') or '')[:80]
        if not sid:
            return None
        s = self.sessions.get(sid)
        if s is None:
            s = self.sessions[sid] = {'id': sid, 'name': '', 'state': 'idle', 'detail': '', 'since': time.time(),
                                      'seen': 0.0, 'pid': None, 'at': 0.0, 'born': time.time(), 'remote': None, 'fixed': False, 'choices': None,
                                      'typed': 0.0, 'raw': '', 'also': [], 'apped': None, 'host': '', 'local': None}
        cwd = str(d.get('cwd') or '')
        title = str(d.get('session_title') or '')
        if title and not s['fixed']:
            s['name'] = visible(title)[:60]
        elif cwd and not s['name']:
            s['name'] = visible(os.path.basename(cwd.rstrip('/')) or cwd)[:60]
        if isinstance(d.get('_pid'), int):
            s['pid'] = d['_pid']
        if '_remote' in d:
            s['remote'] = claude_jump.remote_id(d['_remote'])
        s['seen'] = time.time()
        return s

    def far_rows(self, host, rows):
        """다른 컴퓨터에서 온 목록으로 맞춤. 번호 답과 말하기는 안 되고, 상태를 보고 앱에서 여는 것만 됨."""
        t = time.time()
        with self.cv:
            before = json.dumps(self.sessions, sort_keys=True, default=str)
            for r in rows:
                old = self.sessions.get(r['id'])
                if old and old['host'] != host:
                    continue   # 폴더를 같이 쓰는 도커에서는 같은 세션이 두 군데서 보임. 먼저 올라온 것만 씀
                if not old and r['id'] in self.parked:
                    self.sessions[r['id']] = self.parked.pop(r['id'])
                s = self.session({'session_id': r['id']})
                s.update(host=host, name=visible(r['name']), typed=r['typed'], remote=r['remote'] or s['remote'], local=r.get('local'), fixed=True)
                st = r['status']
                if st == 'waiting' and s['state'] != 'ask':
                    self.set_state(s, 'ask', '앱에서 답해줘')
                elif st == 'busy' and s['state'] != 'working':
                    self.set_state(s, 'working')
                elif st == 'idle' and s['state'] in ('working', 'ask'):
                    self.set_state(s, 'done')
            ids = {r['id'] for r in rows}
            for k in [k for k, s in self.sessions.items() if s['host'] == host and k not in ids]:
                del self.sessions[k]
            self.far[host] = {'ok': True, 'why': '', 'at': t}
            for s in self.sessions.values():   # seen은 매번 바뀌니 견줄 때 뺌
                s['seen'] = t if s['host'] == host else s['seen']
            if json.dumps({k: dict(s, seen=0) for k, s in self.sessions.items()}, sort_keys=True, default=str) != \
                    json.dumps({k: dict(s, seen=0) for k, s in json.loads(before).items()}, sort_keys=True, default=str):
                self.bump()

    def read_mem(self):
        """ipad-deck-mem이 남긴 메모리 경고. 풀리면 파일이 없어짐."""
        try:
            at = os.stat(MEM_ALERT).st_mtime_ns
            if at == self.mem_at:
                return
            with open(MEM_ALERT, encoding='utf-8') as f:
                d = json.load(f)
            m = {'id': str(at), 'hard': d['level'] > 1, 'title': visible(str(d['title']))[:80], 'text': visible(str(d['text']))[:160]}
        except (OSError, ValueError, KeyError, TypeError):
            at, m = 0, None
        with self.cv:
            self.mem_at = at
            if m != self.mem:
                self.mem = m
                self.bump()

    def far_lost(self, host, why):
        with self.cv:
            if (self.far.get(host) or {}).get('why') != why:
                log('다른 컴퓨터 %s:' % host, why)
            self.far[host] = {'ok': False, 'why': why, 'at': time.time()}
            gone = [k for k, s in self.sessions.items() if s['host'] == host]
            for k in gone:
                self.parked[k] = self.sessions.pop(k)
            for k in [k for k, s in self.parked.items() if time.time() - s['seen'] > 86400]:
                del self.parked[k]
            if gone:
                self.bump()

    @staticmethod
    def learn(s, talk):
        """사람이 마지막으로 말한 때를 적음. 0이면 자동으로 도는 세션이거나 아직 아무 말도 안 한 세션이라 화면에 안 보임."""
        if talk:
            s['typed'] = 0.0 if '/.claude-mem' in talk['cwd'] else talk['typed']
            s['also'] = [x for x in (talk['title'], talk['auto']) if x]

    def mine(self):
        return {k: s for k, s in self.sessions.items() if s['typed']}

    def poll_sessions(self):
        """켜져 있는 세션을 직접 읽어서 맞춤. 플러그인이 없어도 목록과 상태가 나옴."""
        t0 = time.time()
        rows = claude_jump.list_sessions()
        if rows is None:
            if self.poll_ok is not False:
                log('claude agents --json을 못 읽었어. 플러그인 소식만 보여줌')
            self.poll_ok = False
            return
        self.poll_ok = True
        remote = {r['pid']: claude_jump.remote_from_file(r['pid']) for r in rows}
        with self.cv:
            rc = {k: s['remote'] for k, s in self.sessions.items()}
        talks = {r['sessionId']: claude_jump.talk_of(r['sessionId'], remote[r['pid']] or rc.get(r['sessionId'])) for r in rows}
        with self.cv:
            before = json.dumps(self.sessions, sort_keys=True, default=str)
            live = {r['sessionId']: r['pid'] for r in rows}
            pids = set(live.values())
            for k, s in list(self.sessions.items()):  # /clear 하면 같은 창에서 번호가 바뀜
                if k not in live and s['pid'] in pids and s['at'] < t0 - 5:
                    self.drop_requests(k)
                    del self.sessions[k]
                    if self.sel == k:
                        self.sel = next(i for i, p in live.items() if p == s['pid'])
            for r in rows:
                s = self.session({'session_id': r['sessionId'], 'cwd': r.get('cwd'), '_pid': r['pid']})
                if isinstance(r.get('startedAt'), (int, float)):
                    s['born'] = r['startedAt'] / 1000
                if r.get('name'):
                    s['raw'], s['fixed'] = str(r['name']), True
                    s['name'] = visible(claude_jump.label(talks.get(s['id']), s['raw'], str(r.get('cwd') or '')))[:60]
                self.learn(s, talks[s['id']])
                if remote[r['pid']]:
                    s['remote'] = remote[r['pid']]
                if s['at'] > t0 - 5 or self.pending_for(s['id']):
                    continue  # 방금 온 플러그인 소식이 더 정확함
                st = r.get('status')
                if st == 'waiting' and s['state'] != 'ask':
                    self.set_state(s, 'ask', '허용 대기' if 'permission' in str(r.get('waitingFor')) else '답 기다림')
                elif st == 'busy' and s['state'] != 'working':
                    self.set_state(s, 'working')
                elif st == 'idle' and s['state'] in ('working', 'ask') and not s['detail'].startswith('뒤에서'):
                    self.set_state(s, 'done')
            if json.dumps(self.sessions, sort_keys=True, default=str) != before:
                self.bump()

    def place(self, again=False):
        """최근에 쓴 세션을 버튼 자리에 놓음. 한 번 놓인 자리는 목록에서 빠지거나 다시 세울 때(again)까지 안 바뀌어서 잘못 누를 일이 적음."""
        room = sum(p.get('sessions', 0) for p in (self.config or {}).get('pages', []))
        with self.cv:
            live = set(self.sessions)
        rows = claude_jump.recent(room + len(live), live) if room else []
        with self.cv:
            self.used = {r['id']: r['typed'] for r in rows}
            shut = {r['id']: {'id': r['id'], 'name': visible(r['name'])[:60], 'cwd': r['cwd'], 'closed': True, 'pid': None}
                    for r in rows if r['id'] not in self.sessions}
            when = {k: s['typed'] for k, s in self.mine().items()}
            when.update({k: self.used[k] for k in shut})
            # 링크로 넣은 세션. 상태를 읽는 세션과 같은 것이면 거기에 링크만 보태고, 아니면 상태 모름으로, 마지막으로 연 때에 맞춰 둠
            alone = {}
            for x in (self.config or {}).get('linked', []):
                rid, nm = link_id(x['link']), visible(str(x['name']))[:60]
                if any(s['remote'] == rid for s in self.sessions.values()):
                    continue
                own = [s for s in self.mine().values() if s['name'] == nm]   # 이름이 같으면 같은 세션. 리모트를 새로 켜면 링크가 바뀌기도 함
                if own:
                    if len(own) == 1 and own[0]['host'] and not own[0]['remote']:
                        own[0]['remote'] = rid
                    continue
                alone['link:' + rid] = {'id': 'link:' + rid, 'name': nm, 'cwd': '', 'link': True, 'closed': False, 'pid': None, 'remote': rid, 'host': visible(str(x.get('host') or ''))[:24]}
                at = max(used_at(x), self.opened.setdefault(rid, [0.0, time.time()])[0])
                when['link:' + rid] = at or self.opened[rid][1]   # 언제 열었는지 모르면 넣은 때로
                if at:
                    self.used['link:' + rid] = at
            shut.update(alone)
            order = sorted(when, key=lambda k: (-when[k], k))
            top = order[:room]
            if self.settle is not None:   # 늦게 붙는 컴퓨터의 세션이 끝자리로 밀리지 않게, 다 모이거나 15초가 지나면 한 번만 순서대로 다시 세움
                self.settle = self.settle or time.time()
                if {str(m['name']).strip() for m in (self.config or {}).get('machines', [])} <= set(self.far) or time.time() - self.settle > 15:
                    self.slots, self.settle, self.sorted = [], None, time.time()
            if again:
                self.slots, self.sorted = [], time.time()
            slots = [k if k in top else None for k in self.slots[:room]]
            new = [k for k in top if k not in slots]
            for i in range(room):
                if i >= len(slots):
                    slots.append(None)
                if slots[i] is None and new:
                    slots[i] = new.pop(0)
            if again or slots != self.slots or shut != self.closed:
                self.slots, self.closed = slots, shut
                self.bump()

    def target(self):
        """번호로 답할 세션. 고른 세션이 기다리면 그것, 아니면 기다리는 게 하나뿐일 때만 그것. (번호, 못 정한 이유)"""
        asks = [k for k, s in self.mine().items() if s['state'] == 'ask' and not self.pending_for(k)]
        ids = [k for k in asks if not self.sessions[k]['host']]
        if asks and (not ids or self.sel in asks and self.sel not in ids):
            return None, '%s 세션이라 앱에서 답해줘' % self.sessions[self.sel if self.sel in asks else asks[0]]['host']
        if self.sel in ids:
            return self.sel, ''
        if len(ids) == 1:
            return ids[0], ''
        return None, '답 기다리는 세션이 %d개야. 세션부터 눌러줘' % len(ids) if ids else '지금 답을 기다리는 세션이 없어'

    def seen(self, s):
        """끝난 걸 확인함. 끝난 때는 그대로 두고 색만 쉬는 중으로."""
        if s['state'] in ('done', 'error'):
            s['state'], s['detail'] = 'idle', ''
            self.bump()

    def note_opened(self, found):
        """링크 세션을 연 때를 적어 둠. 서버를 다시 켜도 순서가 남음."""
        with self.cv:
            old = json.dumps(self.opened)
            for rid, at in found.items():
                if rid in self.opened and at > self.opened[rid][0] + 5:
                    self.opened[rid][0] = at
            now = json.dumps(self.opened)
        if now != old or now != self.saved_links:
            self.saved_links = now
            write_secret('links.json', now)

    def look_links(self):
        """링크로 넣은 세션을 앱에서 열었는지. 앱 창 제목과 앱 기록을 봄. 앱의 로그인 정보는 안 건드림."""
        with self.cv:
            links = [dict(s) for s in self.closed.values() if s.get('link')]
            every = [dict(s) for s in self.mine().values()] + links
        if not links:
            return
        found, self.app_mark = claude_jump.opened_in_app(self.app_mark)
        idle = claude_jump.idle_seconds()
        front = claude_jump.app_showing(every) if idle is not None and idle < 10 else None
        if front and front.startswith('link:'):
            rid = front[5:]
            if time.time() - self.opened.get(rid, [0])[0] > 60:
                found[rid] = time.time() - idle
        w = self.win
        if w.alive() and w.app and time.time() - w.touched < 10:
            f = claude_jump.named(w.app, every) or ''
            if f.startswith('link:') and time.time() - self.opened.get(f[5:], [0])[0] > 60:
                found[f[5:]] = w.touched
        self.note_opened(found)

    def look_asked(self):
        """질문이 여러 개일 때, 그 터미널을 PC에서 직접 만졌으면 몇 번째 질문인지 모르는 걸로 침."""
        with self.cv:
            asked = [dict(s) for s in self.mine().values() if s['state'] == 'ask' and not s['host'] and s['choices'] and len(s['choices']['n']) > 1 and not s['choices']['lost']]
        if not asked:
            return
        front, at = claude_jump.looking_at(asked), claude_jump.touched()
        for s in asked:
            if s['id'] == front and at and at > s['since']:
                with self.cv:
                    s['choices']['lost'] = True
                    self.bump()

    def look(self):
        """끝난 세션을 PC에서 봤는지. 그 세션 창이 맨 앞에 있고, 끝난 뒤에 키보드나 마우스를 만졌을 때만 본 걸로 침."""
        with self.cv:
            every = [dict(s) for s in self.mine().values()]
        fresh = [s for s in every if s['state'] in ('done', 'error')]
        if not fresh:
            return
        saw = set()
        for s in fresh:
            if s['host']:
                continue
            if s['apped'] is None:
                s['apped'] = bool(claude_jump.app_record(s['id']))
            if s['apped'] and claude_jump.app_focused(s['id']) > s['since'] + 1:
                saw.add(s['id'])
        idle = claude_jump.idle_seconds()
        front = claude_jump.app_showing(every) or claude_jump.looking_at([s for s in fresh if not s['host']]) if idle is not None else None
        w = self.win
        there = claude_jump.named(w.app, every) if w.alive() and w.app else None   # 윈도우의 클로드 앱에서 본 것
        with self.cv:
            for f in fresh:
                s = self.sessions.get(f['id'])
                if not s or s['since'] != f['since']:
                    continue
                s['apped'] = f['apped']
                if f['id'] in saw or (f['id'] == front and time.time() - s['since'] > idle + 1) or (f['id'] == there and w.touched > s['since'] + 1):
                    self.seen(s)

    def talk(self, on='here'):
        """클로드 앱이 맨 앞이면 받아쓰기 키를 누르고 있음. 다시 누르면 뗌. 앱이 앞에 없으면 None."""
        with self.talk_lock:
            if self.talking:
                self.hush()
                return True, '받아쓰기 끝. 글자가 곧 들어가'
            key = (self.config or {}).get('app_talk_key', '105')
            if on == 'win':
                ok, msg = self.win.ask({'do': 'talk', 'down': True, 'key': windows_pc.talk_key(key)})
                if not ok:
                    return ok, msg
            elif not claude_jump.app_in_front():
                return None
            elif not claude_jump.hold(key, True):
                return False, '받아쓰기 키를 못 눌렀어'
            with self.cv:
                self.talking = (key, time.time() + 115, on)   # 앱은 2분이면 스스로 멈춤
                self.bump()
        threading.Thread(target=self.hush_later, daemon=True).start()
        return True, '말해줘. 끝나면 한 번 더 눌러'

    def hush(self):
        with self.cv:
            t, self.talking = self.talking, None
            self.bump()
        if t and t[2] == 'win':
            self.win.tell({'do': 'talk', 'down': False})
        elif t and not claude_jump.hold(t[0], False):
            claude_jump.hold(t[0], False)

    def hush_later(self):
        """키가 눌린 채로 남으면 PC 키보드가 이상해지니까, 시간이 지나거나 아이패드가 끊기면 뗌."""
        while self.talking:
            time.sleep(0.5)
            with self.talk_lock:
                if self.talking and (time.time() > self.talking[1] or not self.watching()):
                    self.hush()

    def read_usage(self):
        """Claude 사용량. 상태줄(OMC HUD)이 저장해 둔 값이 있으면 그걸 읽고, 없으면 bin/statusline.py가 적은 값.
        둘 다 읽기만 함. 초기화가 지난 값은 안 보여줌."""
        rows, at = hud_usage() or own_usage() or ([], 0)
        new = {'rows': rows, 'at': at} if rows else None
        with self.cv:
            if new != self.usage:
                self.usage = new
                self.bump()

    def calendar_days(self, first='', days=7):
        """first부터 며칠. 달과 주를 넘길 때마다 다시 계산하지 않게 최근 것은 남겨 둠."""
        today = time.strftime('%Y-%m-%d')
        try:
            day = datetime.datetime.strptime(str(first or today), '%Y-%m-%d').date()
            days = min(42, max(1, int(days)))
            if abs(day.year - int(today[:4])) > 10:
                raise ValueError
        except (ValueError, TypeError):
            return {'ready': True, 'error': '그 날짜는 못 보여줘', 'days': [], 'today': today}
        with self.cv:
            c, evs = dict(self.cal, today=today), self.cal_text
        if evs is not None:
            k = (c.get('at'), day, days)
            got = self.cal_made.get(k)
            if not got:
                got = lab_calendar.agenda(evs, day, days)
                if len(self.cal_made) > 40:
                    self.cal_made = {}
                self.cal_made[k] = got
            c['days'], c['odd'] = got
        return c

    def feel(self):
        """사람이 있는지. 키보드나 마우스를 쓴 지 몇 초인지와 Claude한테 말한 때만 봄. 무슨 키를 눌렀는지는 안 봄."""
        mine, now = claude_jump.touched(), time.time()
        self.who(mine)
        with self.cv:
            last = max([mine or 0.0, self.win.touched] + [s['typed'] for s in self.mine().values()])
            back = last - self.here > 20 and now - last < 10   # 한동안 없다가 돌아옴. 아이패드가 바로 알게
            self.here = max(self.here, min(last, now))
            if back:
                self.bump()

    def take_mail(self, d):
        """썬더버드 부가기능이 보낸 목록. 받아 두는 것은 보낸 사람, 제목, 시각, 읽었는지, 별표, 폴더 이름뿐."""
        rows = []
        for r in d.get('rows') if isinstance(d.get('rows'), list) else []:
            if isinstance(r, dict) and isinstance(r.get('at'), (int, float)) and len(rows) < 150:
                rows.append({'id': str(r.get('id'))[:40], 'from': visible(str(r.get('from') or ''))[:80], 'subject': visible(str(r.get('subject') or ''))[:200],
                             'at': int(r['at']), 'unread': bool(r.get('unread')), 'star': bool(r.get('star')), 'box': visible(str(r.get('box') or ''))[:60]})
        rows.sort(key=lambda r: -r['at'])
        with self.cv:
            old, now = (self.mail_unread(), self.mail.get('rows'), self.mail.get('error')), time.time()
            gap = now - self.mail.get('seen', 0) > 200   # 썬더버드를 막 켰음. 밀린 메일을 한꺼번에 알리지 않음
            if rows and not d.get('error'):
                self.new_mail_in(rows, gap, now)
            if d.get('error'):
                self.mail = dict(self.mail, error=visible(str(d['error']))[:80], seen=time.time())
            else:
                n = d.get('unread')
                self.mail = {'rows': rows, 'unread': n if type(n) is int and n >= 0 else sum(r['unread'] for r in rows), 'boxes': d.get('boxes'), 'seen': time.time(), 'error': ''}
            if (self.mail_unread(), self.mail.get('rows'), self.mail.get('error')) != old:
                self.mail_v += 1
                self.bump()

    @staticmethod
    def mail_id(r):
        return hashlib.sha256(('%d %s %s' % (r['at'], r['from'], r['subject'])).encode()).hexdigest()[:20]

    def new_mail_in(self, rows, gap, now):
        """새로 온 것을 골라 알림 하나로. 보낸 사람과 제목은 목록처럼 암호화해서 보냄."""
        if not self.mail_known:   # 서버를 켜고 처음 받은 목록. 전에 아이패드에서 본 때까지는 본 것으로
            try:
                look = float(peek_secret('mail_look'))
            except ValueError:
                look = now
                write_secret('mail_look', '%d' % now)
            self.mail_shown = {self.mail_id(r) for r in rows if r['at'] <= look}
        fresh = [r for r in rows if r['unread'] and self.mail_id(r) not in self.mail_known and now - r['at'] < 900]
        if self.mail_known and not gap and fresh:
            box = seal(deck_key(), json.dumps({'from': fresh[0]['from'], 'subject': fresh[0]['subject'], 'n': len(fresh)}, ensure_ascii=False).encode())
            self.news = dict(box, id=secrets.token_hex(6), until=now + 45)
        self.mail_known |= {self.mail_id(r) for r in rows}

    def mail_fresh(self):
        """아이패드에서 아직 목록으로 안 본, 안 읽은 메일 수."""
        return sum(1 for r in self.mail.get('rows') or [] if r['unread'] and self.mail_id(r) not in self.mail_shown) if self.mail_unread() else 0

    def mail_looked(self):
        """사람이 아이패드에서 목록을 봄. 메일의 읽음 표시는 안 건드리고 탭 색만 바뀜."""
        with self.cv:
            if self.mail_fresh():
                self.mail_shown = {self.mail_id(r) for r in self.mail.get('rows') or []}
                write_secret('mail_look', '%d' % time.time())
                self.bump()

    def stats_moved(self, old, new):
        """CPU 같은 숫자는 눈에 띄게 바뀌었거나 30초가 지났을 때만 새로 보냄. 매번 보내면 아이패드가 쉬지 못함."""
        if old == new or self.here and time.time() - self.here > 600:
            return False
        if set(old) == set(new) and all(abs(old[k] - new[k]) < 10 for k in new) and time.time() - self.stats_at < 30:
            return False
        self.stats_at = time.time()
        return True

    def mail_unread(self):
        """안 읽은 메일 수. 썬더버드 소식이 끊겼으면 None."""
        return self.mail.get('unread') if time.time() - self.mail.get('seen', 0) < 200 else None

    def read_calendar(self):
        """캘린더를 10분마다 다시 받음. 주소는 STATE_DIR/calendar.url에만 있고 기록에 안 남김."""
        try:
            with open(os.path.join(STATE_DIR, 'calendar.url')) as f:
                url = f.read().strip()
        except OSError:
            url = ''
        if not url:
            new = {'ready': False}
        else:
            try:
                evs = lab_calendar.blocks(lab_calendar.fetch(url))
                new = {'ready': True, 'at': time.time(), 'error': ''}
            except lab_calendar.CalendarError as e:
                evs, new = self.cal_text, {'ready': True, 'at': self.cal.get('at', 0), 'error': str(e)}
                log('캘린더:', e)
        with self.cv:
            self.cal, self.cal_text, self.cal_made = new, evs if url else None, {}

    def jump_win(self, s, c):
        """세션을 윈도우의 클로드 앱에서 엶. 앱이 안 열면 윈도우의 브라우저로."""
        links, rid = dict(claude_jump.LINKS, **(c.get('app_links') or {})), s.get('remote')
        web = claude_jump.WEB.replace('{id}', rid) if rid else ''
        own = s.get('local') if s.get('host') == self.win.name else None
        if not rid and not own:
            return False, '%s에서 이 세션의 리모트를 켜야 윈도우에서 열 수 있어' % (s.get('host') or '리눅스 PC') if not s.get('closed') else '닫힌 세션은 리눅스에서 열어줘'
        if c.get('session_open') == 'web' and web:
            return self.win.ask({'do': 'url', 'url': web})
        return self.win.ask({'do': 'session', 'link': links['local'].replace('{id}', own) if own else links['remote'].replace('{id}', rid), 'web': web})

    def jump(self, sid, on='here'):
        with self.cv:
            s = self.sessions.get(sid) or self.closed.get(sid)
            s = dict(s) if s else None
            c = self.config or {}
        if not s:
            return False, '이미 닫힌 세션이야'
        if not self.jump_lock.acquire(timeout=6):
            return False, '앞에 누른 걸 여는 중이야'
        try:
            ok, msg = self.jump_win(s, c) if on == 'win' else claude_jump.go(s, c.get('session_open', 'app'), c.get('app_links'))
        finally:
            self.jump_lock.release()
        if ok and sid.startswith('link:'):
            self.note_opened({sid[5:]: time.time()})
        if ok:
            with self.cv:
                self.sel = sid if sid in self.sessions else None
                if self.sel:
                    self.seen(self.sessions[sid])
                self.bump()
        return ok, msg

    def claude_button(self, what, on='here'):
        if what == 'next':
            with self.cv:
                w = [(s['since'], k) for k, s in self.mine().items() if s['state'] == 'ask' or self.pending_for(k)]
                w.sort()
                ids = [k for _, k in w]
                if not ids:
                    return False, '지금 답을 기다리는 세션이 없어'
                sid = ids[(ids.index(self.sel) + 1) % len(ids)] if self.sel in ids else ids[0]
            return self.jump(sid, on)
        if what.startswith('answer'):
            with self.cv:
                sid, why = self.target()
                s = dict(self.sessions[sid]) if sid else None
            if not s:
                return False, why
            q = s['choices']
            seen = q and q['at']
            with self.jump_lock:
                self.look_asked()
                if q and (q['at'] != seen or time.time() - q['moved'] < 0.8):   # 두 번 눌려서 다음 질문까지 답하는 걸 막음
                    return False, '다음 질문으로 넘어갔어. 보기를 보고 눌러줘'
                last = claude_jump.step(q)[3] if q else True
                ok, msg = claude_jump.answer(s, int(what[-1]))
                if q and ok and last is False:
                    q['at'], q['moved'] = q['at'] + 1, time.time()
                elif q and not ok and last and len(q['n']) > 1 and msg.startswith('번호가 안'):
                    q['lost'] = True   # 제출했는데 안 끝남. 어느 질문인지 모름
            with self.cv:
                if ok and last and sid in self.sessions and self.sessions[sid]['state'] == 'ask':
                    self.set_state(self.sessions[sid], 'working', '%s번으로 답함' % what[-1])
                    self.sessions[sid]['at'] = time.time()
                self.bump()
            return ok, s['name'] + '에 %s번으로 답했어' % what[-1] if ok else msg
        if what == 'talk':
            r = self.talk(on)
            if r:
                return r
        with self.cv:
            s = self.sessions.get(self.sel)
            s = dict(s) if s else None
        if not s:
            return False, '먼저 세션 버튼을 눌러줘'
        if s['host']:
            return False, '%s 세션이라 앱에서 해줘' % s['host']
        if what == 'stop':
            with self.cv:
                busy = s['state'] in ('working', 'ask') or bool(self.pending_for(s['id']))
            if not busy:
                return False, s['name'] + ' 세션은 지금 하는 작업이 없어'
        with self.jump_lock:
            ok, msg = claude_jump.stop(s) if what == 'stop' else claude_jump.send_key(s, 'space')
        if not ok and what == 'talk' and '터미널' in msg:
            msg = '클로드 앱을 먼저 앞에 띄우고 눌러줘'
        return ok, '' if ok else msg

    @staticmethod
    def set_state(s, state, detail=''):
        if s['state'] != state:
            s['since'] = time.time()
        s['choices'] = None
        s['state'], s['detail'] = state, visible(detail)[:120]

    def event(self, d):
        name = d.get('hook_event_name')
        known = self.sessions.get(str(d.get('session_id') or ''))
        talk = claude_jump.talk_of(d.get('session_id'), d.get('_remote') or known and known['remote']) if not (known and known['typed']) or name == 'UserPromptSubmit' else None
        at = float(d.get('_at') or time.time())
        with self.cv:
            sid = str(d.get('session_id') or '')[:80]
            if name == 'SessionEnd':
                self.sessions.pop(sid, None)
                self.drop_requests(sid)
                self.bump()
                return
            s = self.session(d)
            if s is None or at < s['at']:
                return  # 늦게 도착한 옛 소식
            s['at'] = at
            self.learn(s, talk)
            if name == 'SessionStart':
                if d.get('source') != 'compact':
                    self.set_state(s, 'idle')
            elif name == 'UserPromptSubmit':
                self.set_state(s, 'working')
            elif name == 'PreToolUse':
                tool = str(d.get('tool_name') or '')
                if tool in ('AskUserQuestion', 'ExitPlanMode'):
                    self.set_state(s, 'ask', '터미널에서 답해줘')
                    s['choices'] = self.choices(tool, d.get('_ask'))
                    if s['choices'] and not s['choices']['multi'][0]:
                        s['detail'] = '번호로 답할 수 있어'
                else:
                    ti = d.get('tool_input') if isinstance(d.get('tool_input'), dict) else {}
                    self.set_state(s, 'working', str(ti.get('description') or tool))
            elif name in ('PostToolUse', 'PostToolUseFailure'):
                self.set_state(s, 'working', s['detail'] if s['state'] == 'working' else '')
            elif name in ('Stop', 'StopFailure', 'Interrupt'):
                self.drop_requests(sid)
                bg = d.get('background_tasks')
                if name == 'StopFailure':
                    self.set_state(s, 'error', '오류로 멈춤')
                elif name == 'Interrupt':
                    self.set_state(s, 'idle', '중단함')
                elif isinstance(bg, list) and bg:
                    self.set_state(s, 'working', '뒤에서 %d개 실행 중' % len(bg))
                else:
                    self.set_state(s, 'done')
            elif name == 'Notification':
                t = d.get('notification_type')
                if t == 'permission_prompt' and s['state'] != 'ask' and not self.pending_for(sid):
                    self.set_state(s, 'ask', '터미널에서 허용 대기')
                elif t in ('elicitation_dialog', 'elicitation_url_dialog'):
                    self.set_state(s, 'ask', '터미널에서 답해줘')
                elif t == 'idle_prompt' and s['state'] == 'working':
                    self.set_state(s, 'done')
            self.bump()

    @staticmethod
    def choices(tool, q):
        """질문의 보기. 번호 버튼에 보여주고, 없는 번호를 막는 데 씀."""
        if tool == 'ExitPlanMode':
            return {'n': [3], 'multi': [False], 'labels': [[]], 'at': 0, 'moved': 0, 'lost': False}
        try:
            ns = [int(x) for x in q['n']]
            multi, labels = q['multi'], q['labels']
            if not isinstance(multi, list):   # 플러그인 0.2.0은 첫 질문의 보기만 보냄
                multi, labels = [bool(multi)] * len(ns), [labels] + [[]] * (len(ns) - 1)
            labels = [[visible(str(x))[:40] for x in row][:4] for row in labels]
            return {'n': ns, 'multi': multi, 'labels': labels, 'at': 0, 'moved': 0, 'lost': False} if ns and len(ns) == len(multi) == len(labels) else None
        except (TypeError, KeyError, ValueError):
            return None

    def pending_for(self, sid):
        return [r for r in self.requests.values() if r['sid'] == sid and r['decision'] is None]

    def drop_requests(self, sid):
        for r in self.pending_for(sid):
            r['decision'] = 'gone'

    def permission(self, d, alive):
        """허용 요청 하나를 아이패드에 띄우고 답을 기다림. allow, deny, None(터미널에서) 중 하나."""
        tool = str(d.get('tool_name') or '')
        with self.cv:
            known = self.sessions.get(str(d.get('session_id') or ''))
        talk = claude_jump.talk_of(d.get('session_id'), d.get('_remote') or known and known['remote'])
        with self.cv:
            s = self.session(d)
            if s is not None:
                self.learn(s, talk)
                if not s['typed']:
                    return None   # 자동으로 도는 세션의 요청은 아이패드에 안 띄움
            wait = int((self.config or {}).get('approve_wait', 120))
            if s is not None:
                s['at'] = max(s['at'], float(d.get('_at') or time.time()))
            if s is None or tool in ('AskUserQuestion', 'ExitPlanMode') or wait <= 0 or not self.watching():
                if s is not None:
                    q = s['choices']
                    self.set_state(s, 'ask', '터미널에서 답해줘')
                    s['choices'] = q if tool in ('AskUserQuestion', 'ExitPlanMode') else None
                    self.bump()
                return None
            note, body, extra, cut = describe(tool, d.get('tool_input'))
            rid = secrets.token_hex(8)
            r = {'id': rid, 'sid': s['id'], 'tool': visible(tool)[:80], 'note': note, 'body': body, 'extra': extra,
                 'cut': cut, 'cwd': visible(str(d.get('cwd') or ''))[:200], 'agent': visible(str(d.get('agent_type') or ''))[:40],
                 'until': time.time() + wait, 'decision': None}
            self.requests[rid] = r
            self.set_state(s, 'ask', tool)
            self.bump()
            try:
                while r['decision'] is None and time.time() < r['until']:
                    if not alive():
                        r['decision'] = 'gone'
                        break
                    if not self.watching():
                        break
                    self.cv.wait(0.5)
            finally:
                del self.requests[rid]
                dec = r['decision'] if r['decision'] in ('allow', 'deny') else None
                if not self.pending_for(s['id']):
                    if dec:
                        self.set_state(s, 'working')
                    elif r['decision'] != 'gone':
                        self.set_state(s, 'ask', '터미널에서 답해줘')
                    s['at'] = max(s['at'], time.time())
                self.bump()
            return dec

    def decide(self, rid, what):
        with self.cv:
            r = self.requests.get(rid)
            if r is None or r['decision'] is not None:
                return False
            if what == 'allow' and r['cut']:
                return False  # 전부 못 보여준 건 여기서 허용 못 함
            if what not in ('allow', 'deny', 'terminal'):
                return False
            r['decision'] = what
            self.cv.notify_all()
            return True

    def prune(self):
        with self.cv:
            gone = [k for k, s in self.sessions.items()
                    if (s['pid'] and not os.path.exists('/proc/%d' % s['pid'])) or time.time() - s['seen'] > 43200]
            for k in gone:
                self.drop_requests(k)
                del self.sessions[k]
            if self.sel not in self.sessions:
                self.sel = None
            if gone:
                self.bump()

    def snapshot(self):
        now, on = time.time(), self.on()
        here = (self.config or {}).get('pc_name', '')
        ses = []
        for s in self.mine().values():
            st = 'ask' if self.pending_for(s['id']) else s['state']
            ses.append({'id': s['id'], 'name': s['name'], 'state': st, 'detail': s['detail'], 'born': s['born'], 'host': s['host'], 'pc': s['host'] or here, 'sel': s['id'] == self.sel,
                        'since': round(now - (s['typed'] if st == 'idle' else s['since'])), 'quiet': round(now - s['seen'])})
        ses.sort(key=lambda x: (x['born'], x['id']))
        by = {s['id']: s for s in ses}
        slots = [by.get(k) or (dict({x: self.closed[k][x] for x in ('id', 'name')}, state='link' if self.closed[k].get('link') else 'closed',
                                    host=self.closed[k].get('host', ''), pc=self.closed[k].get('host', '') if self.closed[k].get('link') else here, since=round(now - self.used[k]) if k in self.used else None, sel=False)
                               if k in self.closed else None) for k in self.slots]
        aim = self.target()[0]
        ans = None
        if aim:
            q = self.sessions[aim]['choices']
            n, labels, multi, _ = claude_jump.step(q) if q else (4, [], False, True)
            many = q and len(q['n']) > 1 and not q['lost']
            ans = {'name': self.sessions[aim]['name'], 'n': n, 'labels': labels, 'step': '' if not many else '%d/%d' % (q['at'] + 1, len(q['n'])) if q['at'] < len(q['n']) else '끝'}
        names = {s['id']: s['name'] for s in self.sessions.values()}
        req = [dict({k: r[k] for k in ('id', 'tool', 'note', 'body', 'extra', 'cut', 'cwd', 'agent')},
                    session=names.get(r['sid'], ''), left=max(0, round(r['until'] - now)))
               for r in self.requests.values() if r['decision'] is None]
        pages, first = [], 0
        for pi, p in enumerate((self.config or {}).get('pages', [])):
            bs = []
            for bi, b in enumerate(p['buttons']):
                if not b:
                    bs.append(None)
                    continue
                o = {'label': b['label'], 'icon': b.get('icon', ''), 'color': b.get('color', ''),
                     'confirm': bool(b.get('confirm')), 'kind': next(k for k in ACTIONS if k in b)}
                if 'view' in b:
                    o['view'] = b['view']
                if 'show' in b:
                    o['show'] = b['show']
                if str(b.get('claude', '')).startswith('answer'):
                    o['answer'] = int(b['claude'][-1])
                if b.get('claude') == 'talk' and self.talking:
                    o['live'] = '듣는 중'
                if on == 'win' and not {'claude', 'view', 'show'} & set(b):
                    if not windows_pc.act(b)[0]:
                        o['no'] = '윈도우에서 안 됨'
                elif on == 'here' and (pi, bi) in self.missing:
                    o['missing'] = self.missing[(pi, bi)]
                bs.append(o)
            pages.append({'name': p.get('name', str(pi + 1)), 'buttons': bs, 'sessions': p.get('sessions', 0), 'first': first, 'calendar': bool(p.get('calendar')), 'mail': bool(p.get('mail')), 'icon': str(p.get('icon') or '')})
            first += p.get('sessions', 0)
        news = {k: v for k, v in self.news.items() if k != 'until'} if self.news and self.news['until'] > now else None
        return {'v': self.version, 'now': now, 'fresh': self.mail_fresh(), 'mailv': self.mail_v, 'news': news, 'mem': self.mem, 'sessions': ses, 'slots': slots, 'sorted': round(now - self.sorted), 'answer': ans, 'requests': req, 'pages': pages,
                'pc': {'mode': self.pc_mode, 'now': on, 'up': self.win.alive(), 'locked': self.win.locked, 'here': here, 'win': self.win.name} if self.paired else None,
                'stats': self.win.stats if on == 'win' and self.win.alive() else self.stats, 'usage': self.usage or {}, 'unread': self.mail_unread(), 'away': round(now - self.here) if self.here else None, 'error': self.config_error, 'build': self.build}


HUB = Hub()


# ---------------------------------------------------------------- PC 상태

def cpu_times():
    with open('/proc/stat') as f:
        v = [int(x) for x in f.readline().split()[1:9]]
    return sum(v), v[3] + v[4]


def gpu_stats():
    if not shutil.which('nvidia-smi'):
        return None
    try:
        r = run_wait(['nvidia-smi', '--query-gpu=utilization.gpu,temperature.gpu,memory.used,memory.total',
                      '--format=csv,noheader,nounits'], 4)
        u, t, mu, mt = [float(x) for x in r.stdout.decode().splitlines()[0].split(',')]
        return {'gpu': round(u), 'temp': round(t), 'vram': round(100 * mu / mt)}
    except (OSError, ValueError, IndexError, subprocess.SubprocessError, ZeroDivisionError):
        return None


def number(v, lo=0.0, hi=1000.0):
    return isinstance(v, (int, float)) and not isinstance(v, bool) and lo <= v <= hi


def epoch(v):
    """초, 밀리초, ISO 글자 중 아무거나 초로. 모르면 0."""
    if number(v, 1, 1e14):
        return v / 1000 if v > 1e11 else v
    return claude_jump.stamp(v) if isinstance(v, str) and v else 0


USAGE_NAME = {'weekly': '이번 주 전체', 'opusWeekly': '이번 주 Opus', 'sonnetWeekly': '이번 주 Sonnet',
              'monthly': '이번 달', 'extraUsage': '추가 사용'}


def hud_usage():
    """oh-my-claudecode 상태줄이 저장해 둔 사용량. 숫자와 초기화 시각만 꺼내고 나머지(계정 표시 등)는 안 건드림."""
    path = os.path.join(claude_jump.claude_dir(), 'plugins', 'oh-my-claudecode', '.usage-cache-anthropic.json')
    try:
        with open(path, encoding='utf-8') as f:
            c = json.load(f)
        v = c.get('data')
        if c.get('source') not in (None, 'anthropic') or not isinstance(v, dict):
            return None
    except (OSError, ValueError, AttributeError):
        return None
    now, rows = time.time(), []

    def add(name, used, reset):
        reset = epoch(reset)
        if number(used) and not (reset and reset < now):
            rows.append({'name': str(name)[:24], 'used': round(used), 'reset': round(reset)})
    keys = [k[:-7] for k in v if k.endswith('Percent')]
    for k in sorted(keys, key=lambda k: list(USAGE_NAME).index(k) if k in USAGE_NAME else 99):
        if k in USAGE_NAME:
            add(USAGE_NAME[k], v[k + 'Percent'], v.get(k + 'ResetsAt'))
    for b in v.get('scopedWeeklyBuckets') or []:
        if isinstance(b, dict):
            add('이번 주 ' + visible(str(b.get('label') or b.get('id') or '모델')), b.get('percent'), b.get('resetsAt'))
    at = epoch(c.get('lastSuccessAt')) or (0 if c.get('error') else epoch(c.get('timestamp')))
    return (rows[:7], round(at)) if rows else None


def own_usage():
    path = os.path.join(STATE_DIR, 'usage.json')
    try:
        with open(path) as f:
            d = json.load(f)
        rows = [{'name': n, 'used': round(d[k]['used_percentage']), 'reset': round(d[k]['resets_at'])}
                for k, n in (('seven_day', '이번 주 전체'),) if isinstance(d.get(k), dict)
                and number(d[k].get('used_percentage')) and number(d[k].get('resets_at'), time.time(), 1e12)]
        return (rows, round(os.path.getmtime(path))) if rows else None
    except (OSError, ValueError, AttributeError, TypeError):
        return None


def far_loop():
    """config의 machines마다 연결 하나씩. 아이패드를 안 볼 때는 끊어 둠. 꺼진 컴퓨터가 있어도 버튼판은 안 느려짐."""
    busy = {}

    def one(name, host):
        again, tries, was = 0.0, 0, True
        while busy.get(name) == host:
            now = HUB.watching()
            if now and not was and tries:   # 아이패드를 다시 켰으면 오래 안 기다리고 한 번 해 봄
                again, tries = min(again, time.time() + 3), min(tries, 1)
            was = now
            if not now or time.time() < again:
                time.sleep(1)
                continue
            seen, good = [time.time()], []

            def alive():
                if HUB.watching():
                    seen[0] = time.time()
                return busy.get(name) == host and time.time() - seen[0] < 120
            try:
                why = other_pc.watch(host, lambda rows: (good.append(1) if not good else None, HUB.far_rows(name, rows)), alive)
            except Exception as e:
                why = '읽기 오류 (%s)' % type(e).__name__
            if why:
                HUB.far_lost(name, why)
                tries = 1 if good else tries + 1
                again = time.time() + other_pc.pause(why, tries)
        HUB.far_lost(name, '설정에서 뺌')
    while True:
        want = {str(m['name']).strip(): m for m in (HUB.config or {}).get('machines', [])}
        for k in [k for k in busy if want.get(k) != busy[k]]:
            del busy[k]
        for k, h in want.items():
            if k not in busy:
                busy[k] = h
                threading.Thread(target=one, args=(k, h), daemon=True).start()
        time.sleep(2)


def calendar_loop():
    while True:
        try:
            if time.time() >= HUB.cal_next and (HUB.watching() or time.time() - HUB.cal_look < 30):
                HUB.read_calendar()
                HUB.cal_next = time.time() + (600 if HUB.cal.get('ready') and not HUB.cal.get('error') else 60 if HUB.cal.get('ready') else 5)
        except Exception as e:
            log('캘린더 읽기 오류:', type(e).__name__)   # 내용이 기록에 안 남게 종류만
            HUB.cal_next = time.time() + 120
        time.sleep(1)


def feel_loop():
    """어느 PC를 만지고 있는지. 윈도우가 붙어 있으면 자주 봐서 바로 넘어가게."""
    while True:
        try:
            HUB.paired = bool(peek_secret('win.key'))
            if HUB.watching():
                HUB.feel()
            late = HUB.mail_unread() is None
            if late != HUB.mail_late:   # 썬더버드 소식이 끊기거나 다시 옴
                with HUB.cv:
                    HUB.mail_late = late
                    HUB.bump()
            if HUB.win.seen and not HUB.win.alive() and (HUB.far.get(HUB.win.name) or {}).get('ok'):
                HUB.far_lost(HUB.win.name, '윈도우가 끊김')
        except Exception as e:
            log('사람 있는지 보기 오류:', type(e).__name__)
        time.sleep(0.5 if HUB.win.alive() else 2)


def background():
    last = None
    n = 0
    while True:
        try:
            HUB.reload_config()
            HUB.prune()
            HUB.read_mem()
            if HUB.watching():
                HUB.look_asked()
            if HUB.watching() and n % 2 == 1:
                HUB.poll_sessions()
                HUB.place()
                HUB.look()
                HUB.look_links()
                HUB.read_usage()
            if HUB.watching() and n % 2 == 0:
                st = {}
                now = cpu_times()
                if last and now[0] > last[0]:
                    st['cpu'] = round(100 * (1 - (now[1] - last[1]) / (now[0] - last[0])))
                last = now
                with open('/proc/meminfo') as f:
                    mi = dict((ln.split(':')[0], int(ln.split()[1])) for ln in f if ':' in ln)
                st['ram'] = round(100 * (1 - mi['MemAvailable'] / mi['MemTotal']))
                st.update(gpu_stats() or {})
                with HUB.cv:
                    if HUB.on() == 'win' and HUB.win.alive():
                        HUB.stats = st   # 지금은 윈도우 것을 보여주는 중
                    elif HUB.stats_moved(HUB.stats, st):
                        HUB.stats = st
                        HUB.bump()
        except Exception as e:  # 상태 표시가 서버를 죽이면 안 됨
            log('상태 읽기 오류:', repr(e))
        n += 1
        time.sleep(2)


# ---------------------------------------------------------------- 서명 확인

class Nonces:
    def __init__(self):
        self.lock = threading.Lock()
        self.seen = {}

    def fresh(self, n):
        now = time.time()
        with self.lock:
            if len(self.seen) > 5000:
                self.seen = {k: t for k, t in self.seen.items() if now - t < 2 * CLOCK_SKEW + 5}
            if n in self.seen and now - self.seen[n] < 2 * CLOCK_SKEW + 5:
                return False
            self.seen[n] = now
            return True


NONCES = Nonces()


def sign(key, path, ts, nonce, body):
    msg = '\n'.join([path, ts, nonce, hashlib.sha256(body).hexdigest()])
    return hmac.new(key.encode(), msg.encode(), hashlib.sha256).hexdigest()


class Handler(BaseHTTPRequestHandler):
    protocol_version = 'HTTP/1.1'
    server_version = 'deck'
    sys_version = ''
    timeout = 75

    def log_message(self, *a):
        pass

    def send(self, code, body=b'', ctype='application/json', extra=()):
        if isinstance(body, (dict, list)):
            body = json.dumps(body, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header('Content-Type', ctype)
        self.send_header('Content-Length', str(len(body)))
        self.send_header('Cache-Control', 'no-store')
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.send_header('Referrer-Policy', 'no-referrer')
        self.send_header('X-Frame-Options', 'DENY')
        for k, v in extra:
            self.send_header(k, v)
        self.end_headers()
        if self.command != 'HEAD':
            self.wfile.write(body)

    def peer(self):
        ip = ipaddress.ip_address(self.client_address[0])
        return getattr(ip, 'ipv4_mapped', None) or ip

    def allowed(self):
        ip = self.peer()
        return ip.is_loopback or any(ip in n for n in (HUB.config or {}).get('_allow', []))

    def refuse(self):
        log('막음:', self.client_address[0], self.path[:60])
        self.close_connection = True
        self.send(403, {'error': 'not allowed'})

    def do_GET(self):
        if not self.allowed():
            return self.refuse()
        path = self.path.split('?')[0]
        if path not in STATIC:
            return self.send(404, {'error': 'not found'})
        name, ctype = STATIC[path]
        with open(os.path.join(WEB, name), 'rb') as f:
            data = f.read()
        csp = ("default-src 'none'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self'; "
               "connect-src 'self'; media-src data:; frame-src http: https:; base-uri 'none'; form-action 'none'")
        self.send(200, data, ctype, [('Content-Security-Policy', csp)])

    do_HEAD = do_GET

    def do_POST(self):
        if not self.allowed():
            return self.refuse()
        try:
            n = int(self.headers.get('Content-Length', '0'))
        except ValueError:
            n = -1
        if n < 0 or n > 4_000_000:
            self.close_connection = True
            return self.send(413, {'error': 'too big'})
        body = self.rfile.read(n)
        if self.path.startswith('/hook/'):
            return self.hook(body)
        h = self.headers
        ts, nonce, sig = h.get('X-Deck-Time', ''), h.get('X-Deck-Nonce', ''), h.get('X-Deck-Sig', '')
        pc = self.path.startswith('/pc/')
        k = self.server.deck_key if not pc else peek_secret('win.key') or secrets.token_hex(16)   # 윈도우용 코드로는 아이패드 일을 못 하고, 거꾸로도 못 함
        good = hmac.compare_digest(sign(k, self.path, ts, nonce, body).encode(), sig.encode('utf-8', 'replace'))
        if not good:
            time.sleep(0.3)
            return self.send(401, {'error': 'key', 'now': time.time()})
        try:
            late = abs(time.time() - float(ts)) > CLOCK_SKEW
        except ValueError:
            late = True
        if late:  # 아이패드 시계가 다르면 now를 보고 맞춰서 다시 보냄
            return self.send(401, {'error': 'time', 'now': time.time()})
        if len(nonce) < 12 or not NONCES.fresh(nonce):
            return self.send(401, {'error': 'replay', 'now': time.time()})
        try:
            d = json.loads(body or b'{}')
            assert isinstance(d, dict)
            if pc:
                d = json.loads(unseal(k, d, 'pc-up'))
                assert isinstance(d, dict)
        except (ValueError, AssertionError, KeyError):
            return self.send(400, {'error': 'json'})
        if pc:
            return self.send(200, seal(k, json.dumps(dict(self.pc(d), re=nonce), ensure_ascii=False).encode(), 'pc-down'))
        on = d.get('pc') if HUB.paired and d.get('pc') in ('here', 'win') else HUB.on()   # 아이패드에 보이던 PC로. 누르는 순간 바뀌어도 엉뚱한 데로 안 감
        if self.path == '/api/pc':
            m = d.get('mode')
            if m in ('here', 'win', 'auto'):
                with HUB.cv:
                    HUB.pc_mode = m
                    HUB.bump()
                write_secret('pc_mode', m)
                log('PC 고르기:', m)
            return self.send(200, {'ok': m == HUB.pc_mode})
        if self.path == '/api/state':
            return self.api_state(d)
        if self.path == '/api/press':
            return self.api_press(d, on)
        if self.path == '/api/jump':
            ok, msg = HUB.jump(str(d.get('id') or '')[:80], on)
            log('세션 열기:', 'OK' if ok else '실패', msg)
            return self.send(200, {'ok': ok, 'msg': msg})
        if self.path == '/api/sort':
            if not d.get('auto') or time.time() - HUB.sorted >= SORT_EVERY:   # 아이패드가 두 대여도 자동은 한 번만
                HUB.place(True)
            return self.send(200, {'ok': True})
        if self.path == '/api/decide':
            ok = HUB.decide(str(d.get('id')), d.get('decision'))
            log('허용 요청:', d.get('decision'), '' if ok else '(이미 끝난 요청)')
            return self.send(200, {'ok': ok})
        if self.path == '/api/calendar':
            HUB.cal_look = time.time()
            if d.get('again') and time.time() - HUB.cal.get('at', 0) > 20:
                HUB.cal_next = 0.0
            if d.get('open'):
                ok, msg = open_page(CAL_WEB, on)
                return self.send(200, {'ok': ok, 'msg': msg})
            return self.send(200, HUB.calendar_days(d.get('from'), d.get('days', 7)))
        if self.path == '/api/mail':
            if d.get('open'):
                ok, msg = open_page(MAIL_WEB, on)
                return self.send(200, {'ok': ok, 'msg': msg})
            with HUB.cv:
                m = dict(HUB.mail, v=HUB.mail_v)
            if d.get('seen'):
                HUB.mail_looked()
            m['ago'] = round(time.time() - m['seen']) if m.get('seen') else None
            m['set'] = os.path.exists(os.path.join(STATE_DIR, 'mail.key'))
            m.pop('seen', None)
            return self.send(200, seal(self.server.deck_key, json.dumps(m, ensure_ascii=False).encode()))
        if self.path == '/api/memo':
            return self.api_memo(d)
        if self.path == '/api/memo_open':
            ok, msg = open_memo(expand(HUB.config['memo_dir']))
            if ok and on == 'win':
                msg = '메모는 리눅스 PC에 있어서 거기서 열었어'
            return self.send(200, {'ok': ok, 'msg': msg})
        self.send(404, {'error': 'not found'})

    def pc(self, d):
        """윈도우 PC가 하는 말. 받은 것은 상태로만 쓰고, 여기서 실행하는 것은 없음."""
        w = HUB.win
        if self.path == '/pc/wait':
            return {'cmd': w.take(self.gone)}
        if self.path == '/pc/done':
            w.finish(d)
            return {}
        if self.path == '/pc/here':
            was = w.name
            if w.hear(d, {str(m['name']).strip() for m in (HUB.config or {}).get('machines', [])}):
                log('윈도우 PC 붙음:', w.name)
                HUB.paired = True
            if was != w.name and was in HUB.far:
                HUB.far_lost(was, '이름이 바뀜')
            HUB.who()
        if self.path == '/pc/rows':
            st = {k: round(v) for k, v in (d.get('stats') or {}).items() if k in ('cpu', 'ram', 'gpu', 'temp') and number(v)}
            with HUB.cv:
                if HUB.on() != 'win':
                    w.stats = st
                elif HUB.stats_moved(w.stats, st):
                    w.stats = st
                    HUB.bump()
            try:
                HUB.far_rows(w.name, other_pc.clean(dict(d, now=time.time())))
            except (ValueError, TypeError, KeyError, AttributeError):
                pass
        return {'look': HUB.watching(), 'mine': HUB.pc_auto == 'win'}

    def api_memo(self, d):
        try:
            ok, msg = save_memo(expand(HUB.config['memo_dir']), d)
        except OSError as e:
            ok, msg = False, 'PC에 저장 못 했어 (%s)' % (e.strerror or type(e).__name__)
        log('메모:', d.get('kind'), 'OK' if ok else '실패 ' + msg)
        self.send(200, {'ok': ok, 'msg': msg})

    def gone(self):
        """상대가 연결을 끊었는지."""
        try:
            r, _, _ = select.select([self.connection], [], [], 0)
            return bool(r) and self.connection.recv(1, socket.MSG_PEEK) == b''
        except OSError:
            return True

    def api_state(self, d):
        have = d.get('v')
        end = time.time() + 40
        with HUB.cv:
            HUB.polling += 1
            HUB.last_poll = time.time()
            try:
                while HUB.version == have and time.time() < end:
                    HUB.cv.wait(2)
                    if self.gone():
                        self.close_connection = True
                        return
                if HUB.version == have and d.get('short'):   # 바뀐 게 없으면 짧게
                    snap = {'same': True, 'v': have, 'now': time.time(), 'away': round(time.time() - HUB.here) if HUB.here else None}
                else:
                    snap = HUB.snapshot()
            finally:
                HUB.polling -= 1
            HUB.last_poll = time.time()
        self.send(200, snap)

    def api_press(self, d, on):
        try:
            pi, bi = d['page'], d['button']
            assert type(pi) is int and type(bi) is int and pi >= 0 and bi >= 0
            b = HUB.config['pages'][pi]['buttons'][bi]
            assert b and b['label'] == d.get('label')  # 그새 설정이 바뀌었으면 엉뚱한 걸 누르지 않게
        except (KeyError, IndexError, AssertionError, TypeError):
            return self.send(200, {'ok': False, 'msg': '버튼이 바뀌었어, 다시 눌러줘'})
        ok, msg = press(b, on)
        log('버튼:', b['label'], '(윈도우)' if on == 'win' else '', 'OK' if ok else '실패 ' + msg)
        self.send(200, {'ok': ok, 'msg': msg})

    def hook(self, body):
        want = 'Bearer ' + (self.server.hook_key if self.path != '/hook/mail' else peek_secret('mail.key') or secrets.token_hex(16))
        if not self.peer().is_loopback or not hmac.compare_digest(
                self.headers.get('Authorization', '').encode('utf-8', 'replace'), want.encode()):
            return self.send(401, {'error': 'hook key'})
        try:
            d = json.loads(body)
            assert isinstance(d, dict)
        except (ValueError, AssertionError):
            return self.send(400, {'error': 'json'})
        if self.path == '/hook/mail':
            HUB.take_mail(d)
            return self.send(200, {})
        if self.path == '/hook/event':
            HUB.event(d)
            return self.send(200, {})
        if self.path == '/hook/permission':
            dec = HUB.permission(d, lambda: not self.gone())
            try:
                self.send(200, {'decision': dec})
            except OSError:
                self.close_connection = True
            return
        self.send(404, {'error': 'not found'})


class Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def handle_error(self, request, client_address):
        e = sys.exc_info()[1]
        if not isinstance(e, (ConnectionError, TimeoutError, socket.timeout)):
            log('요청 처리 오류:', repr(e))


# ---------------------------------------------------------------- 명령

def lan_ips(conf):
    out = []
    try:
        r = run_wait(['hostname', '-I'])
        for a in r.stdout.decode().split():
            try:
                ip = ipaddress.ip_address(a)
            except ValueError:
                continue
            if any(ip in n for n in conf['_allow']) and not ip.is_loopback:
                out.append(a)
    except (OSError, subprocess.SubprocessError):
        pass
    return out


def print_qr(text):
    try:
        from qrcodegen import QrCode
    except ImportError:
        return
    q = QrCode.encode_text(text, QrCode.Ecc.LOW)
    n = q.get_size()
    for y in range(-4, n + 4, 2):
        line = ''
        for x in range(-4, n + 4):
            a, b = q.get_module(x, y), q.get_module(x, y + 1)
            line += {(0, 0): '█', (0, 1): '▀', (1, 0): '▄', (1, 1): ' '}[(int(a), int(b))]
        print('\033[97;40m' + line + '\033[0m')


def pair(conf):
    key = deck_key()
    host = socket.gethostname().split('.')[0]
    urls = ['http://%s.local:%d/#k=%s' % (host, conf['port'], key)]
    urls += ['http://%s:%d/#k=%s' % (ip, conf['port'], key) for ip in lan_ips(conf)]
    if len(urls) == 1:
        print('주의: 이 PC 주소가 config.json의 allow 안에 없어. 아이패드가 못 들어와.\n')
    print('아이패드 카메라로 찍어서 Safari로 열어. 이 QR이 열쇠라서 남한테 보여주지 마.\n')
    print_qr(urls[0])
    print('\n' + urls[0])
    if len(urls) > 1:
        print('\n위 주소가 안 열리면 이걸로 (PC의 IP가 바뀌면 다시 해야 함)\n')
        for u in urls[1:]:
            print_qr(u)
            print('\n' + u)
    print('\n연결 키를 직접 넣을 때: ' + ' '.join(key[i:i + 4] for i in range(0, 24, 4)))


def pair_windows(conf, off):
    """윈도우에서 넣을 연결 코드. 아이패드 키와 따로라서 이것만 끊을 수 있음."""
    if off:
        try:
            os.unlink(os.path.join(STATE_DIR, 'win.key'))
        except FileNotFoundError:
            pass
        print('윈도우 연결을 끊었어. 다시 붙이려면 python3 deck.py windows')
        return 0
    k = peek_secret('win.key') or write_secret('win.key', new_deck_key())
    ips = lan_ips(conf)
    if not ips:
        print('주의: 이 PC 주소가 config.json의 allow 안에 없어. 윈도우가 못 들어와.\n')
    print('윈도우에서 start.cmd를 켜고 이 두 가지를 넣어줘. 코드는 비밀번호 같은 거라 채팅에는 붙이지 마.\n')
    for ip in ips or ['이 PC의 IP']:
        print('  주소  %s:%d' % (ip, conf['port']))
    print('  코드  ' + ' '.join(k[i:i + 4] for i in range(0, 24, 4)))
    print('\n윈도우 PC의 주소도 allow 안에 있어야 해: ' + ', '.join(map(str, conf['_allow'])))
    return 0


def set_calendar():
    """캘린더의 비공개 주소를 받아 저장. 치는 글자는 화면에 안 보이고, 확인되기 전에는 저장 안 함."""
    print('구글 캘린더의 "iCal 형식의 비공개 주소"를 붙여 넣고 Enter. 화면에는 안 보여.')
    print('비밀번호 같은 거라서 채팅이나 메신저에는 붙이지 마.')
    url = getpass.getpass('주소: ').strip()
    try:
        days, odd = lab_calendar.agenda(lab_calendar.fetch(url))
    except lab_calendar.CalendarError as e:
        print('저장 안 했어:', e)
        if str(e) == '주소 모양이 달라':
            print('https://calendar.google.com/calendar/ical/ 로 시작하고 .ics로 끝나는 주소여야 해.')
        elif '공개 주소야' in str(e) and '비공개' not in str(e):
            print('비공개 주소는 가운데가 private-로 시작해. 설정 화면의 "캘린더 통합"에서 "iCal 형식의 비공개 주소"라고 적힌 칸을 복사해줘.')
            print('그 칸이 없으면 네 계정에 권한이 없는 거야. 캘린더 주인한테 부탁해야 해.')
        return 1
    write_secret('calendar.url', url)
    print('됐어. 앞으로 7일에 일정 %d개를 읽었어. 아이패드의 캘린더 버튼을 눌러봐.' % sum(len(d['items']) for d in days))
    return 0


def show_usage():
    r = hud_usage()
    print('상태줄(HUD)이 저장해 둔 값:' if r else '상태줄(HUD)이 저장해 둔 값은 없어.')
    if not r:
        r = own_usage()
        print('bin/statusline.py가 적은 값:' if r else 'bin/statusline.py가 적은 값도 없어. README의 사용량 부분을 봐줘.')
    if not r:
        return 1
    clock = lambda t: time.strftime('%m-%d %H:%M', time.localtime(t))
    for x in r[0]:
        print(' - %s %d%%%s' % (x['name'], x['used'], ', %s 초기화' % clock(x['reset']) if x['reset'] else ''))
    print('읽은 때:', clock(r[1]) if r[1] else '모름')
    try:   # 아직 이름을 모르는 값이 있으면 이름만 알려줌
        with open(os.path.join(claude_jump.claude_dir(), 'plugins', 'oh-my-claudecode', '.usage-cache-anthropic.json'), encoding='utf-8') as f:
            v = json.load(f)['data']
        more = sorted(k for k in v if re.match(r'^[A-Za-z]{1,40}$', k) and (k.startswith(('extraUsage', 'enterprise')) or k.endswith('Percent') and k[:-7] not in USAGE_NAME))
        if more:
            print('화면에 안 넣은 값의 이름:', ', '.join(more))
    except (OSError, ValueError, KeyError, TypeError):
        pass
    return 0


def add_machine(kind, args):
    """다른 컴퓨터나 도커 컨테이너를 등록. 정말 읽히는지 먼저 해 보고, 되면 config.json에 한 줄 넣음.
    끝에 '나중에'를 붙이면 꺼져 있어도 등록해 두고, 켜지면 나옴."""
    later = '나중에' in args or 'later' in args
    args = [a for a in args if a not in ('나중에', 'later')] + ['', '', '']
    m = {'name': args[0].strip(), kind: args[1]}
    if kind == 'docker' and args[2]:
        m['user'] = args[2]
    if other_pc.bad(m):
        print('이렇게 써줘: python3 deck.py %s' % ('docker ROS 컨테이너이름 [사용자]' if kind == 'docker' else 'machine DGX ssh에쓰는이름   (예: machine DGX bon@192.168.0.7)'))
        print('이름은 24자까지, 따옴표 없이.')
        return 1
    got = []
    why = other_pc.watch(m, got.append, lambda: not got)
    if why and not (later and why in other_pc.LATER):
        print('등록 안 했어. %s: %s' % (args[1], why))
        if why == other_pc.KEY:
            print('ssh-copy-id %s 로 키를 한 번 넣어야 해. 비밀번호는 네가 직접 치면 돼.' % args[1])
        elif why in other_pc.LATER:
            print("지금 꺼져 있는 거면 명령 끝에 '나중에'를 붙여. 등록해 두고 켜지면 나와.")
        return 1
    if why:
        print('지금은 안 읽혀 (%s). 등록해 두고, 켜지면 나오게 할게.' % why)
    else:
        show_far(got[0])
    with open(CONF, encoding='utf-8') as f:
        raw = f.read()
    ms = [x for x in load_config().get('machines', []) if str(x['name']).strip() != m['name']] + [m]
    line = '  "machines": %s,' % json.dumps(ms, ensure_ascii=False)
    lines = raw.split('\n')
    old = [i for i, ln in enumerate(lines) if re.match(r'^\s*"machines"\s*:\s*\[.*\],\s*$', ln)]
    here = [i for i, ln in enumerate(lines) if re.match(r'^\s*"pages"\s*:', ln)]
    if old:
        lines[old[0]] = line
    elif '"machines"' in strip_notes(raw) or len(here) != 1:
        print('config.json에 직접 넣어줘:', line.strip())
        return 1
    else:
        lines[here[0]:here[0]] = ['  // 세션을 같이 보여줄 다른 컴퓨터와 도커. ssh는 비밀번호 없이 들어가지는 곳만', line]
    return swap_config('\n'.join(lines), '%s 등록했어.' % m['name'])


def show_far(rows):
    print('읽혔어. 네가 말한 적 있는 켜진 세션 %d개' % len(rows))
    for r in rows:
        print(' - %s: %s, %s' % (visible(r['name']), r['status'], '앱으로 열 수 있음' if r['remote'] else '리모트 번호를 못 찾아서 아직 못 엶'))


def show_machines(conf):
    """등록한 컴퓨터를 하나씩 읽어 봄. 같은 세션이 두 군데서 보이면 알려줌."""
    ms, out = conf.get('machines', []), {}
    if not ms:
        print('등록한 컴퓨터가 없어.')

    def one(m):
        got = []
        why = other_pc.watch(m, got.append, lambda: not got)
        out[m['name']] = (why, got[0] if got else [])
    ts = [threading.Thread(target=one, args=(m,), daemon=True) for m in ms]
    [t.start() for t in ts]
    [t.join(25) for t in ts]
    where = {r['sessionId']: ['이 PC'] for r in claude_jump.list_sessions() or []}
    for m in ms:
        why, rows = out.get(m['name'], ('답이 없어', []))
        print('\n%s (%s)' % (m['name'], 'docker ' + m['docker'] if 'docker' in m else 'ssh ' + m['ssh']))
        print(why) if why else show_far(rows)
        for r in rows:
            where.setdefault(r['id'], []).append(m['name'])
    twice = [v for v in where.values() if len(v) > 1]
    if twice:
        print('\n두 군데서 보이는 세션 %d개 (%s). 버튼에는 하나만 나와.' % (len(twice), ', '.join(sorted({' + '.join(v) for v in twice}))))
    return 0


def list_end(raw, name):
    """config.json 글자에서 "name": [ ... ] 의 마지막 항목이 끝나는 자리. 주석과 따옴표 안은 건너뜀. 없으면 None."""
    toks = list(re.finditer(r'"(?:[^"\\\n]|\\.)*"|//[^\n]*|[\[\]{},:]|[^\s"\[\]{},:/]+', raw))
    toks = [t for t in toks if not t.group().startswith('//')]
    deep, inside = 0, None
    for i, t in enumerate(toks):
        s = t.group()
        if s in '[{':
            deep += 1
            if deep == 2 and s == '[' and [x.group() for x in toks[i - 2:i]] == ['"%s"' % name, ':']:
                inside = i
        elif s in ']}':
            deep -= 1
            if deep == 1 and inside is not None:
                return toks[i - 1].end() if i - 1 > inside and toks[i - 1].group() == '}' else None
    return None


def add_page(out, note, line):
    """config.json 글자의 pages 끝에 한 쪽을 더함. 자리를 못 찾으면 None."""
    at = list_end(out, 'pages')
    if at is None:
        print('config.json의 pages에 이 줄을 직접 넣어줘:', line)
        return None
    return out[:at] + ',\n    // %s\n    %s' % (note, line) + out[at:]


def new_mail():
    """메일 쪽을 더하고, 썬더버드에 넣을 부가기능 파일을 만듦. 다른 설정은 그대로."""
    conf = load_config()
    if not any(p.get('mail') for p in conf['pages']):
        with open(CONF, encoding='utf-8') as f:
            out = add_page(f.read(), '받은 메일 목록. 보기만 함', '{"name": "메일", "mail": true, "buttons": []}')
        if out is None or swap_config(out, '아래 탭에 메일을 넣었어.'):
            return 1
    k = peek_secret('mail.key') or write_secret('mail.key', secrets.token_hex(24))
    path = os.path.join(HERE, 'ipad-deck-mail.xpi')
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, 'wb') as f, zipfile.ZipFile(f, 'w', zipfile.ZIP_DEFLATED) as z:
        for name in ('manifest.json', 'mail.js'):
            z.write(os.path.join(HERE, 'mail', name), name)
        z.writestr('key.js', 'const DECK = %s;\n' % json.dumps({'port': conf['port'], 'key': k}))
    print('썬더버드에 넣을 파일을 만들었어: %s' % path)
    print('썬더버드에서 부가 기능 관리자 > 톱니바퀴 > 파일에서 부가 기능 설치로 이 파일을 골라. 이 파일은 남한테 주지 마.')
    return 0


def new_calendar_button():
    """config.json에 캘린더 쪽을 더하고, 구글 캘린더 버튼은 아이패드에서 보는 버튼으로 바꿈. 나머지는 한 글자도 안 바꿈."""
    with open(CONF, encoding='utf-8') as f:
        raw = f.read()
    lines, did = raw.split('\n'), []
    for i, ln in enumerate(lines):
        if ln.lstrip().startswith('//'):
            continue
        new = re.sub(r'"url"\s*:\s*"https://calendar\.google\.com[^"]*"', '"show": "calendar"', ln)
        if new != ln and '버튼' not in did:
            did.append('버튼')
        lines[i] = new
    out = '\n'.join(lines)
    if not any(p.get('calendar') for p in load_config()['pages']):
        out = add_page(out, '연구실 캘린더. 한 달과 일주일을 화면 전체로 보기만 함', '{"name": "캘린더", "calendar": true, "buttons": []}')
        if out is None:
            return 1
        did.append('쪽')
    if not did:
        print('이미 캘린더 쪽이 있어. 바꿀 게 없어.')
        return 0
    return swap_config(out, '아래 탭에 캘린더를 넣었어.' if '쪽' in did else '캘린더 버튼을 아이패드에서 보는 걸로 바꿨어.')


def show_sessions(conf, name):
    rows = claude_jump.list_sessions()
    if rows is None:
        print('claude agents --json을 못 읽었어. 터미널에서 claude가 실행되는지 봐줘.')
        return 1
    mode = conf['session_open']
    say = {'app': '클로드 앱', 'web': '브라우저', 'term': '터미널 창', None: '열 수 있는 창이 없음'}
    print('클로드 앱: ' + ('링크를 받을 수 있음' if claude_jump.app_ready() else '없음 (claude:// 링크를 여는 프로그램이 등록 안 됨)'))
    for w in claude_jump.app_windows():
        print('앱 창: %s, 제목 "%s"' % (w[1], visible(w[3])[:80]))
    if os.environ.get('XDG_SESSION_TYPE') == 'wayland':
        print('주의: 이 PC는 Wayland라서 앱에 말하기가 안 돼. 로그인 화면에서 Xorg를 골라야 해')
    clock = lambda t: time.strftime('%m-%d %H:%M', time.localtime(t))
    print('\n켜져 있는 세션')
    for r in rows:
        cwd = str(r.get('cwd') or '')
        talk = claude_jump.talk_of(r['sessionId'], claude_jump.remote_from_file(r['pid']))
        s = {'id': r['sessionId'], 'pid': r['pid'], 'raw': str(r.get('name') or ''), 'remote': claude_jump.remote_from_file(r['pid']),
             'also': [talk['title'], talk['auto']] if talk else []}
        s['name'] = claude_jump.label(talk, s['raw'], cwd)
        if '/.claude-mem' in cwd or not talk or not talk['typed']:
            print(' - %s: 버튼에 안 올림 (%s)' % (visible(s['raw']), '자동으로 도는 세션' if '/.claude-mem' in cwd or talk else '아직 한 말이 없음'))
            continue
        where = claude_jump.plan(s, mode)[0]
        print(' - %s: 마지막으로 말한 때 %s, %s%s' % (visible(s['name']) or '이름 없음', clock(talk['typed']), say[where],
                                             '' if s['remote'] else ' (리모트 꺼짐이거나, 플러그인이 있어야 알 수 있음)'))
        if name and name in (s['name'], s['raw']):
            ok, msg = claude_jump.go(s, mode, conf['app_links'])
            print('   열어 봄: %s %s' % ('됐어' if ok else '안 됐어', msg))
    room = sum(p.get('sessions', 0) for p in conf['pages'])
    live = {r['sessionId'] for r in rows}
    print('\n버튼에 올라갈 세션 %d개, 마지막으로 말한 순서' % room)
    for x in claude_jump.recent(room, live) if room else []:
        print(' - %s  %s%s' % (clock(x['typed']), visible(x['name'])[:60], '' if x['id'] in live else '  (닫힘)'))
    return 0


# 새 메인에서 뺀 버튼. 나머지는 '작업'이나 '웹' 쪽 끝으로 옮김
DROPPED = ('Claude 새로', '이어서', 'Claude 웹', '이전 탭', '다음 탭', 'BlueROV')
TO_WORK = ('3D프린터', 'PC 잠금', '터미널')
NEXT = '{"label": "다음 답할 세션", "icon": "bell", "color": "claude", "claude": "next"}'
MAIN = [
    '{"label": "Duet", "icon": "message-circle", "color": "claude", "focus": ["Claude Duet", "https://claude.ai/messages"]}',
    '{"label": "말하기", "icon": "mic", "color": "claude", "claude": "talk"}',
    '{"label": "1번", "color": "claude", "claude": "answer1"}',
    '{"label": "2번", "color": "claude", "claude": "answer2"}',
    '{"label": "3번", "color": "claude", "claude": "answer3"}',
    '{"label": "4번", "color": "claude", "claude": "answer4"}',
    '{"label": "작업 멈춤", "icon": "square", "color": "claude", "claude": "stop"}',
    '{"label": "소리 작게", "icon": "volume-1", "color": "sound", "run": ["pactl", "set-sink-volume", "@DEFAULT_SINK@", "-5%"]}',
    '{"label": "소리 크게", "icon": "volume-2", "color": "sound", "run": ["pactl", "set-sink-volume", "@DEFAULT_SINK@", "+5%"]}',
    '{"label": "음소거", "icon": "volume-x", "color": "sound", "run": ["pactl", "set-sink-mute", "@DEFAULT_SINK@", "toggle"]}',
    '{"label": "재생, 멈춤", "icon": "play", "color": "sound", "keys": "XF86AudioPlay"}',
]


def split_items(raw, start):
    """raw[start]의 [ 또는 { 에서 짝이 맞는 끝까지. 바로 안쪽 {...} 덩어리들의 (시작, 끝)과 전체 끝."""
    depth, i, items, begin = 0, start, [], None
    while i < len(raw):
        ch = raw[i]
        if ch == '"':
            i += 1
            while raw[i] != '"':
                i += 2 if raw[i] == '\\' else 1
        elif raw.startswith('//', i) and not raw[raw.rfind('\n', 0, i) + 1:i].strip():
            i = raw.find('\n', i)
            if i < 0:
                break
        elif ch in '[{':
            depth += 1
            if depth == 2:
                begin = i
        elif ch in ']}':
            depth -= 1
            if depth == 1:
                items.append((begin, i + 1))
            if depth == 0:
                return items, i + 1
        i += 1
    raise ConfigError('괄호 짝이 안 맞음')


def strip_notes(t):
    return '\n'.join('' if ln.lstrip().startswith('//') else ln for ln in t.split('\n'))


def remake_main(raw):
    """config.json 글자를 받아 메인 쪽만 새 배치로 바꾼 글자를 돌려줌. 이미 바꿨으면 None."""
    m = re.search(r'^[^/\n]*"pages"\s*:\s*\[', raw, re.M)
    if not m:
        raise ConfigError('pages를 못 찾음')
    pages, _ = split_items(raw, m.end() - 1)
    info = [json.loads(strip_notes(raw[a:b])) for a, b in pages]
    main_i = next((i for i, p in enumerate(info) if p.get('name') == '메인'), None)
    if main_i is None:
        raise ConfigError('"메인" 쪽을 못 찾음')
    if info[main_i].get('sessions'):
        return None

    def buttons(i):
        a, b = pages[i]
        k = re.search(r'"buttons"\s*:\s*\[', raw[a:b])
        s = a + k.end() - 1
        items, end = split_items(raw, s)
        return s, end, [raw[x:y] for x, y in items]

    a, b = pages[main_i]
    old = {json.loads(strip_notes(t))['label']: t for t in buttons(main_i)[2] if json.loads(strip_notes(t))}
    fresh = [old.pop(json.loads(t)['label'], t) for t in MAIN]   # 네가 고쳐 둔 버튼은 고친 그대로
    moved = [t for k, t in old.items() if k not in DROPPED]
    row = ',\n        '
    page = ('{\n      "name": "메인",\n      // 앞 9칸은 최근에 쓴 클로드 세션 버튼, 열 번째 칸부터 아래 버튼\n      "sessions": 9,\n      "buttons": [\n        '
            + fresh[0] + ',\n\n        ' + row.join(fresh[1:6]) + ',\n\n        ' + row.join(fresh[6:]) + '\n      ]\n    }')
    edits = [(a, b, page)]
    rest = []
    label = lambda t: json.loads(strip_notes(t))['label']
    for name, items in (('작업', [NEXT] + [t for t in moved if label(t) in TO_WORK]), ('웹', [t for t in moved if label(t) not in TO_WORK])):
        i = next((i for i, p in enumerate(info) if p.get('name') == name), None)
        if not items:
            continue
        if i is None or len(info[i]['buttons']) + len(items) > 20:
            rest += items
            continue
        s, end, _ = buttons(i)
        tail = end - 1
        while raw[tail - 1] in ' \t\r\n':
            tail -= 1
        edits.append((tail, tail, (',' if info[i]['buttons'] else '') + '\n\n        ' + row.join(items)))
    if rest:
        edits.append((pages[-1][1], pages[-1][1], ',\n    {\n      "name": "더 보기",\n      "buttons": [\n        %s\n      ]\n    }' % row.join(rest)))
    for x, y, t in sorted(edits, reverse=True):
        raw = raw[:x] + t + raw[y:]
    return raw


def new_main():
    with open(CONF, encoding='utf-8') as f:
        raw = f.read()
    try:
        out = remake_main(raw)
    except (ConfigError, KeyError, ValueError, AttributeError, IndexError) as e:
        print('못 바꿨어. config.json은 그대로야:', e)
        return 1
    if out is None:
        print('메인 페이지가 이미 새 배치야. 바꾼 것 없음.')
        return 0
    return swap_config(out, '메인 페이지를 새 배치로 바꿨어.')


def swap_config(out, done):
    """새 config.json이 맞는지 검사한 뒤에만 바꿔 끼움. 전 파일은 남겨 둠."""
    tmp = CONF + '.new'
    with open(tmp, 'w', encoding='utf-8') as f:
        f.write(out)
    try:
        load_config(tmp)
    except ConfigError as e:
        os.unlink(tmp)
        print('못 바꿨어. config.json은 그대로야:', e)
        return 1
    first = keep = CONF + time.strftime('.before-%Y%m%d-%H%M%S')
    n = 1
    while os.path.exists(keep):   # 같은 초에 두 번 바꿔도 앞의 것을 안 덮음
        n += 1
        keep = '%s-%d' % (first, n)
    shutil.copy2(CONF, keep)
    os.replace(tmp, CONF)
    print('%s 전 설정은 %s에 남겨 뒀어.' % (done, os.path.basename(keep)))
    return 0


def main():
    cmd = sys.argv[1] if len(sys.argv) > 1 else 'serve'
    if cmd == 'newkey':
        write_secret('deck.key', new_deck_key())
        print('새 키를 만들었어. 서버를 다시 켜고 deck.py pair로 다시 연결해.')
        return 0
    try:
        conf = load_config()
    except (ConfigError, OSError) as e:
        print('config.json 오류:', e)
        return 1
    if cmd == 'check':
        print('문제 없음. %d쪽, 버튼 %d개' % (len(conf['pages']), conf['_count']))
        for p in conf['pages']:
            for b in p['buttons']:
                if b and missing_program(b):
                    print(' - %s: %s 없음' % (b['label'], missing_program(b)))
        return 0
    if cmd == 'sessions':
        return show_sessions(conf, sys.argv[2] if len(sys.argv) > 2 else None)
    if cmd == 'newmain':
        return new_main()
    if cmd == 'machine':
        return add_machine('ssh', sys.argv[2:])
    if cmd == 'docker':
        return add_machine('docker', sys.argv[2:])
    if cmd == 'machines':
        return show_machines(conf)
    if cmd == 'newcal':
        return new_calendar_button()
    if cmd == 'newmail':
        return new_mail()
    if cmd == 'windows':
        return pair_windows(conf, 'off' in sys.argv[2:])
    if cmd == 'calendar':
        return set_calendar()
    if cmd == 'usage':
        return show_usage()
    if cmd == 'pair':
        pair(conf)
        return 0
    if cmd != 'serve':
        print(__doc__)
        return 1
    HUB.reload_config(True)
    srv = Server(('0.0.0.0', conf['port']), Handler)
    srv.deck_key, srv.hook_key = deck_key(), hook_key()
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    threading.Thread(target=background, daemon=True).start()
    threading.Thread(target=feel_loop, daemon=True).start()
    threading.Thread(target=calendar_loop, daemon=True).start()
    threading.Thread(target=far_loop, daemon=True).start()
    log('켜짐. 포트 %d, 허용 네트워크 %s' % (conf['port'], ', '.join(map(str, conf['_allow'])) or '이 PC만'))
    log('아이패드 연결: python3 deck.py pair')
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        HUB.hush()   # 받아쓰기 키를 누른 채로 끝나지 않게
    return 0


if __name__ == '__main__':
    sys.exit(main())
