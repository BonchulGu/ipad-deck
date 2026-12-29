"""클로드 세션 목록을 읽고, 고른 세션을 데스크톱 앱(안 되면 브라우저나 터미널 창)으로 띄움."""
import calendar
import ctypes
import datetime
import glob
import json
import os
import pty
import re
import select
import shutil
import subprocess
import threading
import time

HOME = os.path.expanduser('~')
APP_DIR = os.path.join(os.environ.get('XDG_CONFIG_HOME') or os.path.join(HOME, '.config'), 'Claude')
APP_LOG = os.path.join(APP_DIR, 'logs', 'main.log')
UUID = re.compile(r'^[0-9a-fA-F]{8}(-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}$')
REMOTE = re.compile(r'^(?:session|cse)_([A-Za-z0-9_-]{4,80})$')
APP_CLASS = re.compile(r'^(?:claude|claude-desktop|com\.anthropic\.claude)\.(?:claude|claude-desktop|com\.anthropic\.claude)$', re.I)
REFUSED = re.compile(r'claudeURLHandler:.*(?:gated off|unrecognized|unsupported|invalid|failed)', re.I)
# 데스크톱 앱 링크는 문서에 없는 주소라 앱 업데이트로 바뀔 수 있음. config.json의 app_links로 바꿔 쓸 수 있게 둠
LINKS = {'remote': 'claude://code/session_{id}', 'local': 'claude://resume?session={id}'}
WEB = 'https://claude.ai/code/session_{id}'


OURS = [0.0, 0.0]   # 버튼판이 마지막으로 키를 대신 누른 때. 사람이 만진 것과 헷갈리지 않게


def ours(argv, end=False):
    if argv and argv[0] == 'xdotool':
        OURS[1] = time.time()
        if not end:
            OURS[0] = OURS[1]


def run(argv, timeout=5):
    ours(argv)
    try:
        return subprocess.run(argv, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                              timeout=timeout, env=clean_env())
    except (OSError, subprocess.SubprocessError):
        return None
    finally:
        ours(argv, True)


def clean_env():
    e = {k: v for k, v in os.environ.items() if not k.startswith(('CLAUDECODE', 'CLAUDE_CODE_'))}
    if 'UTF-8' not in (e.get('LC_ALL') or e.get('LC_CTYPE') or e.get('LANG') or '').upper().replace('UTF8', 'UTF-8'):
        e['LC_ALL'] = 'C.UTF-8'  # 창 제목의 한글이 깨지지 않게
    return e


def text(argv, timeout=5):
    r = run(argv, timeout)
    return r.stdout.decode('utf-8', 'replace').strip() if r is not None and r.returncode == 0 else None


# ---------------------------------------------------------------- 세션 목록

def claude_bin():
    for p in [shutil.which('claude'), os.path.join(HOME, '.local/bin/claude'), os.path.join(HOME, '.claude/local/claude'), '/opt/homebrew/bin/claude',
              '/usr/local/bin/claude'] + sorted(glob.glob(os.path.join(HOME, '.nvm/versions/node/*/bin/claude')), reverse=True):
        if p and os.access(p, os.X_OK):
            return p
    return None


def list_sessions():
    """지금 켜져 있는 세션들. claude agents --json이 공식 방법. 못 읽으면 None."""
    b = claude_bin()
    out = text([b, 'agents', '--json'], 8) if b else None
    try:
        rows = json.loads(out)
        return [r for r in rows if isinstance(r, dict) and UUID.match(str(r.get('sessionId'))) and isinstance(r.get('pid'), int)]
    except (TypeError, ValueError):
        return None


def claude_dir():
    return os.environ.get('CLAUDE_CONFIG_DIR') or os.path.join(HOME, '.claude')


XLOCK = threading.Lock()
XSS = None      # X에 물어보는 연결. 못 쓰면 False
APP_FILE = {}   # 앱에서 만든 세션의 기록 파일
SEEN = {}   # 대화 파일마다 읽은 데까지와 알아낸 것. 바뀐 만큼만 다시 읽음
CHUNK = 524288


def stamp(v):
    try:
        return datetime.datetime.fromisoformat(str(v).replace('Z', '+00:00')).timestamp()
    except ValueError:
        return 0.0


def by_person(d, rc=False):
    """이 줄이 사람이 직접 한 말이나 대답이면 (시각, 글). 도구 결과, 알림, 예약 실행, 다른 프로그램이 시킨 건 None.
    rc는 claude remote-control로 켠 세션. 앱에서 사람이 친 말도 기록에는 프로그램이 시킨 것(sdk)처럼 남아서 따로 봄."""
    if d.get('type') != 'user' or d.get('isSidechain') or d.get('isMeta') or d.get('isCompactSummary'):
        return None
    if '/.claude-mem' in str(d.get('cwd') or ''):
        return None
    o = d.get('origin')
    human = 'human' in ((o or {}).get('kind') if isinstance(o, dict) else None, d.get('turnOrigin'))
    if not human and not rc and str(d.get('entrypoint') or '').startswith('sdk'):
        return None
    c = (d.get('message') or {}).get('content')
    parts = c if isinstance(c, list) else [{'type': 'text', 'text': str(c or '')}]
    if any(isinstance(x, dict) and x.get('type') == 'tool_result' for x in parts):   # 질문이나 허용 요청에 직접 답한 것
        dec = d.get('permissionDecision')
        mine = d.get('toolDenialByPerson') or (isinstance(dec, dict) and str(dec.get('source')).startswith('user'))
        return (stamp(d.get('timestamp')), '') if mine else None
    if d.get('rowSource') == 'harness':
        return None
    say = ' '.join(str(x.get('text') or '') for x in parts if isinstance(x, dict) and x.get('type') == 'text').strip()
    if isinstance(o, dict) and o.get('kind') or d.get('turnOrigin') not in (None, 'sdk'):
        if not human:
            return None
    elif (say.startswith('<') and not say.startswith('<command-')) or say.startswith(('[Request interrupted', 'Caveat:')):
        return None   # 누가 보냈는지 안 적던 옛 버전의 기록
    if say.startswith('<'):   # /명령은 뒤에 적은 말만 이름으로 씀
        m = re.search(r'<command-args>(.*?)</command-args>', say, re.S)
        say = m.group(1).strip() if m else ''
    return stamp(d.get('timestamp')), say


def scan(lines, info, rc=False):
    """새로 읽은 줄들에서 이름, 폴더, 마지막으로 사람이 말한 때를 고침."""
    for ln in lines:
        if not any(k in ln for k in (b'"custom-title"', b'"ai-title"', b'"type":"user"', b'"type": "user"')):
            continue
        try:
            d = json.loads(ln)
        except ValueError:
            continue
        t = d.get('type')
        if t == 'custom-title':
            info['title'] = str(d.get('customTitle') or '') or info['title']
        elif t == 'ai-title':
            info['auto'] = str(d.get('aiTitle') or '') or info['auto']
        elif t == 'user':
            info['cwd'] = info['cwd'] or str(d.get('cwd') or '')
            got = by_person(d, rc)
            if got and got[0] >= info['typed']:
                info['typed'], info['mark'] = got[0], str(d.get('uuid') or '')
                if got[1]:
                    info['said'] = got[1][:200]


def read_talk(path, rc=False):
    """대화 파일 하나를 끝에서부터, 사람이 한 말이 나올 때까지만 읽음."""
    size = os.path.getsize(path)
    old = SEEN.get((path, rc))
    if old and old[0] == size:
        return old[1]
    if old and old[0] < size and old[1]['typed']:
        info = dict(old[1])
        with open(path, 'rb') as f:
            f.seek(old[0])
            data = f.read()
        whole = data.rfind(b'\n') + 1   # 쓰는 중인 마지막 줄은 다음에
        scan(data[:whole].split(b'\n'), info, rc)
        SEEN[path, rc] = (old[0] + whole, info)
        return info
    info = {'title': '', 'auto': '', 'cwd': '', 'typed': 0.0, 'mark': '', 'said': ''}
    with open(path, 'rb') as f:
        scan(f.read(65536).split(b'\n')[:-1] if size > 65536 else [], info, rc)
        first = dict(info)
        end, rest = size, b''
        tail = 0
        while end > 0:
            start = max(0, end - CHUNK)
            f.seek(start)
            data = f.read(end - start) + rest
            if not tail:
                tail = start + data.rfind(b'\n') + 1
            cut = 0 if start == 0 else data.find(b'\n') + 1
            got = dict(info, typed=0.0, mark='', said='', title='', auto='')
            scan(data[cut:].split(b'\n'), got, rc)
            for k in ('title', 'auto', 'said'):   # 뒤에서부터 읽으니 먼저 나온 게 최신
                info[k] = (info[k] if end < size else '') or got[k]
            info['cwd'] = info['cwd'] or got['cwd']
            if got['typed']:
                info['typed'], info['mark'] = got['typed'], got['mark']
                break
            info['typed'], info['mark'] = 0.0, ''
            rest, end = data[:cut], start
    for k in ('title', 'auto', 'said'):
        info[k] = info[k] or first[k]
    SEEN[path, rc] = (tail, info)
    return info


def talk_of(sid, rc=False):
    """세션 번호로 대화 정보. 아직 아무 말도 안 했으면 None."""
    if not UUID.match(str(sid)):
        return None
    found = []
    for p in glob.glob(os.path.join(claude_dir(), 'projects', '*', sid + '.jsonl')):
        try:
            found.append((os.stat(p).st_mtime, p))
        except OSError:
            pass
    for _, p in sorted(found, reverse=True):   # 작업 폴더를 옮긴 세션은 옛 폴더에도 같은 번호의 기록이 남아서, 최근에 바뀐 것부터
        try:
            return read_talk(p, bool(rc))
        except OSError:
            pass
    return None


def label(info, name='', cwd=''):
    """버튼에 보여줄 이름. 붙인 이름이 없어서 '폴더-3f'처럼 자동으로 지어진 건 대화 제목이나 마지막에 한 말로 바꿈."""
    info = info or {}
    base = os.path.basename((cwd or info.get('cwd') or '').rstrip('/'))
    made = bool(re.match(r'^%s-[0-9a-f]{2}$' % re.escape(base), name)) if base else False
    if name and not made:
        return name
    return info.get('title') or info.get('auto') or ' '.join(info.get('said', '').split())[:28] or base or name


def merged(rows, live):
    """갈라져 나온 복사본과, 같은 이름으로 다시 연 옛 대화는 하나만 남김. 켜져 있는 세션은 다 남김. 최근에 말한 순서."""
    keep, marks, names = [], set(), set()
    for x in sorted(rows, key=lambda x: (x['id'] in live, x['typed'], x['changed']), reverse=True):
        same = (x['title'], x['cwd'])
        if x['id'] not in live and ((x['mark'] and x['mark'] in marks) or (x['title'] and same in names)):
            continue
        marks.add(x['mark'])
        names.add(same)
        keep.append(x)
    return sorted(keep, key=lambda x: -x['typed'])


def recent(limit=9, live=()):
    """사람이 마지막으로 말한 순서대로 세션들. [{id, name, cwd, typed}]. 켜져 있는 것과 닫은 것이 다 들어감."""
    rows = []
    for p in glob.glob(os.path.join(claude_dir(), 'projects', '*', '*.jsonl')):
        sid = os.path.basename(p)[:-6]
        if UUID.match(sid):
            try:
                rows.append((os.stat(p).st_mtime, sid, p))
            except OSError:
                pass
    rows.sort(reverse=True)
    out = []
    for mtime, sid, p in rows:
        # 마지막 말은 파일이 바뀐 때보다 늦을 수 없어서, 남은 파일이 다 더 오래됐으면 그만 봐도 됨
        if len(out) >= limit:
            top = merged(out, live)
            if len(top) >= limit and top[limit - 1]['typed'] > mtime + 2:
                break
        try:
            info = read_talk(p)
        except OSError:
            continue
        if info['typed'] and '/.claude-mem' not in info['cwd'] and (info['said'] or sid in live):
            out.append(dict(info, id=sid, name=label(info), changed=mtime))
    return merged(out, live)[:max(limit, 1)]


def remote_id(v):
    m = REMOTE.match(str(v or ''))
    return m.group(1) if m else None


def remote_from_file(pid):
    """플러그인 소식이 없을 때만 씀. 문서에 없는 파일이라 없어도 그냥 넘어감."""
    try:
        with open(os.path.join(claude_dir(), 'sessions', '%d.json' % pid)) as f:
            return remote_id(json.load(f).get('bridgeSessionId'))
    except (OSError, ValueError, AttributeError):
        return None


def app_record(sid):
    """데스크톱 앱에서 만든 세션이면 앱 안의 번호를 돌려줌."""
    for p in glob.glob(os.path.join(APP_DIR, 'claude-code-sessions', '*', '*', 'local_*.json')):
        try:
            with open(p, encoding='utf-8') as f:
                d = json.load(f)
            old = d.get('priorCliSessionIds')
            if d.get('cliSessionId') == sid or (isinstance(old, list) and sid in old):
                u = os.path.basename(p)[6:-5]
                if UUID.match(u):
                    APP_FILE[sid] = p
                    return u
        except (OSError, ValueError, AttributeError):
            continue
    return None


# ---------------------------------------------------------------- 프로세스와 창

def proc_env(pid):
    try:
        with open('/proc/%d/environ' % pid, 'rb') as f:
            return dict(x.split('=', 1) for x in f.read().decode('utf-8', 'replace').split('\0') if '=' in x)
    except OSError:
        return {}


def proc_stat(pid):
    """(부모 pid, 터미널이 붙어 있는지)"""
    try:
        with open('/proc/%d/stat' % pid) as f:
            s = f.read()
        v = s[s.rindex(')') + 2:].split()
        return int(v[1]), v[4] != '0'
    except (OSError, ValueError, IndexError):
        return 0, False


def windows():
    """[(창 번호, 종류, pid, 제목)]"""
    kinds = {}
    for ln in (text(['wmctrl', '-lx']) or '').splitlines():
        p = ln.split(None, 3)
        if len(p) >= 3:
            kinds[int(p[0], 16)] = p[2]
    out = []
    for ln in (text(['wmctrl', '-lp']) or '').splitlines():
        p = ln.split(None, 4)
        if len(p) >= 4 and p[2].isdigit():
            w = int(p[0], 16)
            out.append((w, kinds.get(w, ''), int(p[2]), p[4] if len(p) > 4 else ''))
    return out


def raise_window(w):
    run(['wmctrl', '-i', '-a', hex(w)])


def active_window():
    v = text(['xdotool', 'getactivewindow'])
    return int(v) if v and v.isdigit() else None


def wait_active(w, sec=0.8):
    end = time.time() + sec
    while time.time() < end:
        if active_window() == w:
            return True
        time.sleep(0.04)
    return active_window() == w


def has_keys(w, sec=0.8):
    """키가 정말 이 창으로 가는지. 활성 창과 입력 초점이 둘 다 이 창이고 잠깐 뒤에도 그대로일 때만 참."""
    end, good = time.time() + sec, 0
    while time.time() < end:
        f = text(['xdotool', 'getwindowfocus'])
        good = good + 1 if active_window() == w and f and f.isdigit() and int(f) == w else 0
        if good >= 3:
            return True
        time.sleep(0.05)
    return False


def app_windows():
    return [w for w in windows() if APP_CLASS.match(w[1])]


def tmux_of(pid):
    e = proc_env(pid)
    if e.get('TMUX') and re.match(r'^%\d+$', e.get('TMUX_PANE', '')):
        return ['tmux', '-S', e['TMUX'].split(',')[0]], e['TMUX_PANE']
    return None


class IdleInfo(ctypes.Structure):
    _fields_ = [('window', ctypes.c_ulong), ('state', ctypes.c_int), ('kind', ctypes.c_int),
                ('since', ctypes.c_ulong), ('idle', ctypes.c_ulong), ('mask', ctypes.c_ulong)]


def idle_seconds():
    """키보드나 마우스를 마지막으로 만진 지 몇 초인지. 알 수 없으면 None."""
    global XSS
    try:
        if XSS is None:
            x, ss = ctypes.CDLL('libX11.so.6'), ctypes.CDLL('libXss.so.1')
            x.XOpenDisplay.restype = ctypes.c_void_p
            x.XDefaultRootWindow.argtypes, x.XDefaultRootWindow.restype = [ctypes.c_void_p], ctypes.c_ulong
            ss.XScreenSaverQueryInfo.argtypes = [ctypes.c_void_p, ctypes.c_ulong, ctypes.POINTER(IdleInfo)]
            d = x.XOpenDisplay(None)
            XSS = (ss, d, x.XDefaultRootWindow(d)) if d else False
        i = IdleInfo()
        with XLOCK:   # 여러 곳에서 같이 물어봄
            return i.idle / 1000 if XSS and XSS[0].XScreenSaverQueryInfo(XSS[1], XSS[2], ctypes.byref(i)) else None
    except (OSError, AttributeError, ctypes.ArgumentError):
        XSS = False
        return None


def looking_at(sessions):
    """지금 PC에서 맨 앞에 떠 있는 터미널이 어느 세션인지. 확실할 때만 세션 번호, 아니면 None. 창은 안 건드림."""
    now = active_window()
    w = next((x for x in windows() if x[0] == now), None) if now else None
    if not w:
        return None
    if APP_CLASS.match(w[1]):   # 앱은 app_showing이 봄
        return None
    title, hits = re.sub(r'^\W+\s*', '', w[3]).strip(), []
    for s in sessions:
        if not s.get('pid'):
            continue
        tm, inner = tmux_of(s['pid']), s['pid']
        if tm:
            t, pane = tm
            v = (text(t + ['display-message', '-p', '-t', pane, '#{session_id} #{window_active} #{pane_active}']) or '').split()
            if len(v) != 3 or v[1:] != ['1', '1']:
                continue
            c = (text(t + ['list-clients', '-t', v[0], '-F', '#{client_pid}']) or '').split()
        else:
            if title not in {s.get('raw') or s.get('name')} | set(s.get('also') or ()):
                continue
            c = [str(inner)]
        for p in map(int, c):
            n = 0
            while p > 1 and n < 40:
                if p == w[2]:
                    hits.append(s['id'])
                    break
                p, n = proc_stat(p)[0], n + 1
    return hits[0] if len(set(hits)) == 1 else None


class SyncCounter(ctypes.Structure):
    _fields_ = [('name', ctypes.c_char_p), ('id', ctypes.c_ulong), ('hi', ctypes.c_int), ('lo', ctypes.c_uint)]


class SyncValue(ctypes.Structure):
    _fields_ = [('hi', ctypes.c_int), ('lo', ctypes.c_uint)]


SYNC = None     # 장치마다 물어보는 연결. 못 쓰면 False
LAST_DEVICE = None   # 마지막으로 만진 입력 장치 번호


def device_idle():
    """입력 장치마다 마지막으로 쓴 지 몇 초인지 {장치 번호: 초}. 무슨 키인지는 안 봄. 알 수 없으면 None."""
    global SYNC
    try:
        with XLOCK:
            if SYNC is None:
                x, e = ctypes.CDLL('libX11.so.6'), ctypes.CDLL('libXext.so.6')
                x.XOpenDisplay.restype = ctypes.c_void_p
                e.XSyncInitialize.argtypes = [ctypes.c_void_p] * 3
                e.XSyncListSystemCounters.argtypes, e.XSyncListSystemCounters.restype = [ctypes.c_void_p] * 2, ctypes.POINTER(SyncCounter)
                e.XSyncFreeSystemCounterList.argtypes = [ctypes.POINTER(SyncCounter)]
                e.XSyncQueryCounter.argtypes = [ctypes.c_void_p, ctypes.c_ulong, ctypes.POINTER(SyncValue)]
                d, a, b = x.XOpenDisplay(None), ctypes.c_int(), ctypes.c_int()
                SYNC = (e, d) if d and e.XSyncInitialize(d, ctypes.byref(a), ctypes.byref(b)) else False
            if not SYNC:
                return None
            e, d = SYNC
            n, v, out = ctypes.c_int(), SyncValue(), {}
            rows = e.XSyncListSystemCounters(d, ctypes.byref(n))
            for i in range(n.value):
                m = re.match(rb'DEVICEIDLETIME (\d+)$', rows[i].name)
                if m and int(m[1]) > 5 and e.XSyncQueryCounter(d, rows[i].id, ctypes.byref(v)):   # 2~5는 가상 장치. 원격 접속과 버튼판이 대신 누른 키가 여기로 들어옴
                    out[int(m[1])] = ((v.hi << 32) + v.lo) / 1000
            if rows:
                e.XSyncFreeSystemCounterList(rows)
            return out or None
    except (OSError, AttributeError, ctypes.ArgumentError):
        SYNC = False
        return None


def by_hand(rows):
    """사람이 마지막으로 만진 (장치 번호, 몇 초 전). 전원 버튼까지 절반 넘는 장치가 한꺼번에 초기화된 것은 프로그램이 한 일이라 뺌."""
    mid = sorted(rows.values())[len(rows) // 2]
    real = [(s, k) for k, s in rows.items() if sum(abs(s - o) < 0.3 for o in rows.values()) * 2 <= len(rows) or abs(s - mid) >= 0.3]
    return min(real)[::-1] if real else None


def touched():
    """사람이 이 PC를 마지막으로 만진 때. 버튼판이 대신 누른 키나 원격 접속뿐이면 None."""
    global LAST_DEVICE
    rows = device_idle()
    if rows:
        got = by_hand(rows)
        if not got:
            return None
        LAST_DEVICE = got[0]
        return time.time() - got[1]
    i = idle_seconds()
    at = time.time() - i if i is not None else None
    return None if at is None or OURS[0] - 0.3 <= at <= OURS[1] + 0.4 else at


def named(title, sessions):
    """클로드 앱 창 제목이 "세션 이름 — Claude"면 그 세션 번호. 같은 이름이 둘이면 None."""
    m = re.match(r'^(.+?)\s+[\u2014\u2013-]\s+Claude$', title.strip())
    if not m:
        return None
    hits = {s['id'] for s in sessions if m.group(1).strip() in {s.get('name'), s.get('raw')} | set(s.get('also') or ())}
    return hits.pop() if len(hits) == 1 else None


def app_showing(sessions):
    """클로드 앱이 맨 앞이고 창 제목이 "세션 이름 — Claude"면 그 세션 번호. 같은 이름이 둘이면 None.
    제목만 보는 거라 색을 바꾸는 데만 씀. 번호를 보낼 곳을 고르는 데는 안 씀."""
    now = active_window()
    w = next((x for x in windows() if x[0] == now and APP_CLASS.match(x[1])), None) if now else None
    return named(w[3], sessions) if w else None


def app_focused(sid):
    """앱에서 만든 세션을 앱에서 마지막으로 연 때. 앱이 적어 둔 게 없으면 0."""
    p = APP_FILE.get(sid)
    try:
        with open(p, encoding='utf-8') as f:
            v = json.load(f).get('lastFocusedAt')
        return v / 1000 if isinstance(v, (int, float)) else 0.0
    except (OSError, ValueError, TypeError, AttributeError):
        return 0.0


# ---------------------------------------------------------------- 앱에 말하기 (클로드 앱의 Quick write, 오른쪽 Ctrl을 누르고 있는 동안 받아씀)

def app_in_front():
    now = active_window()
    return bool(now) and any(w[0] == now for w in app_windows())


def hold(key, down):
    r = run(['xdotool', 'keydown' if down else 'keyup', key])
    return r is not None and r.returncode == 0


def show_terminal(pid, name, also=()):
    """그 세션이 도는 터미널 창을 앞으로. (창 번호, 그 세션이 보이는 게 확실한지), 못 찾으면 None."""
    if not pid or not shutil.which('wmctrl') or not shutil.which('xdotool'):
        return None
    tm, inner = tmux_of(pid), pid
    if tm:
        t, pane = tm
        run(t + ['select-window', '-t', pane])
        run(t + ['select-pane', '-t', pane])
        ses = text(t + ['display-message', '-p', '-t', pane, '#{session_id}'])
        c = (text(t + ['list-clients', '-t', ses, '-F', '#{client_pid}']) or '').split() if ses else []
        if not c:
            return None
        inner, name, also = int(c[0]), '', ()
    up, p = [], inner
    while p > 1 and len(up) < 40:
        up.append(p)
        p = proc_stat(p)[0]
    own = [w for w in windows() if w[2] in up and not APP_CLASS.match(w[1])]
    if not own:
        return None
    # Claude Code는 창 제목을 "✳ 세션이름"으로 바꿔 둠
    names = {name} | set(also)
    names.discard('')

    def same(title):
        return re.sub(r'^\W+\s*', '', title).strip() in names
    hit = [w for w in own if same(w[3])]
    if len(hit) == 1:
        raise_window(hit[0][0])
        return (hit[0][0], True) if wait_active(hit[0][0]) else None
    try:
        with open('/proc/%d/cmdline' % own[0][2]) as f:
            cmd = f.read()
    except OSError:
        cmd = ''
    tabs = bool(re.search(r'terminator|gnome-terminal|konsole|kitty|wezterm|ghostty|tilix|/code', cmd))
    if names and not hit and re.search(r'terminator|gnome-terminal', cmd):  # 가려진 탭은 넘겨 보며 찾음
        for w in own:
            raise_window(w[0])
            if not wait_active(w[0]):
                continue
            first = w[3]
            for _ in range(15):
                run(['xdotool', 'key', '--clearmodifiers', 'ctrl+Next'])
                time.sleep(0.1)
                now = text(['xdotool', 'getwindowname', str(w[0])]) or ''
                if same(now):
                    return w[0], True
                if now == first:
                    break
    wid = proc_env(inner).get('WINDOWID', '')
    ids = [w[0] for w in own]
    pick = int(wid) if wid.isdigit() and int(wid) in ids else ids[0] if len(ids) == 1 else None
    if pick is None:
        return None
    raise_window(pick)
    return (pick, bool(tm) or not tabs) if wait_active(pick) else None


# ---------------------------------------------------------------- 앱으로 열기

def app_ready():
    v = text(['xdg-mime', 'query', 'default', 'x-scheme-handler/claude'])
    return bool(v)


def log_size():
    try:
        return os.path.getsize(APP_LOG)
    except OSError:
        return None


OPENED = re.compile(r'setFocusedSession.*?\b(?:session|cse)_([A-Za-z0-9]{4,80})')
LOG_TIME = re.compile(r'(\d{4}-\d\d-\d\d)[ T](\d\d:\d\d:\d\d)(\S*)')


def opened_in_app(mark):
    """앱 기록에서 어느 세션을 언제 열었는지. ({리모트 번호: 시각}, 다음에 읽을 곳). 앱이 이렇게 안 적으면 빈 값.
    기록은 몇 주면 지워지니까 부르는 쪽이 따로 저장해 둠. 처음에는 넘어간 옛 기록까지 다 봄."""
    out, end = {}, mark
    old = [p for p in glob.glob(APP_LOG[:-4] + '*' + APP_LOG[-4:]) if p != APP_LOG] if mark is None else []
    for path in old + [APP_LOG]:
        try:
            size = os.path.getsize(path)
            with open(path, 'rb') as f:
                start = mark if mark is not None and mark <= size else 0
                f.seek(start)
                data = f.read(40000000)
        except OSError:
            continue
        data = data[:data.rfind(b'\n') + 1]   # 쓰다 만 줄은 다음에
        if path == APP_LOG:
            end = start + len(data)
        for ln in data.split(b'\n'):
            if b'setFocusedSession' not in ln:
                continue
            ln = ln.decode('utf-8', 'replace')
            m = OPENED.search(ln)
            t = LOG_TIME.search(ln[:m.start()]) if m else None
            if not t:
                continue
            try:
                at = time.strptime(t.group(1) + ' ' + t.group(2), '%Y-%m-%d %H:%M:%S')
                at = calendar.timegm(at) if re.match(r'^[.\d]*Z', t.group(3)) else time.mktime(at)
            except (ValueError, OverflowError):
                continue
            if at < time.time() + 60:
                out[m.group(1)] = max(at, out.get(m.group(1), 0))
    return out, end


def refused_since(mark):
    """앱이 링크를 거절했다고 로그에 남겼는지. 로그가 없으면 알 수 없으니 False."""
    try:
        with open(APP_LOG, 'rb') as f:
            f.seek(mark if os.path.getsize(APP_LOG) >= mark else 0)
            return bool(REFUSED.search(f.read(200000).decode('utf-8', 'replace')))
    except OSError:
        return False


def xdg(url):
    """xdg-open 실행. 바로 실패한 것만 알 수 있음."""
    try:
        p = subprocess.Popen(['xdg-open', url], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                             stderr=subprocess.DEVNULL, start_new_session=True, cwd=HOME, env=clean_env())
    except OSError:
        return False
    try:
        return p.wait(2) == 0
    except subprocess.TimeoutExpired:
        threading.Thread(target=p.wait, daemon=True).start()
        return True


def open_app(url):
    """앱 링크를 열고 앱 창을 앞으로. (됐는지)"""
    mark = log_size()
    if not xdg(url):
        return False
    end = time.time() + 1.2
    up = False
    while time.time() < end:
        if mark is not None and refused_since(mark):
            return False
        if not up:
            w = app_windows()
            if w:
                raise_window(w[0][0])
                up = True
        time.sleep(0.15)
    return True


def plan(s, mode='app'):
    """이 세션을 어디로 띄울지. app, web, term, None 중 하나와 쓸 번호."""
    pid = s.get('pid')
    tty = proc_stat(pid)[1] if pid else False
    rid = s.get('remote')
    if mode == 'terminal' and tty:
        return 'term', None
    if mode == 'web' and rid:
        return 'web', rid
    if tty and rid:
        return 'app', ('remote', rid)
    local = app_record(s['id'])
    if local:
        return 'app', ('local', local)
    if rid:
        return 'app', ('remote', rid)
    return ('term', None) if tty else (None, None)


def desktop_resume(sid, cwd):
    """닫아 둔 터미널 세션을 데스크톱 앱에서 여는 공식 명령. 터미널이 있어야 돌아가서 가짜 터미널을 붙여 줌."""
    b = claude_bin()
    if not b or not os.path.isdir(cwd):
        return False
    a, c = pty.openpty()
    try:
        p = subprocess.Popen([b, '--desktop', '--resume', sid], stdin=c, stdout=c, stderr=c, cwd=cwd, start_new_session=True,
                             env=dict(clean_env(), TERM='xterm-256color'))
    except OSError:
        os.close(a)
        os.close(c)
        return False
    os.close(c)
    out, end = b'', time.time() + 15
    while time.time() < end:
        if select.select([a], [], [], 0.2)[0]:
            try:
                got = os.read(a, 4096)
            except OSError:
                break
            if not got:
                break
            out = (out + got)[-20000:]
        elif p.poll() is not None:
            break
    if p.poll() is None:
        p.terminate()   # 여기서 띄운 명령만 끝냄
    try:
        p.wait(3)
    except subprocess.TimeoutExpired:
        p.kill()
    os.close(a)
    good = b'Opening session' in out and p.returncode == 0
    if good:
        time.sleep(0.6)
        w = app_windows()
        if w:
            raise_window(w[0][0])
    return good


def go_closed(s, mode, links):
    """닫힌 세션을 앱에서, 안 되면 새 터미널에서 이어서 엶."""
    note = ''
    if mode == 'app':
        if app_ready():
            local = app_record(s['id'])
            if (local and open_app(links['local'].replace('{id}', local))) or (not local and desktop_resume(s['id'], s.get('cwd') or HOME)):
                return True, ''
            note = '앱이 이 세션을 안 열어서 '
        else:
            note = 'PC에 클로드 앱이 없어서 '
    if not shutil.which('x-terminal-emulator') or not UUID.match(s['id']):
        return False, note + '못 열었어'
    here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    try:
        p = subprocess.Popen(['x-terminal-emulator', '-e', os.path.join(here, 'bin', 'claude-open.sh'), s['id'], s.get('cwd') or HOME],
                             stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                             start_new_session=True, cwd=HOME, env=clean_env())
        threading.Thread(target=p.wait, daemon=True).start()
    except OSError:
        return False, note + '못 열었어'
    return True, (note or '닫힌 세션이라 ') + '새 터미널에서 이어 열었어'


def go(s, mode='app', links=None):
    """세션 하나를 띄움. (성공, 보여줄 말)"""
    links = dict(LINKS, **(links or {}))
    if s.get('closed'):
        return go_closed(s, mode, links)
    if s.get('host') and not s.get('remote'):
        return False, '%s에서 이 세션의 리모트를 켜야 열 수 있어' % s['host']
    where, ref = plan(s, mode)
    note = ''
    if where == 'app':
        kind, rid = ref
        if app_ready() and open_app(links[kind].replace('{id}', rid)):
            return True, ''
        note = '앱이 이 세션을 안 열어서 ' if app_ready() else 'PC에 클로드 앱이 없어서 '
        if kind == 'remote':
            where, ref = 'web', rid
        else:
            where = 'term'
    if where == 'web':
        if xdg(WEB.replace('{id}', ref)):
            return True, note + '브라우저로 열었어' if note else ''
        where = 'term'
    if where == 'term':
        if show_terminal(s.get('pid'), s.get('raw') or s.get('name', ''), s.get('also') or ()) is not None:
            if note:
                return True, note + '터미널 창을 띄웠어'
            return True, '' if mode == 'terminal' else '리모트가 꺼진 세션이라 터미널 창을 띄웠어'
        return False, note + '못 열었어' if note else '터미널 창을 못 찾았어'
    return False, '이 세션은 열 수 있는 창이 없어'


def on_screen(tm, n):
    """tmux는 화면을 읽을 수 있어서, 그 번호가 정말 떠 있는지 봄."""
    scr = text(tm[0] + ['capture-pane', '-p', '-t', tm[1]]) or ''
    return bool(re.search(r'^[\s│|]*[❯›>]?\s*%d\.\s' % n, scr, re.M))


def send_key(s, key, back=False):
    """세션이 도는 터미널에 키 하나. 맞는 창과 탭인지 확인한 뒤에만 보냄. back이면 보던 창으로 돌아감. (성공, 보여줄 말)"""
    pid = s.get('pid')
    if not pid or not proc_stat(pid)[1]:
        return False, '앱에서 만든 세션은 앱에서 눌러줘'
    tm = tmux_of(pid)
    if tm and key != 'space':   # tmux는 그 칸을 콕 집어서 보낼 수 있어서 창을 안 바꿈
        r = run(tm[0] + (['send-keys', '-t', tm[1], 'Escape'] if key == 'Escape' else ['send-keys', '-l', '-t', tm[1], key]))
        return (r is not None and r.returncode == 0), '키를 못 보냈어'
    was = active_window()
    w = show_terminal(pid, s.get('raw') or s.get('name', ''), s.get('also') or ())
    if w is None:
        return False, '이 세션의 터미널 창을 못 찾았어'
    if not w[1]:
        return False, '어느 탭인지 몰라서 안 눌렀어. 세션에 /rename으로 이름을 붙여줘'
    if not has_keys(w[0]):
        return False, '창이 바뀌어서 안 눌렀어'
    r = run(['xdotool', 'key', '--clearmodifiers', key])
    if back and was and was != w[0]:
        time.sleep(0.15)
        raise_window(was)
    return (r is not None and r.returncode == 0), '키를 못 보냈어'


def waiting_now(s):
    """지금 이 순간 이 세션이 정말 답을 기다리는지 Claude Code에 다시 물음. permission, input, None 중 하나."""
    for r in list_sessions() or []:
        if r['sessionId'] == s['id'] and r['pid'] == s.get('pid') and r.get('status') == 'waiting':
            return 'permission' if 'permission' in str(r.get('waitingFor')) else 'input'
    return None


def step(q):
    """질문 묶음에서 지금 떠 있는 것: (보기 개수, 보기 이름들, 여러 개 고르기인지, 이번이 마지막인지). 어디인지 모르면 마지막 여부가 None."""
    k = len(q['n'])
    if q['lost']:
        return min(q['n']), [], any(q['multi']), None
    if q['at'] >= k:   # 질문이 둘 이상이면 끝에 확인 화면이 하나 더 나옴
        return 2, ['제출', '취소'], False, True
    return q['n'][q['at']], q['labels'][q['at']], q['multi'][q['at']], k == 1


def answer(s, n):
    """기다리는 세션에 번호 하나로 대답. (성공, 보여줄 말)"""
    # 질문이 막 뜬 순간의 키는 Claude Code가 안 받아서 잠깐 기다림
    time.sleep(max(0, min(1.2, 1.2 - (time.time() - s.get('since', 0)))))
    kind = waiting_now(s)
    if not kind:
        return False, s['name'] + ' 세션은 지금 답을 안 기다려'
    pid = s.get('pid')
    tm = tmux_of(pid) if pid else None
    q = s.get('choices')
    if tm:
        if not on_screen(tm, n):
            return False, '화면에 %d번이 없어' % n
    elif kind == 'input':
        # 없는 번호를 누르면 글자로 들어가 버려서, 몇 번까지 있는지 알 때만 보냄
        if not q:
            return False, '몇 번까지 있는지 몰라서 안 눌렀어. 터미널에서 골라줘'
    top, _, multi, last = step(q) if q else (4, [], False, True)
    if kind == 'input' and q and (multi or n > top):
        return False, '여러 개 고르는 질문은 터미널에서 골라줘' if multi else '%d번은 없어' % n
    done, msg = send_key(s, str(n), True)
    if done and last:   # 들어갔으면 기다림이 풀림. 안 풀리면 안 됐다고 말함
        end = time.time() + 2
        while waiting_now(s):
            if time.time() > end:
                return False, '번호가 안 들어간 것 같아. PC 화면을 봐줘'
            time.sleep(0.15)
    return done, msg


def stop(s):
    return send_key(s, 'Escape', True)
