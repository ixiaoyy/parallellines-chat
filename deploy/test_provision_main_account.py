"""Synthetic SQLite contracts for the private Chat projection; never uses a runtime database."""
import importlib.util
from pathlib import Path
import sqlite3
import unittest

spec = importlib.util.spec_from_file_location("projection", Path(__file__).with_name("provision-main-account.py"))
adapter = importlib.util.module_from_spec(spec)
spec.loader.exec_module(adapter)


class ProjectionTests(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        self.db.executescript("""
          CREATE TABLE user(id TEXT PRIMARY KEY,email TEXT UNIQUE,name TEXT,role TEXT,profile_image_url TEXT,
            oauth JSON,last_active_at INTEGER,created_at INTEGER,updated_at INTEGER);
          CREATE TABLE auth(id TEXT PRIMARY KEY,email TEXT,password TEXT,active INTEGER,session_stamp TEXT);
          CREATE TABLE "group"(id TEXT PRIMARY KEY);
          CREATE TABLE group_member(id TEXT PRIMARY KEY,group_id TEXT,user_id TEXT,created_at INT,updated_at INT);
          INSERT INTO "group" VALUES('normal');
          INSERT INTO user(id,email,role) VALUES('recovery','private@example.invalid','admin');
        """)

    def call(self, sub="12", email=None, apply=True):
        identity = adapter.profile({"subject": sub, "username":"小明", "email":email})
        return adapter.provision(self.db, identity, apply=apply, domains=["*"], group="normal", password="unused")

    def test_phone_projection_matches_oidc_and_replay_preserves_account(self):
        self.assertEqual(self.call(apply=False), "missing")
        self.assertEqual(self.call(), "created")
        row = self.db.execute("SELECT id,email FROM user WHERE json_extract(oauth,'$.oidc.sub')='12'").fetchone()
        self.assertTrue(row[1].endswith("@phone-account.invalid"))
        self.assertEqual(self.call(email="changed@example.invalid"), "present")
        self.assertEqual(self.db.execute("SELECT count(*) FROM group_member").fetchone()[0],1)
        self.assertEqual(self.db.execute("SELECT email FROM user WHERE id=?", (row[0],)).fetchone()[0], row[1])
        with self.db: self.db.execute("UPDATE auth SET active=0 WHERE id=?", (row[0],))
        self.assertEqual(self.call(), "conflict")

    def test_email_collision_does_not_adopt_or_merge_and_failure_is_atomic(self):
        self.assertEqual(self.call(email="private@example.invalid"), "conflict")
        with self.db: self.db.execute("CREATE TRIGGER deny_group BEFORE INSERT ON group_member BEGIN SELECT RAISE(ABORT,'fixture'); END")
        with self.assertRaises(sqlite3.IntegrityError): self.call(email="new@example.invalid")
        self.assertEqual(self.db.execute("SELECT count(*) FROM auth").fetchone()[0], 0)
        self.assertEqual(self.db.execute("SELECT count(*) FROM user").fetchone()[0], 1)

    def test_native_policy_uses_current_group_and_rejects_oauth_overrides(self):
        self.db.execute("CREATE TABLE config(key TEXT PRIMARY KEY, value TEXT NOT NULL)")
        self.db.execute("INSERT INTO config VALUES(?,?)", ("ui.default_group_id", '"normal"'))
        env = {
            "ENABLE_OAUTH_SIGNUP": "true", "DEFAULT_USER_ROLE": "user",
            "MAIN_UNIFIED_LOGIN_ENABLED": "true", "OAUTH_CLIENT_ID": "parallellines-openwebui",
            "OPENID_PROVIDER_URL": adapter.ISSUER,
        }
        self.assertEqual(adapter.native_policy(self.db, env), (["*"], "normal"))
        with self.assertRaises(ValueError):
            adapter.native_policy(self.db, {**env, "ENABLE_OAUTH_PERSISTENT_CONFIG": "true"})
