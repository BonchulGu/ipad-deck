#!/usr/bin/env python3
"""버튼판을 켜는 파일. 진짜 코드는 src/에 있음. 명령 목록은 python3 deck.py help"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), 'src'))
import server  # noqa: E402

if __name__ == '__main__':
    sys.exit(server.main())
