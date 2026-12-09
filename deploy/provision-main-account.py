"""Private Open WebUI 0.12.5 SQLite adapter: one verified Main subject per invocation."""
import argparse
import hashlib
import json
import os
from pathlib import Path
from urllib.parse import unquote, urlsplit
import re
import secrets
import sqlite3
import sys
import time
import uuid
from contextlib import closing, redirect_stderr, redirect_stdout

ISSUER = "https://pingxingxian.space/auth/oidc/.well-known/openid-configuration"


def profile(record):
    """只接收开户队列重查的三项资料；手机号账号的内部地址与发行方完全一致。"""
    if not isinstance(record, dict) or set(record) != {"subject", "username", "email"}:
        raise ValueError("invalid_profile")
    sub, name, email = record["subject"], record["username"], record["email"]
    if not isinstance(sub, str) or not re.fullmatch(r"[1-9][0-9]{0,18}", sub):
        raise ValueError("invalid_subject")
    if not isinstance(name, str) or not 1 <= len(name) <= 32 or name != name.strip() or not name.isprintable():
        raise ValueError("invalid_name")
    if email is None:
        tag = hashlib.sha256(f"pingx:openwebui:v1:{sub}".encode()).hexdigest()[:40]
        email = f"{tag}@phone-account.invalid"
    elif not isinstance(email, str) or len(email) > 255 or not re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+", email):
        raise ValueError("invalid_email")
    return sub, name, email.lower()


def native_policy(db, env):
    """只支持固定生产基线；不导入 Open WebUI 启动链、外部客户端或迁移。"""
    def enabled(key, fallback="false"):
        return env.get(key, fallback).lower() == "true"

    if (
        not enabled("ENABLE_OAUTH", "true")
        or not enabled("ENABLE_OAUTH_SIGNUP")
        or not enabled("MAIN_UNIFIED_LOGIN_ENABLED")
        or enabled("ENABLE_OAUTH_PERSISTENT_CONFIG")
        or enabled("OAUTH_MERGE_ACCOUNTS_BY_EMAIL")
        or enabled("ENABLE_OAUTH_ROLE_MANAGEMENT")
        or enabled("ENABLE_OAUTH_GROUP_MANAGEMENT")
        or env.get("DEFAULT_USER_ROLE") != "user"
        or env.get("OAUTH_SUB_CLAIM") not in ("", "sub", None)
        or env.get("OAUTH_CLIENT_ID") != "parallellines-openwebui"
        or env.get("OPENID_PROVIDER_URL") != ISSUER
    ):
        raise ValueError("incompatible_native_policy")
    group = env.get("DEFAULT_GROUP_ID", "")
    if enabled("ENABLE_PERSISTENT_CONFIG", "true"):
        row = db.execute("SELECT value FROM config WHERE key=?", ("ui.default_group_id",)).fetchone()
        if row is not None:
            group = json.loads(row[0])
    if group is not None and not isinstance(group, str):
        raise ValueError("invalid_native_group")
    return [value.strip() for value in env.get("OAUTH_ALLOWED_DOMAINS", "*").split(",")], group


def provision(db, identity, *, apply, domains, group, password):
    """按原生 oidc.sub 查找；新账号、不可知密码和默认组在一次事务里写入，不创建会话。"""
    sub, name, email = identity
    if "*" not in domains and email.rsplit("@", 1)[1] not in domains:
        return "conflict"
    with db:
        db.execute("BEGIN IMMEDIATE" if apply else "BEGIN")
        matches = db.execute("""
            SELECT u.id,a.active FROM user u LEFT JOIN auth a ON a.id=u.id
            WHERE CAST(json_extract(u.oauth,'$.oidc.sub') AS TEXT)=? LIMIT 2
        """, (sub,)).fetchall()
        if matches:
            return "present" if len(matches) == 1 and matches[0][1] == 1 else "conflict"
        # 不按邮箱认领旧账号，也不触发原生系统首个用户自动成为管理员的流程。
        if (not db.execute("SELECT 1 FROM user WHERE role='admin' LIMIT 1").fetchone()
                or db.execute("SELECT 1 FROM user WHERE lower(email)=? LIMIT 1", (email,)).fetchone()
                or db.execute("SELECT 1 FROM auth WHERE lower(email)=? LIMIT 1", (email,)).fetchone()
                or (group and not db.execute('SELECT 1 FROM "group" WHERE id=?', (group,)).fetchone())):
            return "conflict"
        if not apply:
            return "missing"
        uid, now = str(uuid.uuid4()), int(time.time())
        db.execute("""INSERT INTO user(id,email,name,role,profile_image_url,oauth,last_active_at,created_at,updated_at)
                      VALUES(?,?,?,'user','/user.png',?,?,?,?)""",
                   (uid, email, name, json.dumps({"oidc": {"sub": sub}}), now, now, now))
        db.execute("INSERT INTO auth(id,email,password,active,session_stamp) VALUES(?,?,?,1,?)",
                   (uid, email, password, str(uuid.uuid4())))
        if group:
            db.execute("INSERT INTO group_member(id,group_id,user_id,created_at,updated_at) VALUES(?,?,?,?,?)",
                       (str(uuid.uuid4()), group, uid, now, now))
        return "created"


def run(apply, identity):
    """仅使用现有 Chat 的 SQLite 文件，错误路径绝不新建库。"""
    configured = os.environ.get("DATABASE_URL")
    if configured:
        url = urlsplit(configured)
        if url.scheme not in {"sqlite", "sqlite+aiosqlite"} or url.netloc or url.query or url.fragment:
            raise ValueError("unsupported_database")
        path = Path(unquote(url.path.removeprefix("/")))
    else:
        path = Path(os.environ.get("DATA_DIR", "/app/backend/data")) / "webui.db"
    if not path.is_absolute() or not path.is_file():
        raise ValueError("missing_database")
    password = None
    if apply:
        # 与固定上游的哈希算法一致，不依赖整套 Web 服务初始化。
        temporary = secrets.token_urlsafe(32)
        mode = os.environ.get("PASSWORD_HASH_ALGORITHM", "bcrypt").lower()
        if mode == "bcrypt":
            import bcrypt
            password = bcrypt.hashpw(temporary.encode(), bcrypt.gensalt()).decode()
        elif mode == "argon2":
            from argon2 import PasswordHasher
            password = PasswordHasher().hash(temporary)
        else:
            raise ValueError("unsupported_password_hash")
    with closing(sqlite3.connect(path.as_uri() + ("?mode=rw" if apply else "?mode=ro"), uri=True, timeout=5)) as db:
        db.execute("PRAGMA foreign_keys=ON")
        domains, group = native_policy(db, os.environ)
        return provision(db, identity, apply=apply, domains=domains, group=group, password=password)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    try:
        data = sys.stdin.buffer.read(2049)
        if len(data) > 2048:
            raise ValueError("invalid_profile")
        identity = profile(json.loads(data))
        # 原生组件可能在导入时输出日志；私有协议只回传固定状态。
        with open(os.devnull, "w") as quiet, redirect_stdout(quiet), redirect_stderr(quiet):
            status = run(args.apply, identity)
    except Exception:
        sys.exit("chat_account_provision_unavailable")
    print(json.dumps({"status": status}))
