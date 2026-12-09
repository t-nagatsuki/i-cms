#!/usr/bin/python3
# -*- coding: utf-8 -*-
"""
PageHandler.proc_access（画面の振り分け、メンテナンス中の利用可否、未ログイン・権限不足の戻り先）の単体テスト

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
		self.prm_cmn["account_auth"] = self.account.get("auth", [])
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
	def __init__(self, keys=("index",), maintenance_use=False, need_login=False, need_auth="",
				 back_page="index", back_page_auth="index"):
		self.page_handler = list(keys)
		self.maintenance_use = maintenance_use
		self.need_login = need_login
		self.need_auth = need_auth
		self.back_page = back_page
		self.back_page_auth = back_page_auth
		self.views = 0
		# 呼ばれた処理（HTTPメソッド, その時点の prm_req["page"]）
		self.calls = []

	def view(self, mode, handler, args):
		self.views += 1
		self.calls.append((mode, handler.prm_req.get("page")))

	def get_view(self, handler, args):
		self.view("get", handler, args)

	def post_view(self, handler, args):
		self.view("post", handler, args)

	def put_view(self, handler, args):
		self.view("put", handler, args)

	def patch_view(self, handler, args):
		self.view("patch", handler, args)

	def delete_view(self, handler, args):
		self.view("delete", handler, args)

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

class TestProcAccessDispatch(TestCase):
	"""リクエストパラメータ「page」による画面の振り分け"""

	def setUp(self):
		self.index = FakePage(["index", "login"])
		self.sample = FakePage(["sample1", "sample2"])
		self.handler = FakeHandler(maintenance="0")
		self.handler.pages = [self.index, self.sample]

	def test_default_is_index(self):
		"""正常系: 「page」が無ければ "index" の画面を表示する"""
		self.handler.proc_access("get", [])
		self.assertEqual(self.index.calls, [("get", "index")])
		self.assertEqual(self.sample.calls, [])

	def test_request_parameter_is_list(self):
		"""正常系: prm_reqの値はリスト（get_arguments）。その「page」の画面を表示し、Pageクラスへは文字列で渡す"""
		self.handler.prm_req["page"] = ["sample2"]
		self.handler.proc_access("post", [])
		self.assertEqual(self.sample.calls, [("post", "sample2")])
		self.assertEqual(self.index.calls, [])
		self.assertEqual(self.handler.rendered, [])

	def test_last_value_is_used(self):
		"""正常系: 「page」が複数ある場合は最後の値を使う（Tornadoのget_argumentと同じ）"""
		self.handler.prm_req["page"] = ["sample1", "login"]
		self.handler.proc_access("post", [])
		self.assertEqual(self.index.calls, [("post", "login")])

	def test_query_string_is_preferred(self):
		"""正常系: URLのクエリ文字列（prm_get）の「page」を優先する"""
		self.handler.prm_get["page"] = ["sample1"]
		self.handler.prm_req["page"] = ["login"]
		self.handler.proc_access("get", [])
		self.assertEqual(self.sample.calls, [("get", "sample1")])

	def test_string_parameter(self):
		"""正常系: Pageクラス・操作履歴が設定した文字列の「page」も、そのまま使う"""
		self.handler.prm_req["page"] = "sample1"
		self.handler.proc_access("post", [])
		self.assertEqual(self.sample.calls, [("post", "sample1")])

	def test_unknown_page(self):
		"""異常系: 該当する画面が無い場合はCE-0006のエラー画面"""
		self.handler.prm_req["page"] = ["unknown"]
		self.handler.proc_access("post", [])
		self.assertEqual(self.handler.messages, ["CE-0006"])
		self.assertEqual(self.handler.rendered, ["common/error.html"])
		self.assertEqual(self.index.calls + self.sample.calls, [])

	def test_each_method(self):
		"""正常系: HTTPメソッドごとのPageの処理を呼ぶ（PATCHを含む）"""
		for mode in ("get", "post", "put", "patch", "delete"):
			with self.subTest(mode=mode):
				self.index.calls = []
				self.handler.proc_access(mode, [])
				self.assertEqual(self.index.calls, [(mode, "index")])

class TestProcAccessBackPage(TestCase):
	"""未ログイン・権限不足の場合に表示する画面（back_page・back_page_auth）"""

	USER = {"admin": False, "auth": ["参照"]}

	def access(self, account, pages, key, mode="post", query=False, maintenance="0"):
		handler = FakeHandler(account, maintenance)
		handler.pages = pages
		handler.prm_req["page"] = [key]
		if query:
			handler.prm_get["page"] = [key]
		handler.proc_access(mode, [])
		return handler

	def test_not_login_shows_back_page(self):
		"""異常系: 未ログインはCE-0003を出し、back_pageの画面を同じHTTPメソッドで表示する"""
		for query in (False, True):
			with self.subTest(query=query):
				index = FakePage(["index"])
				member = FakePage(["member"], need_login=True)
				handler = self.access(None, [index, member], "member", query=query)
				self.assertEqual(handler.messages, ["CE-0003"])
				self.assertEqual(member.calls, [])
				self.assertEqual(index.calls, [("post", "index")])
				self.assertEqual(handler.rendered, [])
				self.assertEqual(handler.access_hist_calls, 0)
				self.assertEqual(handler.login_calls, 1)

	def test_no_auth_shows_back_page_auth(self):
		"""異常系: 権限不足はCE-0005を出し、back_page_authの画面を表示する"""
		index = FakePage(["index"])
		menu = FakePage(["menu"], need_login=True)
		setting = FakePage(["setting"], need_login=True, need_auth="更新", back_page_auth="menu")
		handler = self.access(self.USER, [index, menu, setting], "setting", mode="get")
		self.assertEqual(handler.messages, ["CE-0005"])
		self.assertEqual(setting.calls, [])
		self.assertEqual(menu.calls, [("get", "menu")])
		self.assertEqual(index.calls, [])
		# 戻り先の画面の判定でも、ログイン確認は繰り返さない
		self.assertEqual(handler.login_calls, 1)

	def test_has_auth_passes(self):
		"""正常系: 権限があれば、その画面を表示する"""
		setting = FakePage(["setting"], need_login=True, need_auth="参照")
		handler = self.access(self.USER, [FakePage(["index"]), setting], "setting")
		self.assertEqual(handler.messages, [])
		self.assertEqual(setting.calls, [("post", "setting")])

	def test_back_page_is_checked_too(self):
		"""異常系: 戻り先の画面もログインが必要なら、さらにその戻り先を表示する"""
		index = FakePage(["index"])
		menu = FakePage(["menu"], need_login=True)
		setting = FakePage(["setting"], need_login=True, back_page="menu")
		handler = self.access(None, [index, menu, setting], "setting")
		self.assertEqual(handler.messages, ["CE-0003", "CE-0003"])
		self.assertEqual(index.calls, [("post", "index")])
		self.assertEqual(menu.calls + setting.calls, [])
		self.assertEqual(handler.login_calls, 1)

	def test_back_page_loop_shows_error(self):
		"""異常系: 戻り先が自分自身・互いを戻り先にしている場合は、たどり続けずにエラー画面を表示する"""
		cases = {
			"自分自身": [FakePage(["index"], need_login=True)],
			"互いを戻り先": [FakePage(["index"], need_login=True, back_page="menu"),
						FakePage(["menu"], need_login=True, back_page="index")],
		}
		for name, pages in cases.items():
			with self.subTest(name):
				handler = self.access(None, pages, "index")
				self.assertEqual(handler.rendered, ["common/error.html"])
				self.assertEqual(handler.messages, ["CE-0003"] * len(pages))
				self.assertEqual(sum(page.views for page in pages), 0)

	def test_back_page_not_found(self):
		"""異常系: 戻り先の画面が無い場合はCE-0006のエラー画面"""
		member = FakePage(["member"], need_login=True, back_page="nothing")
		handler = self.access(None, [member], "member")
		self.assertEqual(handler.messages, ["CE-0003", "CE-0006"])
		self.assertEqual(handler.rendered, ["common/error.html"])

	def test_back_page_in_maintenance(self):
		"""異常系: メンテナンス中は、戻り先の画面ではなくメンテナンス画面を表示する"""
		index = FakePage(["index"])
		member = FakePage(["member"], need_login=True, maintenance_use=True)
		handler = self.access(None, [index, member], "member", maintenance="1")
		self.assertEqual(handler.rendered, ["common/maintenance.html"])
		self.assertEqual(index.calls + member.calls, [])
		self.assertEqual(handler.login_calls, 1)
