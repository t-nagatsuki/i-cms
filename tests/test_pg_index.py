#!/usr/bin/python3
# -*- coding: utf-8 -*-
"""
トップ画面（functions/page/main/pg_index.py）の単体テスト

PageHandler.proc_accessから、実際の認証クラス（BaseAuth）とTinyDBを通して呼び出す。
Tornadoのアプリケーションへは接続せず、画面の描画・Cookieの操作は記録する偽物で検証する。
"""

import os
import sys
from types import SimpleNamespace
from unittest import TestCase
sys.path.append(os.path.join(os.path.dirname(__file__), '..'))
from functions.common.util_encrypt import UtilEncrypt
from functions.define.menu_define import MenuDefine
from functions.handler.page_handler import PageHandler
from functions.page.base_page import BasePage
from functions.page.main.pg_index import Page

class FakeHandler(PageHandler):
	"""画面の描画・メッセージ・Cookieの操作を記録するPageHandler"""

	def __init__(self, ctrl, pages, token=None):
		self.ctrl_db = {"db_control": ctrl}
		self.ctrl_define = None
		self.pages = pages
		self.is_error = False
		self.prm_cmn = {}
		self.prm_get = {}
		self.prm_req = {}
		headers = {}
		if token is not None:
			headers["Authorization"] = "Bearer " + token
		self.request = SimpleNamespace(headers=headers)
		self.rendered = []
		self.messages = []
		self.cookies_set = []
		self.cookies_cleared = []

	def get_operation(self):
		return []

	def append_message(self, msg_cd, msg_prm=[], msg_type=""):
		self.messages.append((msg_cd, msg_prm))

	def append_log(self, message, msg_type="normal"):
		pass

	def set_header(self, name, value):
		pass

	def set_signed_cookie(self, name, value, **kwargs):
		self.cookies_set.append(name)

	def clear_cookie(self, name, **kwargs):
		self.cookies_cleared.append(name)

	def render(self, template_name, **kwargs):
		self.rendered.append(template_name)

class MenuPage(BasePage):
	"""ポータルにメニューを表示するだけのPage"""

	def __init__(self, key, **menu):
		super().__init__()
		self.page_handler.append(key)
		self.portal_menu = MenuDefine(key, key, key, **menu)

class TestPgIndex(TestCase):
	@classmethod
	def setUpClass(cls):
		# bcryptのハッシュ化は時間がかかるため、1回だけ行う
		cls.password = UtilEncrypt.hash_password("secret")

	def setUp(self):
		from tornado.options import define, options
		from functions.define.base_define import BaseDefine
		from functions.data.control_tinydb import ControlTinyDB
		if "secrets_key" not in options:
			define("secrets_key", default="12345678901234567890123456789012")
		self.ctrl = ControlTinyDB(None)
		for tbl in BaseDefine("define/tables/db_control.xml").dict.values():
			self.ctrl.tables[tbl["id"]] = tbl
		self.ctrl.insert("mst_auth", [{"id": "ref", "name": "参照権限", "function": "参照"}])
		self.ctrl.insert("tbl_account", [
			{"id": 0, "user_id": "admin", "name": "管理者", "password": self.password,
			 "admin": True, "is_active": True},
			{"id": 1, "user_id": "user", "name": "一般利用者", "password": self.password,
			 "admin": False, "is_active": True},
		])
		self.ctrl.insert("tbl_auth", [{"id": 1, "function": "参照", "auth_value": True}])
		self.pages = [
			Page(),
			MenuPage("menu_all", order=1),
			MenuPage("menu_ref", auth="参照", order=2),
			MenuPage("menu_admin", admin=True, order=3),
		]

	def create_token(self, account_id):
		"""ログインのAPIと同じく、トークンを発行して保存する"""
		handler = FakeHandler(self.ctrl, self.pages)
		token = handler.create_token(account_id)
		handler.refresh_token(account_id, token)
		return token

	def post(self, token=None, cookie_account_id=None, **prm_req):
		"""トップ画面へPOSTする。リクエストパラメータは、実際のリクエストと同じくリストで渡す"""
		handler = FakeHandler(self.ctrl, self.pages, token)
		# PageHandler.initializeがCookieから設定する値
		handler.prm_cmn["account_id"] = cookie_account_id
		for key, value in prm_req.items():
			handler.prm_req[key] = [value]
		handler.proc_access("post", ())
		return handler

	def assert_index(self, handler, account_id, menu):
		"""トップ画面を表示し、ログイン中のアカウント・ポータルのメニューが期待どおりであること"""
		self.assertEqual(handler.rendered, ["main/index.html"])
		self.assertEqual(handler.prm_cmn["account_id"], account_id)
		self.assertEqual([m.menu_id for m in handler.prm_cmn["define_menu"]], menu)
		self.assertEqual(handler.cookies_set, [])
		self.assertIsNone(handler.prm_cmn.get("account_password"))

	def account_ids(self):
		return sorted(account["id"] for account in self.ctrl.select("tbl_account"))

	def test_index_without_login(self):
		"""正常系: 未ログインでもトップ画面を表示する"""
		handler = self.post()
		self.assert_index(handler, None, ["menu_all"])
		self.assertEqual(handler.messages, [])

	def test_index_ignores_unverified_cookie(self):
		"""正常系: 以前の版のCookieのアカウントIDは、確認できていないためログイン中として扱わない"""
		handler = self.post(cookie_account_id="admin")
		self.assert_index(handler, None, ["menu_all"])

	def test_index_with_token(self):
		"""正常系: トークンでログイン中であれば、権限に応じたメニューを表示する"""
		self.assert_index(self.post(self.create_token(1)), 1, ["menu_all", "menu_ref"])
		self.assert_index(self.post(self.create_token(0)), 0, ["menu_all", "menu_admin"])

	def test_login(self):
		"""正常系: ID/パスワードが一致すれば、その応答をログイン中の表示にする。パスワードは保存しない"""
		handler = self.post(page="login", user_id="user", input_password="secret")
		self.assert_index(handler, 1, ["menu_all", "menu_ref"])
		self.assertEqual(handler.messages, [])
		self.assertEqual(handler.prm_cmn["account_data"]["user_id"], "user")
		self.assertFalse(handler.prm_cmn["admin"])
		# トークンは発行しない（次のリクエストには引き継がれない）
		self.assertEqual(self.ctrl.select("tbl_account_token"), [])
		self.assert_index(self.post(), None, ["menu_all"])

	def test_login_admin(self):
		"""正常系: 管理者は、管理者用のメニューを表示する"""
		handler = self.post(page="login", user_id="admin", input_password="secret")
		self.assert_index(handler, 0, ["menu_all", "menu_admin"])
		self.assertTrue(handler.prm_cmn["admin"])

	def test_login_failure(self):
		"""異常系: ID/パスワードが一致しなければCE-0001を出し、未ログインのまま表示する"""
		for prm in ({"user_id": "user", "input_password": "wrong"},
					{"user_id": "nobody", "input_password": "secret"},
					{}):
			with self.subTest(prm=prm):
				handler = self.post(page="login", **prm)
				self.assert_index(handler, None, ["menu_all"])
				self.assertEqual(handler.messages, [("CE-0001", [])])

	def test_logout(self):
		"""正常系: ログアウトはトークンを無効化し、以前の版のCookieを消して、未ログインの表示にする"""
		token = self.create_token(1)
		handler = self.post(token, page="logout")
		self.assert_index(handler, None, ["menu_all"])
		self.assertEqual(handler.cookies_cleared, ["account_id", "account_password"])
		self.assertTrue(handler.check_token_revoked(token))
		# 無効化したトークンでは、ログイン中として扱わない
		self.assert_index(self.post(token), None, ["menu_all"])

	def test_logout_without_login(self):
		"""正常系: 未ログインのログアウトは、Cookieを消すだけ"""
		token = self.create_token(1)
		handler = self.post(page="logout")
		self.assert_index(handler, None, ["menu_all"])
		self.assertEqual(handler.cookies_cleared, ["account_id", "account_password"])
		self.assertFalse(handler.check_token_revoked(token))

	def test_account_delete(self):
		"""正常系: ログイン中のアカウントと権限を削除し、ログアウトする"""
		token = self.create_token(1)
		handler = self.post(token, page="account_delete")
		self.assert_index(handler, None, ["menu_all"])
		self.assertEqual(handler.messages, [("C-0003", ["アカウント"])])
		self.assertEqual(self.account_ids(), [0])
		self.assertEqual(self.ctrl.select("tbl_auth"), [])
		self.assertTrue(handler.check_token_revoked(token))

	def test_account_delete_without_login(self):
		"""異常系: 未ログイン（Cookieのアカウントのみ・ID/パスワードの送信のみ）では、アカウントを削除しない"""
		cases = {
			"未ログイン": {},
			"以前の版のCookie": {"cookie_account_id": "1"},
			"ID/パスワードの送信": {"user_id": "user", "input_password": "secret"},
		}
		for name, prm in cases.items():
			with self.subTest(name):
				handler = self.post(page="account_delete", **prm)
				self.assert_index(handler, None, ["menu_all"])
				self.assertEqual(handler.messages, [("CE-0003", ["account_delete"])])
				self.assertEqual(self.account_ids(), [0, 1])
				self.assertEqual(len(self.ctrl.select("tbl_auth")), 1)
