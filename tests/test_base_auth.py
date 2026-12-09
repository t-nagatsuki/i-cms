#!/usr/bin/python3
# -*- coding: utf-8 -*-
"""
認証クラス（BaseAuth）の差し替えの単体テスト

認証の処理そのもの（トークン・ログイン確認）はtest_api_handler.pyがハンドラ経由で検証する。
ここでは、BaseAuthを継承したクラスでオーバーライドした処理が、ハンドラ経由の呼び出し・
アクセス制御（proc_access）で使われることと、サーバー起動時の読込（initialize_auth）を検証する。
"""

import os
import sys
import shutil
import tempfile
from types import ModuleType, SimpleNamespace
from unittest import TestCase
sys.path.append(os.path.join(os.path.dirname(__file__), '..'))
from tornado.options import define, options
from functions.auth.base_auth import BaseAuth
from functions.handler.base_handler import BaseHandler
from functions.handler.api_handler import ApiHandler

def define_option(name, default):
	"""未定義の場合だけ設定を定義する（ほかのテストと定義が重なってもよいように）"""
	if name not in options:
		define(name, default=default, type=type(default))

class HeaderAuth(BaseAuth):
	"""トークンをX-Tokenヘッダで受け取り、有効期限を変えた認証クラス"""
	TOKEN_IDLE_TIMEOUT_MINUTES = 120

	def extract_token(self, handler):
		return handler.request.headers.get("X-Token") or None

class AllowAllAuth(BaseAuth):
	"""ログイン・権限を常に通す認証クラス"""
	def check_login(self, handler):
		handler.prm_cmn["account_id"] = "guest"
		return True

	def check_auth(self, handler, need_auth):
		return True

def new_handler(auth=None):
	"""Tornadoのアプリケーション・リクエスト無しでハンドラを生成する"""
	handler = ApiHandler.__new__(ApiHandler)
	BaseHandler.initialize(handler, [], None, auth)
	return handler

class TestHandlerAuth(TestCase):
	"""ハンドラが使う認証クラス"""

	def test_default_auth(self):
		"""認証クラスを渡さない場合（initializeを通らない場合も含む）はBaseAuthを使う"""
		self.assertIs(type(new_handler().auth), BaseAuth)
		self.assertIs(type(ApiHandler.__new__(ApiHandler).auth), BaseAuth)

	def test_custom_auth_is_per_handler(self):
		"""渡した認証クラスはそのハンドラだけが使い、既定値（クラス属性）は変えない"""
		auth = HeaderAuth()
		self.assertIs(new_handler(auth).auth, auth)
		self.assertIs(type(new_handler().auth), BaseAuth)

class TestCustomAuth(TestCase):
	"""オーバーライドした処理が、ハンドラ経由の呼び出しで使われる"""

	def setUp(self):
		from functions.define.base_define import BaseDefine
		from functions.data.control_tinydb import ControlTinyDB
		define_option("secrets_key", "12345678901234567890123456789012")
		self.ctrl = ControlTinyDB(None)
		for tbl in BaseDefine("define/tables/db_control.xml").dict.values():
			self.ctrl.tables[tbl["id"]] = tbl
		self.ctrl.insert("tbl_account", [{"id": 0, "user_id": "admin", "name": "管理者",
										  "admin": True, "is_active": True}])
		self.handler = new_handler(HeaderAuth())
		self.handler.ctrl_db = {"db_control": self.ctrl}
		self.token = self.handler.create_token(0)
		self.handler.refresh_token(0, self.token)

	def test_check_login_uses_overridden_extract_token(self):
		"""check_loginは、オーバーライドしたトークンの取得（X-Tokenヘッダ）を使う"""
		self.handler.request = SimpleNamespace(headers={"Authorization": "Bearer " + self.token})
		self.assertFalse(self.handler.check_login())
		self.handler.request = SimpleNamespace(headers={"X-Token": self.token})
		self.assertTrue(self.handler.check_login())
		self.assertEqual(self.handler.prm_cmn["account_data"]["user_id"], "admin")
		self.assertTrue(self.handler.prm_cmn["admin"])

	def test_token_expires_uses_overridden_timeout(self):
		"""トークンの有効期限は、オーバーライドした無操作タイムアウトで計算する"""
		from datetime import datetime, timedelta
		expires_at = datetime.strptime(self.handler.get_token_expires_at(), "%Y-%m-%d %H:%M:%S")
		minutes = (expires_at - datetime.now()) / timedelta(minutes=1)
		self.assertTrue(119 < minutes <= 120, minutes)
		row = self.ctrl.db.table("tbl_account_token").all()[0]
		self.assertGreater(datetime.strptime(row["expires_at"], "%Y-%m-%d %H:%M:%S"),
						   datetime.now() + timedelta(minutes=119))

class FakeDB:
	serialize_writes = False

	def begin(self, serialize=None):
		pass

	def commit(self):
		pass

	def rollback(self):
		pass

class FakeHandler(ApiHandler):
	"""応答を記録するApiHandler"""

	def __init__(self, auth=None):
		BaseHandler.initialize(self, [], None, auth)
		self.ctrl_db = {"db_control": FakeDB()}
		self._finished = False
		self.body = []
		self.status = 200
		self.is_error = False
		self.request = SimpleNamespace(path="/api/test", headers={})

	def get_operation(self):
		return []

	def get_message(self, msg_cd, msg_prm=[]):
		return msg_cd

	def append_log(self, message, msg_type="normal"):
		pass

	def append_access_hist(self):
		pass

	def set_status(self, status_code, reason=None):
		self.status = status_code

	def set_header(self, name, value):
		pass

	def write(self, chunk):
		self.body.append(chunk)

	def finish(self, chunk=None):
		self._finished = True

class FakeApi:
	def __init__(self, need_login, need_auth):
		self.maintenance_use = False
		self.need_login = need_login
		self.need_auth = need_auth

	def get_response(self, handler, args):
		handler.view_json({"result": "ok"})

class TestProcAccessAuth(TestCase):
	"""アクセス制御（ApiHandler.proc_access）が認証クラスのログイン確認・権限確認を使う"""

	def access(self, auth, need_login, need_auth, account_auth=None):
		handler = FakeHandler(auth)
		if account_auth is not None:
			handler.prm_cmn["account_auth"] = account_auth
		handler.pages = [FakeApi(need_login, need_auth)]
		handler.proc_access("get", [])
		return handler

	def test_default_rejects_without_token(self):
		"""既定: トークンが無いリクエストは401"""
		handler = self.access(None, True, "")
		self.assertEqual(handler.status, 401)
		self.assertIn("CE-0002", handler.body[0])

	def test_default_checks_need_auth(self):
		"""既定: 必要な権限（need_auth）を持つ場合だけ処理する"""
		self.assertEqual(self.access(None, False, "更新", ["参照"]).status, 401)
		self.assertEqual(self.access(None, False, "更新", ["参照", "更新"]).body, ['{"result": "ok"}'])
		self.assertEqual(self.access(None, False, "", []).body, ['{"result": "ok"}'])

	def test_custom_check_login_and_check_auth(self):
		"""オーバーライドしたログイン確認・権限確認で判定する"""
		handler = self.access(AllowAllAuth(), True, "更新")
		self.assertEqual(handler.status, 200)
		self.assertEqual(handler.body, ['{"result": "ok"}'])
		self.assertEqual(handler.prm_cmn["account_id"], "guest")

class TestCheckLdap(TestCase):
	"""LDAP認証（LDAPを使う設定の場合だけcontrol_ldapを読み込む）"""

	def setUp(self):
		define_option("ldap", False)
		self.ldap = options.ldap
		self.addCleanup(setattr, options, "ldap", self.ldap)

	def test_disabled(self):
		"""LDAPを使わない設定ではNone（ldap3が無い環境でも動く）"""
		options.ldap = False
		self.assertIsNone(new_handler().check_ldap("user", "password"))

	def test_enabled(self):
		"""LDAPを使う設定では接続し、成功すればユーザー名、失敗すればNoneを返す"""
		class FakeLdap:
			def connect(self, domain, user, password):
				return password == "ok"

			def get_user_name(self):
				return "利用者"

		module = ModuleType("functions.common.control_ldap")
		module.ControlLdap = FakeLdap
		original = sys.modules.get("functions.common.control_ldap")
		sys.modules["functions.common.control_ldap"] = module
		def restore():
			if original is None:
				del sys.modules["functions.common.control_ldap"]
			else:
				sys.modules["functions.common.control_ldap"] = original
		self.addCleanup(restore)
		options.ldap = True
		self.assertEqual(new_handler().check_ldap("user", "ok"), "利用者")
		self.assertIsNone(new_handler().check_ldap("user", "ng"))

class TestInitializeAuth(TestCase):
	"""サーバー起動時の認証クラスの読込（server.initialize_auth）"""

	PACKAGE = "tmp_test_auth_pkg"
	CUSTOM = (
		"from functions.auth.base_auth import BaseAuth\n"
		"class Auth(BaseAuth):\n"
		"    TOKEN_IDLE_TIMEOUT_MINUTES = 5\n"
	)

	def setUp(self):
		import server
		self.server = server
		# 読込は実行時のディレクトリからの相対パスで行うため、一時ディレクトリへ移動する
		self.work = tempfile.mkdtemp()
		self.addCleanup(shutil.rmtree, self.work)
		cwd = os.getcwd()
		self.addCleanup(os.chdir, cwd)
		os.chdir(self.work)
		sys.path.insert(0, self.work)
		self.addCleanup(sys.path.remove, self.work)
		self.addCleanup(self.unload)
		os.mkdir(self.PACKAGE)
		self.write("__init__.py", "")
		# 基底クラスのファイルは読込の対象にしない（Authクラスを持たない）
		self.write("base_auth.py", "")

	def unload(self):
		for name in [n for n in sys.modules if n.split(".")[0] == self.PACKAGE]:
			del sys.modules[name]

	def write(self, name, source):
		with open(os.path.join(self.PACKAGE, name), "w", encoding="utf-8") as f:
			f.write(source)

	def load(self):
		return self.server.initialize_auth(self.PACKAGE + "/**/*.py")

	def test_no_custom_auth(self):
		"""ユーザ定義Authクラスが無い場合はBaseAuthを使う"""
		self.assertIs(type(self.load()), BaseAuth)

	def test_custom_auth(self):
		"""ユーザ定義Authクラスがある場合はそれを使う"""
		self.write("auth.py", self.CUSTOM)
		auth = self.load()
		self.assertIsInstance(auth, BaseAuth)
		self.assertEqual(type(auth).__module__, self.PACKAGE + ".auth")
		self.assertEqual(auth.TOKEN_IDLE_TIMEOUT_MINUTES, 5)

	def test_duplicate_auth(self):
		"""ユーザ定義Authクラスが複数ある場合は起動を中止する"""
		self.write("auth.py", self.CUSTOM)
		self.write("auth2.py", self.CUSTOM)
		with self.assertRaises(SystemExit):
			self.load()
