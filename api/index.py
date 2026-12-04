"""Vercel 파일 기반 함수(/api 디렉터리) 방식으로 배포될 때를 위한 얇은 래퍼.

Vercel 은 Flask 앱을 감지하면 이 파일 대신 루트 `app.py` 를 단일 함수로 쓰고
모든 요청을 그쪽으로 보냅니다. 그래도 `/api` 디렉터리 방식으로 떨어지는 경우를
대비해 같은 앱을 여기서 다시 노출합니다. (로직은 app.py 한 곳에만 있습니다)
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app import app  # noqa: E402,F401
