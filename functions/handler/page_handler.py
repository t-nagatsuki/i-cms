# -*- coding: utf-8 -*-

import traceback
from collections import OrderedDict
from functions.handler.base_handler import BaseHandler
from functions.common.except_common import ExceptCommon
from tornado.log import app_log
from tornado import web

class PageHandler(BaseHandler):
	def initialize(self, pages, ctrl_define, auth=None):
		try:
			super().initialize(pages, ctrl_define, auth)
			# ログイン状態管理
			self.prm_cmn["account_id"] = self.get_cookie_value("account_id")
			self.prm_cmn["account_password"] = self.get_cookie_value("account_password")
			self.prm_cmn["account_name"] = self.get_cookie_value("account_name")
			self.prm_cmn["login"] = False
		except Exception as e:
			print(e)
			print(traceback.format_exc())
			app_log.error(e)
			app_log.error(traceback.format_exc())
			
	def prepare(self):
		super().prepare()
		self.prm_cmn["color_role"] = {}
		self.prm_cmn["message"] = OrderedDict()
		self.prm_cmn["lst_breadcrumb"] = []
		for lv in self.ctrl_define["message_lv"]["def"].keys():
			self.prm_cmn["color_role"][lv] = self.ctrl_define["message_lv"]["def"][lv].get("value", "")
			self.prm_cmn["message"][lv] = []

	# HTTPメソッド（proc_accessのmode）→ Pageの処理メソッド名
	PAGE_METHODS = {
		"get": "get_view",
		"post": "post_view",
		"put": "put_view",
		"patch": "patch_view",
		"delete": "delete_view",
	}

	def get_page_key(self):
		"""
		表示する画面の「page」（リクエストパラメータ）を返す。

		URLのクエリ文字列（prm_get）を優先し、無ければリクエストパラメータ（prm_req）を使う。
		どちらにも無い場合は "index"。

		prm_get・prm_reqの値は、同じ名前の複数の値を受け取れるようリスト
		（get_query_arguments・get_arguments）のため、最後の値を使う
		（Tornadoのget_argumentと同じ）。Pageクラスのpage_handler（文字列のリスト）と
		リストのまま照合すると、どの画面にも一致しない。

		Returns
		-------
		string
			表示する画面の「page」
		"""
		key = self.prm_get.get("page", None)
		if key is None:
			key = self.prm_req.get("page", "index")
		if isinstance(key, (list, tuple)):
			key = key[-1] if len(key) > 0 else "index"
		return key

	def find_page(self, key):
		"""
		「page」を処理するPageクラスを返す。無い場合はNone。

		Parameters
		----------
		key : string
			表示する画面の「page」
		"""
		for page in self.pages:
			if key in page.page_handler:
				return page
		return None

	def proc_access(self, mode, args):
		try:
			if self.is_error:
				self.render("base.html", prm_cmn=self.prm_cmn)
				return
			operation = self.get_operation()
			if len(operation) > 0:
				self.prm_req["page"] = operation[0]["return_operation"]
			key = self.get_page_key()
			# ログイン確認（check_login）の結果。未確認の間はNone。
			# check_loginはトークンの延長とコミットを伴うため、メンテナンス中の判定と
			# ログイン要否の判定（戻り先の画面の判定を含む）で、1リクエストにつき1回だけ呼ぶ
			login = None
			# 表示しようとした画面の「page」。未ログイン・権限不足の戻り先（back_page・
			# back_page_auth）をたどる間に同じ画面へ戻った場合に打ち切る
			lst_key = []
			while True:
				page = self.find_page(key)
				if page is None:
					break
				lst_key.append(key)
				# Pageクラス・BasePage.view（テンプレート名）は prm_req["page"] を文字列として
				# 参照するため、表示する画面の「page」を文字列で設定する
				self.prm_req["page"] = key
				if self.prm_cmn.get("maintenance", "0") == "1" and not page.maintenance_use:
					# メンテナンス中は、ログイン中の管理者だけが利用できる
					# （prm_cmn["admin"]は、ログイン確認に成功した場合に設定される）
					if login is None:
						login = self.check_login()
					if not login or not self.prm_cmn.get("admin", False):
						self.render("common/maintenance.html", prm_cmn=self.prm_cmn, prm_req=self.prm_req)
						return
				# 未ログイン・権限不足の場合に、代わりに表示する画面の「page」
				back_key = None
				if page.need_login:
					if login is None:
						login = self.check_login()
					if login:
						self.append_access_hist()
					else:
						self.append_message("CE-0003", [key])
						back_key = page.back_page
				if back_key is None and not self.check_auth(page.need_auth):
					self.append_message("CE-0005", [key])
					back_key = page.back_page_auth
				if back_key is None:
					getattr(page, self.PAGE_METHODS[mode])(self, args)
					return
				if back_key in lst_key:
					# 戻り先も表示できない（戻り先が自分自身、または互いを戻り先にしている）。
					# たどり続けると終わらないため、ここまでのメッセージをエラー画面に表示する
					self.render("common/error.html", prm_cmn=self.prm_cmn, prm_req=self.prm_req)
					return
				# 戻り先の画面も、メンテナンス中・ログイン・権限の判定から行う
				key = back_key
			self.append_message("CE-0006", [key])
			self.render("common/error.html", prm_cmn=self.prm_cmn, prm_req=self.prm_req)
		except web.HTTPError as e:
			raise e
		except ExceptCommon as e:
			self.append_message(e.msg_id, e.param)
			self.render("base.html", prm_cmn=self.prm_cmn)
		except Exception as e:
			self.append_log(self.prm_cmn.get("account_id", "Non Login"), "alert")
			print(e)
			#print(traceback.format_exc())
			self.append_message("CE-9999", [str(e)])
			for m in str(traceback.format_exc()).splitlines():
				self.append_message("", [m], "alert")
			self.render("base.html", prm_cmn=self.prm_cmn)

	def add_breadcrumb(self, title, link=None, icon=None, param={}):
		self.prm_cmn["lst_breadcrumb"].append({
			"link": link,
			"icon": icon,
			"title": title,
			"param": param
		})

	def alert_message(self, msg_cd, msg_prm=[]):
		"""
		画面メッセージ出力処理(Alert)

		Parameters
		----------
		msg_cd : string
			出力するメッセージID。
		msg_prm : list of string ,default []
			メッセージに埋め込むパラメータ配列。
		"""
		self.append_message(msg_cd, msg_prm, "alert")

	def warning_message(self, msg_cd, msg_prm=[]):
		"""
		画面メッセージ出力処理(Warning)

		Parameters
		----------
		msg_cd : string
			出力するメッセージID。
		msg_prm : list of string ,default []
			メッセージに埋め込むパラメータ配列。
		"""
		self.append_message(msg_cd, msg_prm, "warning")

	def normal_message(self, msg_cd, msg_prm=[]):
		"""
		画面メッセージ出力処理(Normal)

		Parameters
		----------
		msg_cd : string
			出力するメッセージID。
		msg_prm : list of string ,default []
			メッセージに埋め込むパラメータ配列。
		"""
		self.append_message(msg_cd, msg_prm, "normal")

	def append_message(self, msg_cd, msg_prm=[], msg_type=""):
		"""
		画面メッセージ出力処理

		Parameters
		----------
		msg_cd : string
			出力するメッセージID。
		msg_prm : list of string ,default []
			メッセージに埋め込むパラメータ配列。msg_cdが未設定の場合は本パラメータに設定された項目を全て出力。
		msg_type : string, default ""
			出力するメッセージの種別。未設定の場合、メッセージ定義に設定されたメッセージレベルを使用する。
		"""
		if not msg_type in self.prm_cmn["message"].keys():
			self.prm_cmn["color_role"][msg_type] = ""
			self.prm_cmn["message"][msg_type] = []
		if msg_cd != "":
			def_message = self.ctrl_define["message"]["def"].get(msg_cd, {})
			if msg_type == "":
				msg_type = def_message.get("lv", "normal")
			message = "[{0}] {1}".format(msg_cd, def_message.get("text", "メッセージ未定義").format(msg_prm))
			self.prm_cmn["message"][msg_type].append(message)
			self.append_log(message, msg_type)
			return message
		else:
			for m in msg_prm:
				self.prm_cmn["message"][msg_type].append(m)
				self.append_log(m, msg_type)
		return "\n".join(self.prm_cmn["message"][msg_type])

