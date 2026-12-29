#!/usr/bin/env python3
"""Claude Code 상태를 이 PC의 아이패드 버튼판 서버로 보냄. 서버가 꺼져 있으면 조용히 끝나고 Claude는 평소처럼 동작함."""
import json
import os
import sys
import time
import urllib.request

AT = time.time()
STATE_DIR = os.environ.get('IPAD_DECK_STATE') or os.path.expanduser('~/.config/ipad-deck')
PORT = os.environ.get('IPAD_DECK_PORT', '8790')


def claude_pid():
    """부모를 거슬러 올라가 claude 프로세스를 찾음 (터미널이 꺼지면 목록에서 빼려고)."""
    if os.path.exists('/.dockerenv'):
        return None
    pid = os.getppid()
    for _ in range(6):
        try:
            with open('/proc/%d/stat' % pid) as f:
                st = f.read()
        except OSError:
            return None
        comm = st[st.index('(') + 1:st.rindex(')')]
        if comm.startswith('claude') or comm.startswith('node') or comm == 'MainThread':
            return pid
        pid = int(st[st.rindex(')') + 2:].split()[1])
        if pid <= 1:
            return None
    return None


def main():
    d = json.load(sys.stdin)
    with open(os.path.join(STATE_DIR, 'hook.key')) as f:
        key = f.read().strip()
    name = d.get('hook_event_name')
    keep = ['session_id', 'cwd', 'hook_event_name', 'session_title', 'source', 'tool_name', 'agent_type', 'notification_type']
    out = {k: d[k] for k in keep if k in d}
    if name == 'PermissionRequest':
        out['tool_input'] = d.get('tool_input')
    elif name == 'PreToolUse' and isinstance(d.get('tool_input'), dict):
        out['tool_input'] = {'description': str(d['tool_input'].get('description') or '')[:120]}
    elif name == 'Stop' and isinstance(d.get('background_tasks'), list):
        out['background_tasks'] = [1] * len(d['background_tasks'])
    if name == 'PreToolUse' and d.get('tool_name') == 'AskUserQuestion':   # 보기 개수와 이름. 없는 번호를 안 누르게
        qs = [q for q in (d.get('tool_input') or {}).get('questions') or [] if isinstance(q, dict)]
        if qs:
            out['_ask'] = {'n': [len(q.get('options') or []) for q in qs], 'multi': [bool(q.get('multiSelect')) for q in qs],
                           'labels': [[str(o.get('label') if isinstance(o, dict) else o)[:40] for o in q.get('options') or []] for q in qs]}
    out['_at'] = AT
    out['_pid'] = claude_pid()
    out['_remote'] = os.environ.get('CLAUDE_CODE_BRIDGE_SESSION_ID', '')  # 리모트가 켜져 있을 때만 있음
    ask = name == 'PermissionRequest'
    req = urllib.request.Request('http://127.0.0.1:%s/hook/%s' % (PORT, 'permission' if ask else 'event'),
                                 json.dumps(out).encode(), {'Authorization': 'Bearer ' + key, 'Content-Type': 'application/json'})
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with opener.open(req, timeout=600 if ask else 2) as r:
        ans = json.load(r)
    if ask and ans.get('decision') in ('allow', 'deny'):
        dec = {'behavior': ans['decision']}
        if ans['decision'] == 'deny':
            dec['message'] = '사용자가 아이패드 버튼판에서 거절했습니다.'
        print(json.dumps({'hookSpecificOutput': {'hookEventName': 'PermissionRequest', 'decision': dec}}, ensure_ascii=False))


if __name__ == '__main__':
    try:
        main()
    except Exception:
        pass
    sys.exit(0)
