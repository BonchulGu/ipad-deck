# ipad-deck: Claude를 위한 안내

아이패드 브라우저에 버튼판을 띄우는 리눅스용 로컬 서버. 이 파일은 저장소를 받은 사람이 Claude에게 설치나 개조를 맡길 때 읽히려고 쓴 것.

## 이름 표시 (꼭 지킬 것)

원작자는 구본철 (Bonchul Ku), https://github.com/BonchulGu/ipad-deck, Apache License 2.0.
고친 버전을 배포하거나 공개 저장소에 올릴 때:

1. `LICENSE`와 `NOTICE`를 지우지 말고 그대로 넣기. 자기 이름은 `NOTICE`에 덧붙이기.
2. README에 한 줄 남기기: `원작: ipad-deck, 구본철 (Bonchul Ku) https://github.com/BonchulGu/ipad-deck`
3. 고친 파일에는 고쳤다는 표시를 남기기 (Apache 2.0 제4조 b).
4. `web/logos/`의 회사 로고, `web/icons.json`, `src/qrcodegen.py`는 다른 사람 것. 조건은 `NOTICE`에 있음.

## 구조

| 파일 | 하는 일 |
|---|---|
| `deck.py` | 켜는 파일. `src/server.py`를 부르기만 함 |
| `src/server.py` | HTTP 서버, 세션 상태(`Hub`), 버튼 실행, 명령줄 (`check`, `pair`, `machine` 등) |
| `src/claude_jump.py` | Claude Code 세션 목록 읽기, 앱이나 터미널 창으로 열기, 번호 답 보내기 |
| `src/other_pc.py` | ssh나 도커 안의 세션 읽기 |
| `src/windows_pc.py`, `windows/` | 윈도우 PC 연결 (리눅스 쪽, 윈도우 쪽) |
| `src/lab_calendar.py` | iCal 읽기와 반복 일정 계산 |
| `mail/` | 썬더버드 부가기능 원본 |
| `plugin/` | Claude Code 플러그인. 상태와 허용 요청을 서버로 보냄 |
| `web/` | 아이패드 화면 (`index.html`, `app.js`, `style.css`), 빌드 과정 없음 |
| `bin/` | 터미널 열기, 상태줄, 버튼이 부르는 스크립트, 메모리 경고(`ipad-deck-mem`), 올리기(`publish.sh`) |
| `systemd/` | 자동 실행 서비스. `mem-watch.service`는 메모리 경고 (선택) |
| `stand/` | 거치대. `stand.py`(build123d)에서 STL, STEP을 만듦 |
| `config.example.json` | 설정 예시. `config.json`으로 복사해서 씀 |

서버는 Python 표준 라이브러리만 씀. 패키지를 더하지 말 것.
기능별 자세한 설명은 `docs/GUIDE.md`.

## 설정 순서

1. `cp config.example.json config.json`. `config.json`은 개인 설정이라 git에 안 올라감. 커밋하지 말 것.
2. `ip -4 addr`로 PC 대역을 보고 `allow`를 맞춤.
3. 쓰는 사람에게 자주 쓰는 프로그램과 사이트를 물어 `pages`의 버튼을 바꿈. 한 쪽에 세션 자리까지 20칸.
4. `python3 deck.py check`로 확인.
5. `sudo`가 필요한 명령(`apt`, `ufw`)은 직접 돌리지 말고 보여주기.
6. `python3 deck.py pair`는 쓰는 사람이 자기 터미널에서 직접 돌리게 하기. 연결 키가 나옴.
7. 아이패드에서 버튼이 눌리는 걸 확인한 뒤에 플러그인과 자동 실행(`systemd/ipad-deck.service`)을 켬.

버튼 예:

```json
{"label": "빌드", "icon": "wrench", "color": "pc", "run": ["x-terminal-emulator", "-e", "/home/me/build.sh"]}
{"label": "복사", "icon": "copy", "color": "pc", "keys": "ctrl+c"}
{"label": "GitHub", "icon": "logo:github", "color": "lab", "url": "https://github.com"}
```

동작은 `url`, `view`, `focus`, `keys`, `run`, `show`, `claude` 중 버튼마다 하나. 로고는 `web/logos/이름.png`를 넣고 `"icon": "logo:이름"`.

## 고칠 때 조심할 것

- **비밀 값:** `~/.config/ipad-deck/`의 키와 `calendar.url`, `*.xpi`는 출력하거나 커밋하지 말 것. `deck.py pair`와 `deck.py windows`는 비밀 코드를 화면에 찍으니 대신 돌리지 말 것.
- **보안 모양:** 아이패드는 "몇 쪽 몇 번 버튼"만 보내고, 실행할 명령은 PC의 `config.json`에만 있음. 아이패드가 명령이나 주소를 보내게 바꾸지 말 것. 서명 확인과 `allow` 검사도 빼지 말 것.
- **메일:** 보낸 사람과 제목만 다루고 디스크나 기록에 안 남김.
- **`web/app.js`:** 한 줄에 여러 호출이 붙어 있음. 줄 중간에 `//` 주석을 넣으면 뒤의 호출이 다 죽음.
- **다시 켜기:** `config.json`과 `web/` 파일은 저장하면 바로 반영. `src/`의 Python 파일을 고치거나 `web/logos/`에 새 그림을 넣으면 서버를 다시 켜야 함.
- **화면을 고친 뒤:** 네 탭(메인, 웹·작업, 캘린더, 메일)을 다 눌러 보고 브라우저 콘솔 오류를 확인.
- **시험:** 쓰는 중인 서버 대신 `IPAD_DECK_CONFIG`와 `IPAD_DECK_STATE`로 다른 설정과 빈 상태 폴더를 주고 다른 포트로 켜기.
- **X11 전용:** 단축키와 창 전환은 `xdotool`, `wmctrl`을 써서 Wayland에서는 안 됨.
