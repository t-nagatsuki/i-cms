# -*- coding: utf-8 -*-

from functions.page.base_page import BasePage

class Page(BasePage):
	"""
	トップ画面（ポータル）クラス

	ログインの確認・ID/パスワードの照合は、ハンドラ（handler.check_login()等。
	実体は認証クラス functions/auth/base_auth.py）を通して行う。

	認証クラスの既定の実装は、トークンをAuthorizationヘッダで受け取る。ブラウザの
	フォームの送信ではヘッダを付けられないため、この画面のフォームからのログインは
	ID/パスワードを照合してその応答の表示に反映するだけで、次のリクエストには
	引き継がれない（トークンを発行・保存しない）。画面でログイン状態を保つ場合は、
	認証クラス（Auth）のextract_token等を、案件に合わせてオーバーライドすること。
	"""
	def __init__(self):
		super().__init__()
		self.page_handler.extend(["index", "login", "logout", "account_delete"])
		self.need_login = False

	def post_view(self, handler, args):
		# ログイン状態の確認。ログイン中であれば、アカウントの情報がprm_cmnへ設定される
		login = handler.check_login()
		if not login:
			# PageHandlerが以前の版のCookie（account_id等）から設定した値は、
			# 確認できていないため表示・処理に使わない
			self.clear_login_data(handler)

		page = handler.prm_req.get("page", "index")
		if page == "login":
			self.login(handler)
		elif page == "logout":
			self.logout(handler, login)
		elif page == "account_delete":
			if self.account_delete(handler, login):
				self.logout(handler, login)

		# ポータル設定読込
		lst_menu = []
		for menu_page in handler.pages:
			if menu_page.portal_menu is None:
				continue
			if menu_page.portal_menu.menu_auth is not None and not menu_page.portal_menu.menu_auth in (handler.prm_cmn.get("account_auth") or []):
				continue
			if menu_page.portal_menu.menu_admin and not handler.prm_cmn.get("admin", False):
				continue
			lst_menu.append(menu_page.portal_menu)
		lst_menu = sorted(lst_menu, key=lambda x: x.menu_order)
		handler.prm_cmn["define_menu"] = lst_menu

		handler.prm_cmn["lst_notice"] = handler.ctrl_db["db_control"].select("tbl_notice")
		handler.prm_cmn["lst_update"] = handler.ctrl_db["db_control"].select("tbl_update")
		if len(handler.prm_cmn["lst_update"]) > 10:
			handler.prm_cmn["lst_update"] = handler.prm_cmn["lst_update"][:10]
		
		handler.prm_req["page"] = "index"
		super().view(handler, args)

	def get_value(self, handler, key):
		"""
		リクエストパラメータの値を文字列で返す。無い場合は空文字。

		handler.prm_reqの値は、同じ名前の複数の値を受け取れるようリストのため、最後の値を返す。
		"""
		value = handler.prm_req.get(key, "")
		if isinstance(value, (list, tuple)):
			value = value[-1] if len(value) > 0 else ""
		return value

	def login(self, handler):
		user_id = self.get_value(handler, "user_id")
		input_password = self.get_value(handler, "input_password")

		# ユーザ情報読込
		data_account = handler.get_account(user_id, input_password)
		if data_account is None:
			handler.alert_message("CE-0001")
			return False

		# ログイン確認（check_login）に成功した場合と同じ形で、この応答の表示に反映する。
		# トークンは発行しないため、次のリクエストには引き継がれない（クラスの説明を参照）。
		# パスワードはCookie・prm_cmnに保存しない
		handler.auth.set_login_data(handler, data_account["id"], None, data_account)

		return True

	def logout(self, handler, login):
		if login:
			# ログイン中のトークンを無効化する
			account_id = handler.prm_cmn["account_id"]
			handler.commit_token_change(lambda: handler.invalidate_token(account_id))
		# 以前の版が保存したCookie（パスワードを含む）が残っていれば消す
		handler.clear_cookie("account_id")
		handler.clear_cookie("account_password")
		self.clear_login_data(handler)

	def clear_login_data(self, handler):
		"""
		prm_cmnのログイン中のアカウントの情報を、未ログインの状態にする。
		"""
		handler.prm_cmn["admin"] = False
		handler.prm_cmn["account_id"] = None
		handler.prm_cmn["account_password"] = None
		handler.prm_cmn["account_data"] = None
		handler.prm_cmn["account_auth"] = None

	def account_delete(self, handler, login):
		# ログイン確認（check_login）で確認できたアカウントだけを削除する
		# （未ログインのまま削除の処理へ進めない）
		if not login:
			handler.alert_message("CE-0003", ["account_delete"])
			return False
		account_id = handler.prm_cmn["account_id"]
		db = handler.ctrl_db["db_control"]
		db.begin()
		try:
			db.delete("tbl_account", [{ "id" : account_id }])
			db.delete("tbl_auth", [{ "id" : account_id }])
			db.commit()
		except Exception:
			db.rollback()
			raise
		
		handler.normal_message("C-0003", ["アカウント"])
		return True
