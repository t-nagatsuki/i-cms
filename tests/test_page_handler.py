#!/usr/bin/python3
# -*- coding: utf-8 -*-
"""
PageHandler.proc_access（メンテナンス中の利用可否）の単体テスト

Tornadoのアプリケーション・DBへは接続せず、画面の描画・ログイン確認を記録する偽物で検証する。
"""

import os
import sys
from unittest import TestCase
sys.path.append(os.path.join(os.path.dirname(__file__), '..'))
from functions.handler.page_handler import PageHandler

class FakeHandler(PageHandler):
	"""画面の描画を記録し、ログイン確認（check_login）を偽物に置き換えたPageHandler"""

	def __init__(self, account=None, maintenance="1"):
		"""
		Parameters
		----------
		account : dict or None
			ログイン中のアカウント（tbl_accountの行）。Noneは未ログイン
		maintenance : string
			tbl_settingのmaintenance（"1"がメンテナンス中）
		"""
		self.account = account
		self.is_error = False
		self.prm_cmn = {"maintenance": maintenance}
		self.prm_get = {}
		self.prm_req = {}
		self.rendered = []
		self.messages = []
		self.login_calls = 0
		self.access_hist_calls = 0

	def get_operation(self):
		return []

	def check_login(self):
		# BaseHandler.check_loginと同じく、成功した場合だけprm_cmnへ設定する
		self.login_calls += 1
		if self.account is None:
			return False
		self.prm_cmn["admin"] = self.account["admin"]
		self.prm_cmn["account_auth"] = []
		return True

	def append_access_hist(self):
		self.access_hist_calls += 1

	def append_message(self, msg_cd, msg_prm=[], msg_type=""):
		self.messages.append(msg_cd)

	def append_log(self, message, msg_type="normal"):
		pass

	def render(self, template_name, **kwargs):
		self.rendered.append(template_name)

class FakePage:
	def __init__(self, maintenance_use=False, need_login=False):
		self.page_handler = ["index"]
		self.maintenance_use = maintenance_use
		self.need_login = need_login
		self.need_auth = ""
		self.views = 0

	def get_view(self, handler, args):
		self.views += 1

class TestProcAccessMaintenance(TestCase):
	"""メンテナンス中（tbl_settingのmaintenanceが"1"）の利用可否"""

	ADMIN = {"admin": True}
	USER = {"admin": False}

	def access(self, account, maintenance="1", **page):
		handler = FakeHandler(account, maintenance)
		handler.pages = [FakePage(**page)]
		handler.proc_access("get", [])
		return handler

	def assert_passed(self, handler):
		self.assertEqual(handler.pages[0].views, 1)
		self.assertEqual(handler.rendered, [])
		self.assertEqual(handler.messages, [])

	def assert_maintenance(self, handler):
		"""メンテナンス画面だけを描画し、画面の処理・操作履歴の記録は行わない"""
		self.assertEqual(handler.rendered, ["common/maintenance.html"])
		self.assertEqual(handler.messages, [])
		self.assertEqual(handler.pages[0].views, 0)
		self.assertEqual(handler.access_hist_calls, 0)

	def test_admin_passes(self):
		"""正常系: ログイン中の管理者は、メンテナンス中も利用できる"""
		for need_login in (False, True):
			with self.subTest(need_login=need_login):
				self.assert_passed(self.access(self.ADMIN, need_login=need_login))

	def test_user_gets_maintenance_page(self):
		"""異常系: 一般利用者は、ログイン中でもメンテナンス画面"""
		for need_login in (False, True):
			with self.subTest(need_login=need_login):
				self.assert_maintenance(self.access(self.USER, need_login=need_login))

	def test_not_login_gets_maintenance_page(self):
		"""異常系: 未ログインはメンテナンス画面"""
		for need_login in (False, True):
			with self.subTest(need_login=need_login):
				self.assert_maintenance(self.access(None, need_login=need_login))

	def test_maintenance_use_page_passes_anyone(self):
		"""正常系: maintenance_use=TrueのPageは、メンテナンス中も誰でも利用できる"""
		for account in (self.ADMIN, self.USER, None):
			with self.subTest(account=account):
				handler = self.access(account, maintenance_use=True)
				self.assert_passed(handler)
				# ログインが不要なPageでは、ログイン確認自体を行わない
				self.assertEqual(handler.login_calls, 0)

	def test_check_login_once_per_request(self):
		"""正常系: メンテナンス中の判定とログイン要否の判定で、ログイン確認は1回だけ行う"""
		handler = self.access(self.ADMIN, need_login=True)
		self.assert_passed(handler)
		self.assertEqual(handler.login_calls, 1)
		self.assertEqual(handler.access_hist_calls, 1)
		# メンテナンス中でない場合も1回
		handler = self.access(self.USER, maintenance="0", need_login=True)
		self.assert_passed(handler)
		self.assertEqual(handler.login_calls, 1)
