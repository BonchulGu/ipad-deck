"""윈도우 PC를 같은 버튼판에 붙임.

윈도우에서 windows 폴더의 start.cmd를 켜 두면 그쪽이 먼저 여기로 말을 걸고, 여기서는 할 일 하나씩만 건넴.
윈도우에는 새로 여는 포트가 없음. 주고받는 글은 이 기능만 쓰는 연결 코드(win.key)로 서명하고 암호화함.
윈도우가 할 수 있는 일은 windows/deck.cs의 Act()에 적힌 것뿐: 주소 열기, 창 앞으로, 시작 메뉴의 프로그램, 단축키, 소리, 마이크, 잠금, 받아쓰기, 세션 열기.
"""
import os
import re
import threading
import time

NAMES = {   # 리눅스 키 이름 -> 윈도우 쪽 이름
    'control_l': 'ctrl', 'control': 'ctrl', 'control_r': 'rctrl', 'shift_l': 'shift', 'shift_r': 'rshift', 'alt_l': 'alt', 'alt_r': 'ralt', 'super': 'win', 'super_l': 'win', 'meta': 'win',
    'return': 'enter', 'escape': 'esc', 'page_up': 'pageup', 'prior': 'pageup', 'page_down': 'pagedown', 'next': 'pagedown', 'equal': 'plus',
    'xf86audioplay': 'play', 'xf86audiopause': 'play', 'xf86audionext': 'next', 'xf86audioprev': 'prev', 'xf86audiostop': 'mediastop',
    'xf86audioraisevolume': 'volup', 'xf86audiolowervolume': 'voldown', 'xf86audiomute': 'volmute', 'xf86back': 'back', 'xf86forward': 'forward', 'xf86reload': 'refresh'}
SAME = set('ctrl shift alt win rctrl ralt rshift left up right down home end pageup pagedown insert delete tab enter esc space backspace print menu capslock pause plus comma minus period '
           'semicolon slash grave bracketleft backslash bracketright apostrophe'.split())
WHOLE = {'super+s': 'win+tab', 'super': 'win', 'print': 'win+shift+s', 'shift+print': 'win+shift+s', 'ctrl+alt+l': '@lock', 'super+l': '@lock', 'win+l': '@lock', 'ctrl+alt+t': '@terminal',   # 하는 일이 같은 윈도우 단축키로
         'super+a': 'win', 'xf86audiomicmute': '@mic'}
APPS = {'code': 'Visual Studio Code', 'kicad': 'KiCad', 'bambu-studio': 'Bambu Studio', 'bambustudio': 'Bambu Studio', 'google-chrome': 'Google Chrome', 'google-chrome-stable': 'Google Chrome',
        'firefox': 'Firefox', 'slack': 'Slack', 'thunderbird': 'Thunderbird', 'libreoffice': 'LibreOffice', 'claude-desktop': 'Claude', 'notion-app': 'Notion', 'notion': 'Notion', 'obsidian': 'Obsidian', 'spotify': 'Spotify',
        'gnome-calculator': '계산기', 'gedit': '메모장', 'gnome-text-editor': '메모장'}
TERMINALS = ('x-terminal-emulator', 'gnome-terminal', 'konsole', 'xterm', 'ptyxis', 'kgx', 'alacritty', 'kitty')
FILES = ('nautilus', 'dolphin', 'nemo', 'thunar')
DUET = 'https://claude.ai/messages'
KINDS = ('url', 'keys', 'app', 'focus')
CODES = {'105': 'rctrl', '108': 'ralt', '62': 'rshift', '37': 'ctrl', '64': 'alt', '50': 'shift'}


def bad(w):
    """버튼에 직접 적은 "win"이 이상하면 True. false는 '윈도우에서는 안 씀'."""
    if w is False:
        return False
    if not isinstance(w, dict) or len(w) != 1:
        return True
    k, v = next(iter(w.items()))
    if k == 'url':
        return not re.match(r'^https?://[^\s"<>^`{|}\\]+$', str(v))
    if k == 'keys':
        return not isinstance(v, str) or not v.split() or any(combo(x) is None for x in v.split())
    if k == 'app':
        return not isinstance(v, str) or not 2 <= len(v.strip()) <= 60
    if k == 'focus':
        return not (isinstance(v, list) and len(v) == 2 and all(isinstance(x, str) and x for x in v) and re.match(r'^https?://[^\s"<>^`{|}\\]+$', v[1]))
    return True


def combo(c):
    """단축키 하나를 윈도우 것으로. 모르는 키면 None."""
    low = c.lower()
    if low in WHOLE:
        return WHOLE[low]
    out = []
    for k in low.split('+'):
        k = NAMES.get(k, k)
        if not (k in SAME or k in NAMES.values() or re.match(r'^(?:[a-z0-9]|f(?:[1-9]|1\d|2[0-4]))$', k)):
            return None
        out.append(k)
    return '+'.join(out)


def press_keys(v):
    got = [combo(x) for x in v.split()]
    if None in got:
        return None
    if len(got) == 1 and got[0].startswith('@'):
        return {'@lock': {'do': 'lock'}, '@terminal': {'do': 'app', 'name': '@terminal'}, '@mic': {'do': 'micmute'}}[got[0]]
    if any(g.startswith('@') for g in got):
        return None
    # 윈도우 자체 단축키와 소리 키는 앞에 있는 창과 상관없음
    free = all(g.split('+')[0] == 'win' or g in ('play', 'next', 'prev', 'mediastop', 'volup', 'voldown', 'volmute') for g in got)
    return {'do': 'keys', 'keys': ' '.join(got), 'any': free}


def focus(title, url):
    return {'do': 'focus', 'title': title, 'url': url, 'app': url.startswith(DUET)}


def act(b):
    """config의 버튼을 윈도우가 할 일로. (할 일, 안 되는 이유). 버튼에 "win"을 적어 뒀으면 그걸 씀."""
    w = b.get('win')
    if w is False:
        return None, '윈도우에서는 안 써'
    if w:
        k, v = next(iter(w.items()))
        return ({'do': 'url', 'url': v} if k == 'url' else press_keys(v) if k == 'keys' else {'do': 'app', 'name': v.strip()} if k == 'app' else focus(*v)), ''
    if 'url' in b:
        return {'do': 'url', 'url': b['url']}, ''
    if 'focus' in b:
        return focus(*b['focus']), ''
    if 'keys' in b:
        c = press_keys(b['keys'])
        return c, '' if c else '윈도우에 없는 키야'
    if 'run' not in b:
        return None, ''
    a = b['run']
    prog, rest = os.path.basename(a[0]), ' '.join(a[1:])
    if prog == 'pactl':
        if 'set-source-mute' in a:
            return {'do': 'micmute'}, ''
        if 'set-sink-mute' in a:
            return press_keys('XF86AudioMute'), ''
        m = re.search(r'([+-])(\d+)%', rest)
        if 'set-sink-volume' in a and m:   # 윈도우 소리 키는 한 번에 2%
            k = 'volup' if m.group(1) == '+' else 'voldown'
            return {'do': 'keys', 'keys': ' '.join([k] * min(25, max(1, round(int(m.group(2)) / 2)))), 'any': True}, ''
        return None, '윈도우에서는 안 돼'
    if prog in ('loginctl', 'xdg-screensaver', 'gnome-screensaver-command') and 'lock' in rest:
        return {'do': 'lock'}, ''
    if 'duet' in prog.lower() or DUET in rest:
        return focus('Claude Duet', DUET), ''
    for x in a[1:]:
        m = re.match(r'^(?:--app=)?((?:https?|notion)://[^\s"<>^`{|}\\]+)$', x)
        if m:
            return {'do': 'url', 'url': m.group(1)}, ''
        m = re.match(r'^smb://(?:[^/@]*@)?([A-Za-z0-9._-]+)(/[^:*?"<>|\\]*)?$', x)
        if m:
            return {'do': 'share', 'path': '\\\\' + m.group(1) + (m.group(2) or '').rstrip('/').replace('/', '\\')}, ''
    if prog in ('xdg-open', 'gio') or prog in FILES:
        return {'do': 'app', 'name': '@files'}, ''
    if prog in TERMINALS:
        return {'do': 'app', 'name': '@terminal'}, ''
    base = re.split(r'[_-]?v?\d|\.appimage|\.sh$|\.py$', prog, maxsplit=1, flags=re.I)[0].lower()
    return {'do': 'app', 'name': APPS.get(prog.lower()) or APPS.get(base) or str(b['label']).strip()[:60]}, ''


def talk_key(v):
    v = str(v)
    return CODES.get(v) or NAMES.get(v.lower()) or combo(v) or 'rctrl'


class Peer:
    """붙어 있는 윈도우 PC 하나."""

    def __init__(self):
        self.cv = threading.Condition()
        self.name, self.seen, self.touched, self.locked, self.app, self.stats = '윈도우', 0.0, 0.0, False, None, {}
        self.jobs, self.done, self.n = [], {}, 0

    def alive(self):
        return time.time() - self.seen < 12

    def forget(self):
        with self.cv:
            self.seen, self.touched, self.app, self.stats, self.jobs = 0.0, 0.0, None, {}, []

    def hear(self, d, taken=()):
        """만진 지 몇 초인지와 클로드 앱 창 제목. (새로 붙었는지)"""
        with self.cv:
            fresh, now, idle = not self.alive(), time.time(), d.get('idle')
            nm = re.sub(r'[\x00-\x1f"\\]', '', str(d.get('name') or '')).strip()[:24]
            nm = nm or '윈도우'
            self.name, self.seen, self.locked = nm if nm not in taken else nm[:19] + ' 윈도우', now, bool(d.get('locked'))
            if isinstance(idle, (int, float)) and idle >= 0:
                self.touched = max(0.0, now - idle)
            self.app = str(d['app'])[:200] if d.get('app') else None
        return fresh

    def ask(self, cmd, wait=9):
        """할 일을 건네고 끝날 때까지 기다림. (성공, 보여줄 말)"""
        if not self.alive():
            return False, '윈도우 PC가 안 붙어 있어. 윈도우에서 start.cmd가 켜져 있는지 봐줘'
        with self.cv:
            self.n += 1
            me = str(self.n)
            job = dict(cmd, id=me)
            self.jobs.append(job)
            self.cv.notify_all()
            end = time.time() + wait
            while me not in self.done:
                left = end - time.time()
                if left <= 0:
                    if job in self.jobs:
                        self.jobs.remove(job)   # 늦게 실행되지 않게 거둠
                    return False, '윈도우가 답을 안 해'
                self.cv.wait(left)
            return self.done.pop(me)

    def tell(self, cmd):
        threading.Thread(target=self.ask, args=(cmd,), daemon=True).start()

    def take(self, gone, wait=20):
        """윈도우 쪽이 기다리다가 받아 감. 없으면 None."""
        end = time.time() + wait
        with self.cv:
            while not self.jobs:
                if time.time() >= end or gone():
                    return None
                self.cv.wait(min(1, max(0.01, end - time.time())))
            return None if gone() else self.jobs.pop(0)

    def finish(self, d):
        with self.cv:
            if len(self.done) > 50:
                self.done.clear()
            self.done[str(d.get('id'))] = (bool(d.get('ok')), re.sub(r'[\x00-\x1f]', ' ', str(d.get('msg') or ''))[:120])
            self.cv.notify_all()
