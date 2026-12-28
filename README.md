# ipad-deck

![버튼판 메인 화면](docs/images/main.png)

**아이패드 미니를 PC 옆에 두고 쓰는 버튼판.** 어느 Claude Code 세션이 답을 기다리는지 한눈에 보고, 눌러서 바로 열고, 프로그램과 단축키도 한 번에 눌러. 아이패드에는 앱을 안 깔고 웹 페이지만 띄워.

| 프로그램, 사이트, 단축키 | Claude 허용 요청에 바로 답하기 |
|---|---|
| ![웹, 작업 화면](docs/images/work.png) | ![허용 요청 화면](docs/images/ask.png) |
| **캘린더** | **메일 (보낸 사람과 제목만)** |
| ![캘린더 화면](docs/images/calendar.png) | ![메일 화면](docs/images/mail.png) |

<sub>그림 속 세션, 일정, 메일은 모두 지어낸 예시야.</sub>

## 할 수 있는 것

- **세션 버튼:** 빨강은 답변 필요, 초록은 작업 중, 파랑은 끝났는데 확인 안 함. 누르면 그 세션이 열려.
- **1~4번, 말하기:** Claude 질문에 번호로 답하고, 받아쓰기를 켜고 꺼.
- **여러 PC:** ssh나 도커 안의 세션도 같이 보이고, 윈도우 PC도 붙일 수 있어.
- **윗줄:** Claude 사용량, CPU, 메모리, GPU.
- **거치대:** 각도 5단계 3D 프린트 파일이 [stand/](stand)에 있어.

## 설치

우분투(X11)와 Python 3가 필요해. Python 패키지는 따로 안 깔아.

```bash
sudo apt install xdotool wmctrl
git clone https://github.com/BonchulGu/ipad-deck.git ~/ipad-deck
cd ~/ipad-deck
cp config.example.json config.json   # allow를 네 공유기 대역으로 고쳐
python3 deck.py check                # 설정 확인
python3 deck.py                      # 켜기
```

다른 터미널에서 `python3 ~/ipad-deck/deck.py pair`를 돌리고, 나온 QR을 아이패드로 찍은 뒤 **공유 > 홈 화면에 추가**하면 끝이야.

방화벽, 자동 실행, Claude Code 플러그인, 캘린더, 메일, 윈도우는 [자세한 설명서](docs/GUIDE.md)에 있어.

> QR과 연결 키는 비밀번호와 같아. 화면 내용은 암호화되지 않으니(메일만 암호화) 믿는 네트워크에서만 써.

## Claude한테 맡겨서 내 것으로 바꾸기

저장소를 받은 폴더에서 Claude Code를 켜고 이렇게 말해. 구조와 조심할 점은 [CLAUDE.md](CLAUDE.md)에 적어 뒀어.

```
CLAUDE.md를 읽고, 내 PC에 맞게 버튼판을 설정해줘. 버튼은 내가 자주 쓰는 프로그램으로 바꾸고 싶어.
```

## 폴더

| 폴더 | 내용 |
|---|---|
| `deck.py` | 켜는 파일 |
| [src/](src) | 서버 코드 (Python) |
| [web/](web) | 아이패드 화면 |
| [plugin/](plugin) | Claude Code 플러그인 |
| [windows/](windows), [mail/](mail) | 윈도우 PC 연결, 썬더버드 부가기능 |
| [bin/](bin), [systemd/](systemd) | 보조 스크립트, 자동 실행 |
| [docs/](docs), [stand/](stand) | 자세한 설명서와 그림, 거치대 파일 |

## 라이선스

[Apache License 2.0](LICENSE). 고쳐 쓰고 다시 배포해도 돼. 대신 [NOTICE](NOTICE)의 이름을 함께 남겨줘.

```
원작: ipad-deck, 구본철 (Bonchul Ku) https://github.com/BonchulGu/ipad-deck
```

회사와 프로그램 로고, Lucide 아이콘, QR 라이브러리는 각자의 라이선스를 따라 ([NOTICE](NOTICE) 참고).
이 저장소는 받기 전용이야. 고치고 싶으면 fork해서 네 저장소에서 해줘.
