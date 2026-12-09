"""Private Open WebUI 0.12.5 SQLite adapter: one verified Main subject per invocation."""
import argparse
import asyncio
import hashlib
import json
import os
from pathlib import Path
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


async def native_policy():
    """读取与真实登录相同的注册、身份、域名及默认组配置；不启动 Web 服务。"""
    os.environ["ENABLE_DB_MIGRATIONS"] = "false"
    from open_webui.models.config import Config
    from open_webui.utils.oauth import get_oauth_runtime_config

    cfg = await get_oauth_runtime_config()
    if (not cfg.ENABLE_OAUTH or not cfg.ENABLE_OAUTH_SIGNUP or cfg.OAUTH_MERGE_ACCOUNTS_BY_EMAIL
            or cfg.ENABLE_OAUTH_ROLE_MANAGEMENT or cfg.ENABLE_OAUTH_GROUP_MANAGEMENT
            or cfg.DEFAULT_USER_ROLE != "user" or cfg.OAUTH_SUB_CLAIM not in ("", "sub", None)
            or await Config.get("oauth.client_id") != "parallellines-openwebui"
            or await Config.get("oauth.provider_url") != ISSUER):
        raise ValueError("incompatible_native_policy")
    return cfg.OAUTH_ALLOWED_DOMAINS, await Config.get("ui.default_group_id")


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


async def run(apply, identity):
    """仅在现有 Chat 容器内使用其私有数据库；拒绝在路径错误时创建空库。"""
    from sqlalchemy.engine import make_url
    configured = os.environ.get("DATABASE_URL")
    if configured:
        url = make_url(configured)
        if url.get_backend_name() != "sqlite" or not url.database or url.query:
            raise ValueError("unsupported_database")
        path = Path(url.database)
    else:
        path = Path(os.environ.get("DATA_DIR", "/app/backend/data")) / "webui.db"
    if not path.is_absolute() or not path.is_file():
        raise ValueError("missing_database")
    domains, group = await native_policy()
    # 与原生 OAuth 新建账号一样，密码只生成在内存中，不返回或记录。
    password = None
    if apply:
        from open_webui.utils.auth import get_password_hash
        password = await get_password_hash(secrets.token_urlsafe(32))
    with closing(sqlite3.connect(path.as_uri() + ("?mode=rw" if apply else "?mode=ro"), uri=True, timeout=5)) as db:
        db.execute("PRAGMA foreign_keys=ON")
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
            status = asyncio.run(run(args.apply, identity))
    except Exception:
        sys.exit("chat_account_provision_unavailable")
    print(json.dumps({"status": status}))
