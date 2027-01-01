import hmac
import os
import time
from collections import deque
from functools import wraps

from flask import jsonify, request
from itsdangerous import BadData, URLSafeTimedSerializer

password = os.environ["ADMIN_PASSWORD"].encode()
secret = os.environ["ADMIN_SECRET"]
if not password or not secret:
    raise RuntimeError("Missing admin credentials")
tokens = URLSafeTimedSerializer(secret, salt=b"admin-" + password)
failures = deque()


def login():
    # Gunicorn sync workers each keep a bounded retry window.
    now = time.monotonic()
    while failures and now - failures[0] >= 60:
        failures.popleft()
    if len(failures) >= 5:
        return jsonify(error="잠시 후 다시 시도해주세요."), 429
    data = request.get_json(silent=True)
    value = data.get("password") if isinstance(data, dict) else None
    try:
        valid = isinstance(value, str) and hmac.compare_digest(value.encode(), password)
    except UnicodeEncodeError:
        valid = False
    if not valid:
        failures.append(now)
        return jsonify(error="비밀번호를 확인해주세요."), 401
    return jsonify(token=tokens.dumps("admin")), 200, {"Cache-Control": "no-store"}


def admin_only(view):
    @wraps(view)
    def protected(*args, **kwargs):
        auth = request.authorization
        if auth and auth.type == "bearer" and auth.token:
            try:
                if tokens.loads(auth.token, max_age=3600) == "admin":
                    return view(*args, **kwargs)
            except BadData:
                pass
        return jsonify(error="관리자 로그인이 필요합니다."), 401
    return protected
