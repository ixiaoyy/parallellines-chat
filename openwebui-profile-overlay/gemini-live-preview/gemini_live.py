"""管理员自己的 Gemini 凭据与一次性通话令牌。"""

import base64
import hashlib
import logging
import os
from datetime import datetime, timedelta, timezone

import aiohttp
from cryptography.fernet import Fernet, InvalidToken
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse

from open_webui.env import WEBUI_SECRET_KEY
from open_webui.models.config import Config
from open_webui.utils.auth import get_human_user

router = APIRouter()
log = logging.getLogger(__name__)

MODEL = 'models/gemini-4-live'
AUTH_URL = 'https://generativelanguage.googleapis.com/v1beta/auth_tokens'
MAX_CALL_SECONDS = 120
KEY_PREFIX = 'plgl:v1:'


async def gemini_admin(request: Request, user=Depends(get_human_user)):
    """只允许带会话 Bearer 的 Chat 管理员操作；不接受个人 API Key 或纯 Cookie 请求。"""
    if user.role != 'admin' or not request.headers.get('authorization', '').lower().startswith('bearer '):
        raise HTTPException(403, 'gemini_live_admin_required')
    return user


def config_key(user_id: str) -> str:
    """用当前会话的账号标识定位一个独立凭据项；不读取其他用户配置。"""
    return 'parallellines.gemini_live.key.' + hashlib.sha256(user_id.encode()).hexdigest()


def cipher(user_id: str) -> Fernet:
    """沿用 Chat 的稳定秘密派生 Fernet，隔离 Gemini 凭据及不同账号。"""
    if not WEBUI_SECRET_KEY:
        raise HTTPException(503, 'gemini_live_storage_unavailable')
    domain = b'parallellines:gemini-live:key:v1:' + user_id.encode()
    key = HKDF(algorithm=hashes.SHA256(), length=32, salt=None, info=domain).derive(WEBUI_SECRET_KEY.encode())
    return Fernet(base64.urlsafe_b64encode(key))


def test_key() -> str:
    """保留已明确设置的本地试用变量；生产不配置该变量，由每个管理员保存自己的 Key。"""
    return os.environ.get('CHAT_GEMINI_LIVE_TEST_KEY', '').strip()


def settings_response(source=None):
    """只返回配置状态，不返回明文或密文。"""
    return JSONResponse({'source': source}, headers={'Cache-Control': 'no-store'})


@router.get('/gemini-live/key')
async def get_key_status(user=Depends(gemini_admin)):
    """回显当前管理员的配置来源，不解密 Key。"""
    stored = await Config.get(config_key(user.id))
    return settings_response('saved' if stored else 'environment' if test_key() else None)


@router.put('/gemini-live/key')
async def save_key(request: Request, user=Depends(gemini_admin)):
    """仅在管理员明确保存时加密写入；不验证上游或产生模型调用。"""
    try:
        payload = await request.json()
    except ValueError:
        raise HTTPException(400, 'gemini_live_invalid_key') from None
    key = payload.get('key') if isinstance(payload, dict) else None
    if not isinstance(key, str):
        raise HTTPException(400, 'gemini_live_invalid_key')
    key = key.strip()
    if not 1 <= len(key) <= 512 or any(not ('!' <= char <= '~') for char in key):
        raise HTTPException(400, 'gemini_live_invalid_key')
    name = config_key(user.id)
    if not Config.persistent_enabled_for(name):
        raise HTTPException(503, 'gemini_live_storage_unavailable')
    await Config.upsert({name: KEY_PREFIX + cipher(user.id).encrypt(key.encode()).decode()})
    return settings_response('saved')


@router.delete('/gemini-live/key')
async def clear_key(user=Depends(gemini_admin)):
    """只删除当前账号的已存凭据；不会调用 Google 或修改启动环境。"""
    await Config.delete(config_key(user.id))
    return settings_response('environment' if test_key() else None)


async def get_call_key(user_id: str) -> str:
    """先读取当前管理员的加密凭据，不以启动变量掩盖解密失败。"""
    value = await Config.get(config_key(user_id))
    if value is None:
        return test_key()
    if not isinstance(value, str) or not value.startswith(KEY_PREFIX):
        raise HTTPException(503, 'gemini_live_key_unreadable')
    try:
        return cipher(user_id).decrypt(value[len(KEY_PREFIX):].encode()).decode()
    except (InvalidToken, UnicodeError):
        raise HTTPException(503, 'gemini_live_key_unreadable') from None


@router.post('/gemini-live/token')
async def create_preview_token(user=Depends(gemini_admin)):
    """用当前管理员的 Key 签发单次、限模型的短期令牌；不接收音视频。"""
    key = await get_call_key(user.id)
    if not key:
        raise HTTPException(503, 'gemini_live_not_configured')

    now = datetime.now(timezone.utc)
    expires = now + timedelta(seconds=MAX_CALL_SECONDS)
    # 只允许打开一通指定模型的语音回复会话，挂断后不能用同一令牌重连。
    payload = {
        'uses': 1,
        'newSessionExpireTime': (now + timedelta(seconds=60)).isoformat(),
        'expireTime': expires.isoformat(),
        'bidiGenerateContentSetup': {
            'model': MODEL,
            'generationConfig': {'responseModalities': ['AUDIO']},
        },
    }
    try:
        timeout = aiohttp.ClientTimeout(total=8, connect=3, sock_read=5)
        async with aiohttp.ClientSession(timeout=timeout, trust_env=True) as session:
            async with session.post(
                AUTH_URL, headers={'x-goog-api-key': key}, json=payload, allow_redirects=False
            ) as upstream:
                if upstream.status == 429:
                    raise HTTPException(429, 'gemini_live_rate_limit')
                if upstream.status in (401, 403):
                    raise HTTPException(502, 'gemini_live_access_rejected')
                if upstream.status != 200:
                    log.warning('gemini_live_token_rejected upstream_status=%d', upstream.status)
                    raise HTTPException(502, 'gemini_live_token_failed')
                data = await upstream.json()
    except TimeoutError:
        raise HTTPException(504, 'gemini_live_token_timeout') from None
    except (aiohttp.ClientError, ValueError):
        raise HTTPException(502, 'gemini_live_token_failed') from None

    token = data.get('name') if isinstance(data, dict) else None
    if not isinstance(token, str) or not token:
        raise HTTPException(502, 'gemini_live_token_failed')
    return JSONResponse(
        {'token': token, 'expiresAt': int(expires.timestamp() * 1000)},
        headers={'Cache-Control': 'no-store'},
    )
