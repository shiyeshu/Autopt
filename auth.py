# auth.py - 鉴权模块
# 简单的 Token 会话鉴权（无第三方依赖）：
#   - 密码: PBKDF2-HMAC-SHA256（标准库 hashlib）
#   - 会话: 随机 token 存内存，带过期时间；重启后需重新登录
# 用户存储于 SQLite（data/autopt.db 的 users 表）。
import hashlib
import hmac
import os
import secrets
import threading
import time

import database as db

TOKEN_TTL = 7 * 24 * 3600  # 7 天
_PBKDF2_ITER = 200_000

# AUTH_PASSWORD 从 DB settings 读取（全量 DB 化）；缺失时首次启动随机生成
try:
    _auth_pwd = db.get_setting("AUTH_PASSWORD", "") or ""
except Exception:
    _auth_pwd = ""
_default_password = os.environ.get("AUTOPT_INITIAL_ADMIN_PASSWORD") or str(_auth_pwd).strip()


def _hash_password(password: str, salt: str) -> str:
    return hashlib.pbkdf2_hmac(
        "sha256", password.encode("utf-8"), salt.encode("utf-8"), _PBKDF2_ITER
    ).hex()


def _ensure_default_user():
    """确保存在默认用户（admin），首次启动自动创建。"""
    if not db.has_users():
        password = _default_password
        if not password:
            password = secrets.token_urlsafe(24)
            path = db.DB_PATH.parent / "initial-admin-password.txt"
            path.write_text(password + "\n", encoding="utf-8")
            import logging
            logging.getLogger("uvicorn.error").info("Initial admin password saved locally: %s", path)
            try:
                path.chmod(0o600)
            except OSError:
                pass
        salt = secrets.token_hex(16)
        db.create_user("admin", _hash_password(password, salt), salt)


class AuthManager:
    def __init__(self):
        self._tokens: dict = {}  # token -> (username, expire_ts)
        self._lock = threading.Lock()
        _ensure_default_user()

    def verify_login(self, username: str, password: str) -> bool:
        user = db.get_user(username)
        if not user:
            return False
        calc = _hash_password(password, user["salt"])
        return hmac.compare_digest(calc, user["password_hash"])

    def create_token(self, username: str) -> str:
        token = secrets.token_hex(32)
        with self._lock:
            self._tokens[token] = (username, time.time() + TOKEN_TTL)
        return token

    def validate(self, token: str) -> str | None:
        """校验 token，返回用户名；无效/过期返回 None。"""
        if not token:
            return None
        with self._lock:
            rec = self._tokens.get(token)
            if not rec:
                return None
            username, exp = rec
            if time.time() > exp:
                self._tokens.pop(token, None)
                return None
            return username

    def revoke(self, token: str):
        with self._lock:
            self._tokens.pop(token, None)

    def change_password(self, username: str, old_password: str, new_password: str) -> bool:
        """修改密码（旧密码正确才允许）。"""
        if not self.verify_login(username, old_password):
            return False
        salt = secrets.token_hex(16)
        db.update_user_password(username, _hash_password(new_password, salt), salt)
        return True

    def change_username(self, username: str, password: str, new_username: str) -> str | None:
        """修改用户名（需校验密码）；成功返回新用户名，失败返回 None。"""
        if not self.verify_login(username, password):
            return None
        new_username = (new_username or "").strip()
        if not new_username or new_username == username:
            return None
        if not db.update_username(username, new_username):
            return None
        # 使该用户所有 token 失效（改名后需重新登录）
        with self._lock:
            expired = [t for t, (u, _) in self._tokens.items() if u == username]
            for t in expired:
                self._tokens.pop(t, None)
        return new_username


auth_manager = AuthManager()
