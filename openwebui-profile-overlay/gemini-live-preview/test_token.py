"""用真实 FastAPI 路由和可控上游验证试用接口，不读真实 Key 或发外网请求。"""

import importlib.util
import os
import sys
import time
import unittest
from datetime import datetime
from pathlib import Path
from types import ModuleType, SimpleNamespace
from unittest.mock import patch

from fastapi import FastAPI, Header, HTTPException
from httpx import ASGITransport, AsyncClient

TOKEN_ROUTE = '/api/v1/audio/gemini-live/token'
KEY_ROUTE = '/api/v1/audio/gemini-live/key'


async def human_fixture(x_fixture_role: str | None = Header(None), x_fixture_user: str = Header('fixture-user')):
    if x_fixture_role is None:
        raise HTTPException(401)
    return SimpleNamespace(id=x_fixture_user, role=x_fixture_role)


class ClientError(Exception):
    pass


def load_router():
    auth = ModuleType('open_webui.utils.auth')
    auth.get_human_user = human_fixture
    env = ModuleType('open_webui.env')
    env.WEBUI_SECRET_KEY = 'fixture-only-webui-secret'
    config = ModuleType('open_webui.models.config')

    class Config:
        rows = {}

        @classmethod
        def persistent_enabled_for(cls, _):
            return True

        @classmethod
        async def get(cls, name):
            return cls.rows.get(name)

        @classmethod
        async def upsert(cls, entries):
            cls.rows.update(entries)

        @classmethod
        async def delete(cls, name):
            cls.rows.pop(name, None)

    config.Config = Config
    http = ModuleType('aiohttp')
    http.ClientError = ClientError
    http.ClientTimeout = dict
    spec = importlib.util.spec_from_file_location('gemini_live_trial', Path(__file__).with_name('gemini_live.py'))
    module = importlib.util.module_from_spec(spec)
    with patch.dict(sys.modules, {'open_webui.utils.auth': auth, 'open_webui.env': env,
                                  'open_webui.models.config': config, 'aiohttp': http}):
        spec.loader.exec_module(module)
    return module


class ResponseFixture:
    def __init__(self, status, data):
        self.status, self.data = status, data

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_):
        pass

    async def json(self):
        if isinstance(self.data, Exception):
            raise self.data
        return self.data


class TokenTests(unittest.TestCase):
    def setUp(self):
        self.route = load_router()
        self.calls = []
        self.upstream = ResponseFixture(200, {'name': 'auth_tokens/fixture-token', 'private': 'unrelated'})
        app = FastAPI()
        app.include_router(self.route.router, prefix='/api/v1/audio')
        self.transport = ASGITransport(app=app)
        self.enterContext(patch.dict(os.environ, {'CHAT_GEMINI_LIVE_TEST_KEY': 'fixture-long-key'}))
        self.route.aiohttp.ClientSession = self.fake_session

    def fake_session(self, **config):
        self.calls.append(('session', config))
        fake = self.upstream
        calls = self.calls

        class Session:
            async def __aenter__(self):
                return self

            async def __aexit__(self, *_):
                pass

            def post(self, url, **options):
                calls.append((url, options))
                if isinstance(fake, Exception):
                    raise fake
                return fake

        return Session()

    def request(self, role=None, *, path=TOKEN_ROUTE, method='POST', payload=None, user='fixture-user'):
        async def post():
            async with AsyncClient(transport=self.transport, base_url='http://fixture') as client:
                headers = {'x-fixture-role': role, 'x-fixture-user': user,
                           'Authorization': 'Bearer fixture-session'} if role else {}
                return await client.request(method, path, headers=headers, json=payload)

        # ASGI 和模拟上游均在内存中立即完成，不启动需要 Windows 自连套接字的事件循环。
        pending = post()
        with patch('httpx._transports.asgi.is_running_trio', return_value=False):
            try:
                with self.assertRaises(StopIteration) as completed:
                    pending.send(None)
            finally:
                pending.close()
        return completed.exception.value

    def mint(self):
        return self.request('admin')

    def test_anonymous_and_regular_user_cannot_mint(self):
        self.assertEqual(self.request().status_code, 401)
        self.assertEqual(self.request('user').status_code, 403)
        self.assertFalse(self.calls)

    def test_only_explicit_local_test_key_is_used(self):
        with patch.dict(os.environ, {'CHAT_GEMINI_LIVE_TEST_KEY': '', 'GEMINI_API_KEY': 'not-for-this-trial'}):
            res = self.mint()
        self.assertEqual((res.status_code, res.json()['detail']), (503, 'gemini_live_not_configured'))
        self.assertFalse(self.calls)

    def test_saved_key_is_sealed_and_only_used_for_its_owner(self):
        with patch.dict(os.environ, {'CHAT_GEMINI_LIVE_TEST_KEY': ''}):
            initial = self.request('admin', path=KEY_ROUTE, method='GET')
            self.assertEqual(initial.json(), {'source': None})
            result = self.request('admin', path=KEY_ROUTE, method='PUT', payload={'key': 'fixture-saved-key'})
            self.assertEqual(result.json(), {'source': 'saved'})
            self.assertNotIn('fixture-saved-key', repr(self.route.Config.rows))
            self.assertNotIn('plgl:', self.request('admin', path=KEY_ROUTE, method='GET').text)
            other = self.request('admin', path=KEY_ROUTE, method='GET', user='other-admin')
            self.assertEqual(other.json(), {'source': None})
            self.assertEqual(self.request('user', path=KEY_ROUTE, method='PUT',
                                          payload={'key': 'not-allowed'}).status_code, 403)
            self.assertFalse(self.calls)
            self.assertEqual(self.mint().status_code, 200)
            self.assertEqual(self.calls[-1][1]['headers']['x-goog-api-key'], 'fixture-saved-key')
            removed = self.request('admin', path=KEY_ROUTE, method='DELETE')
            self.assertEqual(removed.json(), {'source': None})
            self.assertFalse(self.route.Config.rows)

    def test_scoped_token_and_no_secret_in_response(self):
        res = self.mint()
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.headers['cache-control'], 'no-store')
        self.assertEqual(set(res.json()), {'token', 'expiresAt'})
        self.assertEqual(res.json()['token'], 'auth_tokens/fixture-token')
        self.assertGreater(res.json()['expiresAt'], (time.time() + 110) * 1000)
        self.assertLessEqual(res.json()['expiresAt'], (time.time() + 120) * 1000)
        self.assertEqual(self.calls[0][1]['timeout']['total'], 8)
        url, options = self.calls[1]
        self.assertEqual(url, 'https://generativelanguage.googleapis.com/v1beta/auth_tokens')
        self.assertEqual(options['headers'], {'x-goog-api-key': 'fixture-long-key'})
        self.assertFalse(options['allow_redirects'])
        body = options['json']
        self.assertEqual(body['uses'], 1)
        self.assertEqual(body['bidiGenerateContentSetup'], {
            'model': 'models/gemini-4-live', 'generationConfig': {'responseModalities': ['AUDIO']},
        })
        expires, latest_start = map(datetime.fromisoformat, (body['expireTime'], body['newSessionExpireTime']))
        self.assertEqual((expires - latest_start).total_seconds(), 60)

    def test_known_failures_do_not_leak_or_retry(self):
        for upstream, status, detail in (
            (ResponseFixture(429, 'fixture-private'), 429, 'gemini_live_rate_limit'),
            (ResponseFixture(403, 'fixture-private'), 502, 'gemini_live_access_rejected'),
            (ResponseFixture(500, 'fixture-private'), 502, 'gemini_live_token_failed'),
            (ResponseFixture(200, {}), 502, 'gemini_live_token_failed'),
            (ResponseFixture(200, ValueError('fixture-private')), 502, 'gemini_live_token_failed'),
            (ClientError('fixture-private'), 502, 'gemini_live_token_failed'),
            (TimeoutError('fixture-private'), 504, 'gemini_live_token_timeout'),
        ):
            with self.subTest(upstream=upstream):
                self.upstream = upstream
                self.calls.clear()
                res = self.mint()
                self.assertEqual((res.status_code, res.json()), (status, {'detail': detail}))
                self.assertEqual(len(self.calls), 2)


if __name__ == '__main__':
    unittest.main()
