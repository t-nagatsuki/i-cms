# -*- coding: utf-8 -*-

import uuid
import jwt
import pyotp
import qrcode
import base64
from io import BytesIO
from datetime import datetime, timedelta, timezone
from tornado.options import options
from functions.common.util_encrypt import UtilEncrypt
from functions.common.util_check import UtilCheck

class BaseAuth():
    """
    基底認証クラス

    ログイン確認・トークン（JWT）・MFA・LDAP・アカウント/権限の取得といった認証の処理を持つ。
    リクエスト処理クラス（BaseHandlerを継承したPageHandler・ApiHandler、およびSocketHandler）は
    認証の処理を本クラスへ委譲する（handler.auth）。

    Notes
    -----
    案件に応じて認証の処理を変える場合は、本クラスやハンドラを直接書き換えず、
    functions/auth配下に本クラスを継承した「Auth」クラスを実装すること
    （例: functions/auth/auth.py）。サーバー起動時に読み込まれ、本クラスの代わりに使われる
    （server.pyのinitialize_auth。Authクラスが無い場合は本クラスを使う）。

    - インスタンスはサーバー起動時に1つだけ生成し、全リクエストで共有する（Page・Apiクラスと同じ）。
      リクエストごとの状態はインスタンス変数に持たず、handler（prm_cmn等）に持たせること
    - 各メソッドは第1引数に呼び出し元のリクエスト処理クラス（handler）を受け取る。
      DB（handler.ctrl_db）・リクエスト（handler.request）・汎用パラメータ（handler.prm_cmn）は
      handlerから参照する
    - Page・Apiクラスからは、handler.check_login()・handler.create_token(...)のように
      ハンドラ経由で呼び出せる（BaseHandlerが同名のメソッドで本クラスへ委譲する）
    """

    # 無操作タイムアウト（分）。tbl_account_token.expires_atを「最終操作から本時間後」とし、
    # 認証が必要なAPIを呼ぶたびにcheck_login→extend_tokenで延長する
    # 有効期限はこのDB側の期限だけで管理し、JWTにはexpを持たせない
    # （JWTはログイン時にしか発行されず延長できないため、expがあると操作中でも失効してしまう）
    TOKEN_IDLE_TIMEOUT_MINUTES = 30

    def create_token(self, handler, param):
        """
        トークン生成処理

        Parameters
        ----------
        handler : functions.handler.base_handler.BaseHandler
            リクエスト処理クラス
        param : string
            トークン付随情報

        Returns
        -------
        string
            トークン
        """
        # 有効期限はtbl_account_token.expires_at（TOKEN_IDLE_TIMEOUT_MINUTES）で管理するため
        # expは付与しない。jtiで発行ごとに一意にし、同一秒内の再ログインでも前回と同じ
        # トークンにならないようにする（トークンはアカウントごとに1つのため、再ログインで
        # 前のトークンは使えなくなる）
        payload = {
            "sub": str(param),
            "iat": datetime.now(timezone.utc),
            "jti": uuid.uuid4().hex
        }
        return jwt.encode(payload, options.secrets_key, algorithm="HS256")

    def extract_token(self, handler):
        """
        トークン取得処理

        Parameters
        ----------
        handler : functions.handler.base_handler.BaseHandler
            リクエスト処理クラス

        Returns
        -------
        string
            トークン
        """
        header = handler.request.headers.get("Authorization", "")
        return header.removeprefix("Bearer ") or None

    def verify_token(self, handler, token):
        """
        トークン認証処理

        Parameters
        ----------
        handler : functions.handler.base_handler.BaseHandler
            リクエスト処理クラス
        token : string
            トークン

        Returns
        -------
        string
            トークン付随情報（アカウントID）

        Raises
        ------
        jwt.PyJWTError
            トークンが不正な場合
        """
        return jwt.decode(token, options.secrets_key, algorithms=["HS256"]).get("sub")

    def refresh_token(self, handler, user_id, token):
        """
        トークン有効期限更新処理

        Parameters
        ----------
        handler : functions.handler.base_handler.BaseHandler
            リクエスト処理クラス
        user_id : user_id
            ユーザーID
        token : string
            トークン
        """
        handler.ctrl_db["db_control"].insert("tbl_account_token", [{
            "id": self.get_token_account_id(handler, user_id),
            "token": token,
            "expires_at": self.get_token_expires_at(handler),
            "revoked": False
        }], True)

    def get_token_account_id(self, handler, user_id):
        """
        トークンのアカウントID（tbl_account_token.id）の値を返す。

        発行（refresh_token）にはDBのアカウントID（数値）が、延長・無効化（check_login）には
        JWTのsub（文字列）が渡される。TinyDBの条件は型まで一致する必要があり（0 と "0" は
        一致しない）、そろえないと延長・無効化の対象の行が見つからないため、
        テーブル定義（text型）に合わせて文字列にそろえる

        Parameters
        ----------
        handler : functions.handler.base_handler.BaseHandler
            リクエスト処理クラス
        user_id : int or string
            アカウントID

        Returns
        -------
        string
            アカウントID（文字列）
        """
        return str(user_id)

    def get_account_id(self, handler, user_id):
        """
        アカウントID（tbl_account.id）の値を返す。

        tbl_account.idは整数のため、整数の文字列（JWTのsub等）は数値にする。
        数値として解釈できない値はそのまま返す

        Parameters
        ----------
        handler : functions.handler.base_handler.BaseHandler
            リクエスト処理クラス
        user_id : int or string
            アカウントID

        Returns
        -------
        int or string
            アカウントID
        """
        try:
            return int(user_id)
        except (TypeError, ValueError):
            return user_id

    def get_token_expires_at(self, handler):
        """
        トークンの有効期限（tbl_account_token.expires_at）を返す。

        発行（refresh_token）と延長（extend_token）で同じ期限にするため、計算をここに
        まとめる（期限を変える場合はTOKEN_IDLE_TIMEOUT_MINUTESか、ここだけを変えること）

        Parameters
        ----------
        handler : functions.handler.base_handler.BaseHandler
            リクエスト処理クラス

        Returns
        -------
        string
            有効期限（"%Y-%m-%d %H:%M:%S"）
        """
        return (datetime.now() + timedelta(
            minutes=self.TOKEN_IDLE_TIMEOUT_MINUTES)).strftime("%Y-%m-%d %H:%M:%S")

    def extend_token(self, handler, user_id, token):
        """
        トークン有効期限延長処理（ログイン確認）

        保存済みのトークンがこのトークンのままで、無効化されていない場合だけ有効期限を
        延長する。発行（refresh_token）のUPSERTで延長すると、
        無効状態の確認の後にコミットされたログアウト・再ログイン・
        アカウント削除の無効化や新しいトークンを、revoked=falseと
        このトークンで上書きして戻してしまうため、条件付きの更新にする。
        延長されたかどうかは、呼び出し側（check_login）がトークンの無効状態を
        確認し直して判定する

        Parameters
        ----------
        handler : functions.handler.base_handler.BaseHandler
            リクエスト処理クラス
        user_id : string
            アカウントID
        token : string
            トークン
        """
        handler.ctrl_db["db_control"].update("tbl_account_token", {
            "expires_at": self.get_token_expires_at(handler)
        }, {
            "id": self.get_token_account_id(handler, user_id),
            "token": token,
            "revoked": False
        })

    def invalidate_token(self, handler, user_id):
        """
        トークン無効化処理

        Parameters
        ----------
        handler : functions.handler.base_handler.BaseHandler
            リクエスト処理クラス
        user_id : int or string
            アカウントID
        """
        handler.ctrl_db["db_control"].update("tbl_account_token", {
            "revoked": True
        }, {
            "id": self.get_token_account_id(handler, user_id)
        })

    def check_token_revoked(self, handler, token):
        """
        トークン無効状態確認処理

        Parameters
        ----------
        handler : functions.handler.base_handler.BaseHandler
            リクエスト処理クラス
        token : string
            トークン

        Returns
        -------
        boolean
            確認結果(True : 無効化済み、False : 有効)
        """
        result = handler.ctrl_db["db_control"].select("tbl_account_token", dict_select={
            "token": token
        })
        if len(result) == 0 or result[0]["revoked"] or datetime.strptime(result[0]["expires_at"], "%Y-%m-%d %H:%M:%S") < datetime.now():
            return True
        return False

    def commit_token_change(self, handler, change):
        """
        ログイン確認（check_login）でのトークンの更新を、1つのトランザクションでコミットする。

        Parameters
        ----------
        handler : functions.handler.base_handler.BaseHandler
            リクエスト処理クラス
        change : callable
            トークンを更新する処理（extend_token・invalidate_token）
        """
        handler.ctrl_db["db_control"].begin()
        try:
            change()
            handler.ctrl_db["db_control"].commit()
        except Exception:
            handler.ctrl_db["db_control"].rollback()
            raise

    def create_secret(self, handler):
        """
        シークレットキー生成処理

        Parameters
        ----------
        handler : functions.handler.base_handler.BaseHandler
            リクエスト処理クラス

        Returns
        -------
        string
            シークレットキー
        """
        return pyotp.random_base32()

    def create_secret_uri(self, handler, secret, user_id):
        """
        シークレット登録用URI生成処理

        Parameters
        ----------
        handler : functions.handler.base_handler.BaseHandler
            リクエスト処理クラス
        secret : string
            シークレットキー
        user_id : string
            ユーザーID

        Returns
        -------
        string
            シークレット登録用URI
        """
        totp = pyotp.TOTP(secret)
        return totp.provisioning_uri(name=user_id, issuer_name=options.site_title)

    def create_qrcode(self, handler, data):
        """
        QRコード生成処理

        Parameters
        ----------
        handler : functions.handler.base_handler.BaseHandler
            リクエスト処理クラス
        data : string
            QRコード格納データ

        Returns
        -------
        string
            Base64エンコードされたURI
        """
        qr = qrcode.QRCode(box_size=10, border=4)
        qr.add_data(data)
        qr.make(fit=True)
        img = qr.make_image(fill_color="black", back_color="white")
        buffered = BytesIO()
        img.save(buffered, format="PNG")
        return base64.b64encode(buffered.getvalue()).decode("utf-8")

    def verify_secret(self, handler, secret, code):
        """
        MFAコード認証処理

        Parameters
        ----------
        handler : functions.handler.base_handler.BaseHandler
            リクエスト処理クラス
        secret : string
            シークレットキー
        code : string
            クライアントから受け取ったコード

        Returns
        -------
        boolean
            認証結果(True : 認証成功、False : 認証失敗)
        """
        totp = pyotp.TOTP(secret)
        return totp.verify(code)

    def check_ldap(self, handler, user_id, user_password):
        """
        LDAP認証処理

        Parameters
        ----------
        handler : functions.handler.base_handler.BaseHandler
            リクエスト処理クラス
        user_id : string
            ユーザーID
        user_password : string
            パスワード

        Returns
        -------
        string
            LDAPのユーザー名。LDAPを使わない設定（options.ldap=False）の場合と、
            認証に失敗した場合はNone
        """
        # LDAP情報読込
        if not options.ldap:
            return None
        # LDAPを使う設定の場合だけ読み込む（ldap3はLDAPを使う環境にだけ入れればよい）。
        # モジュールの読込時（設定ファイルの読込前）にはoptions.ldapを参照できないため、ここで読み込む
        from functions.common.control_ldap import ControlLdap
        ldap = ControlLdap()
        if not ldap.connect("ht", user_id, user_password):
            return None
        return ldap.get_user_name()

    def check_login(self, handler):
        """
        ログイン確認処理

        リクエストのトークンを検証し、ログイン中であればアカウントの情報をhandler.prm_cmnへ
        設定する（set_login_data）。

        Parameters
        ----------
        handler : functions.handler.base_handler.BaseHandler
            リクエスト処理クラス

        Returns
        -------
        boolean
            確認結果(True : ログイン中、False : 未ログイン)
        """
        # トークン取得
        token = self.extract_token(handler)
        if not token:
            return False

        # トークン検証
        try:
            if self.check_token_revoked(handler, token):
                return False
            user_id = self.verify_token(handler, token)
            if user_id is None:
                return False
        except jwt.PyJWTError:
            return False
        # JWTのsubは文字列のため、アカウント・権限の検索にはtbl_account.idの型（数値）へそろえる
        # （TinyDBの条件は型まで一致する必要があり、"0" では 0 の行が見つからない）。
        # トークンの延長・無効化は、内部でtbl_account_token.idの型（文字列）へそろえる
        user_id = self.get_account_id(handler, user_id)

        # トークンの有効期限を延長する。保存済みのトークンがこのトークンのままで、
        # 無効化されていない場合だけ延長し、上の無効状態の確認の後にコミットされた
        # ログアウト・再ログイン・アカウント削除を戻さない（extend_token）。
        # 延長はここでコミットしてトランザクションを区切る。MySQL（ControlMysql）は
        # autocommitではなく、既定のREPEATABLE READではトランザクションの最初の
        # 読み取り時点のスナップショットを読み続けるため、区切らないと、下の確認が
        # このリクエストの開始時点の状態を読み、その後にコミットされた無効化・削除を
        # 見落とす場合がある（SQLiteは文ごとにコミットされるため挙動は変わらない）
        self.commit_token_change(handler, lambda: self.extend_token(handler, user_id, token))

        # 延長の前にトークンが無効化・再発行されていた場合は、延長されずに
        # 無効なままのため、ここで拒否する
        if self.check_token_revoked(handler, token):
            return False

        # ユーザ情報読込
        account = self.get_login_account(handler, user_id)
        if account is None:
            # 無効なアカウントのトークンは無効化してから拒否する（DBを直接直して
            # 無効にした場合など、アカウントの削除を通さずに無効になったアカウントのトークンを
            # 有効な状態のまま残さない）。
            # この判定より前に通ったリクエストはそのまま処理されるが、アカウントの削除の無効化は
            # 延長で戻らないため、次のリクエストからは上の無効状態の確認で拒否される。
            # 401の応答ではこの後にコミットする処理がなく、MySQLでは接続を閉じると
            # 取り消されるため、ここでコミットする
            self.commit_token_change(handler, lambda: self.invalidate_token(handler, user_id))
            return False

        self.set_login_data(handler, user_id, token, account)

        return True

    def get_login_account(self, handler, user_id):
        """
        ログイン確認（check_login）で、トークンのアカウントIDから有効なアカウントを取得する。

        有効なアカウント（is_active=true）に限定する。アカウントの削除
        は論理削除で行が残るため、IDだけで取得すると、削除前に発行した
        トークンでそのまま（admin=Trueなら管理者権限のまま）操作を続けられてしまう。
        アカウントの削除はトークンも無効化するが、DBを直接直して無効にした場合などにも
        効くよう、ここでも判定する。

        Parameters
        ----------
        handler : functions.handler.base_handler.BaseHandler
            リクエスト処理クラス
        user_id : int or string
            アカウントID

        Returns
        -------
        dict
            アカウント（tbl_accountの行）。有効なアカウントが無い場合はNone
        """
        data_account = handler.ctrl_db["db_control"].select("tbl_account", dict_select={
            "id": user_id,
            "is_active": True
        })
        if len(data_account) == 0:
            return None
        return data_account[0]

    def set_login_data(self, handler, user_id, token, account):
        """
        ログイン確認（check_login）に成功したアカウントの情報を、handler.prm_cmnへ設定する。

        Parameters
        ----------
        handler : functions.handler.base_handler.BaseHandler
            リクエスト処理クラス
        user_id : int or string
            アカウントID
        token : string
            トークン
        account : dict
            アカウント（get_login_accountの戻り値）
        """
        # メンテナンス中の利用可否等の判定に使うため、"0"・"false"等の文字列を
        # 管理者として扱わないよう真偽値にそろえる（BaseApi.is_admin_accountと同じ判定）
        handler.prm_cmn["admin"] = UtilCheck.is_true(account["admin"])
        handler.prm_cmn["account_id"] = user_id
        handler.prm_cmn["token"] = token
        handler.prm_cmn["account_data"] = account
        handler.prm_cmn["account_auth"] = [k for k, v in self.get_account_auth(handler, user_id).items() if v is True or v == 1]
        handler.prm_cmn["account_settings"] = self.get_account_settings(handler, user_id)

    def check_auth(self, handler, need_auth):
        """
        権限確認処理

        Page・Apiクラスのneed_auth（表示・実行に必要な権限名）を、ログイン中のアカウントが
        持っているかを返す。

        Parameters
        ----------
        handler : functions.handler.base_handler.BaseHandler
            リクエスト処理クラス
        need_auth : string
            必要な権限名。空文字の場合は権限不要

        Returns
        -------
        boolean
            確認結果(True : 権限あり（権限不要を含む）、False : 権限なし)
        """
        return need_auth == "" or need_auth in handler.prm_cmn["account_auth"]

    def get_account(self, handler, user_id, input_password):
        """
        ユーザーIDとパスワードで有効なアカウントを取得する。
        一致しない場合はNoneを返す。

        パスワードはbcryptハッシュで保存されており、ソルトが含まれるため
        WHERE条件での突合はできない。user_idで取得した行を順に照合する。

        アカウントの削除は論理削除（is_active=false）であり、ユーザーIDの重複
        チェックは有効なアカウントのみを対象とするため、
        同じuser_idの行が複数並び得る。照合対象を有効なアカウントに限定しないと、
        削除済みの行が先にマッチし、正しい認証情報でもログインできなくなる。

        Parameters
        ----------
        handler : functions.handler.base_handler.BaseHandler
            リクエスト処理クラス
        user_id : string
            ユーザーID（tbl_account.user_id）
        input_password : string
            入力されたパスワード

        Returns
        -------
        dict
            アカウント（tbl_accountの行）。一致しない場合はNone
        """
        result = handler.ctrl_db["db_control"].select("tbl_account", dict_select={
            "user_id": user_id,
            "is_active": True
        })
        if len(result) == 0:
            return None
        for account in result:
            if UtilEncrypt.verify_password(input_password, account["password"]):
                return account
        return None

    def get_account_auth(self, handler, user_id):
        """
        アカウントの権限を取得する。

        アカウントの権限（tbl_auth）に、所属するグループの権限（tbl_group_auth）のうち
        付与されているものを重ねる。

        Parameters
        ----------
        handler : functions.handler.base_handler.BaseHandler
            リクエスト処理クラス
        user_id : int or string
            アカウントID

        Returns
        -------
        dict
            権限名（function）と権限の有無（auth_value）の辞書
        """
        result = {}
        for record in handler.ctrl_db["db_control"].select("tbl_auth", dict_select={
            "id": user_id
        }):
            result[record["function"]] = record["auth_value"]
        lst_affiliation = []
        for r in handler.ctrl_db["db_control"].select("tbl_group_affiliation", dict_select={
            "account_id": user_id
        }):
            lst_affiliation.append(r["group_id"])
        for group_id in lst_affiliation:
            for record in handler.ctrl_db["db_control"].select("tbl_group_auth", dict_select={
                "id": group_id
            }):
                if record["auth_value"]:
                    result[record["function"]] = record["auth_value"]
        return result

    def get_account_settings(self, handler, user_id):
        """
        アカウントの設定（tbl_account_settings）を取得する。

        Parameters
        ----------
        handler : functions.handler.base_handler.BaseHandler
            リクエスト処理クラス
        user_id : int or string
            アカウントID

        Returns
        -------
        dict
            設定キー（setting_key）と設定値（setting_value）の辞書
        """
        result = {}
        for r in handler.ctrl_db["db_control"].select("tbl_account_settings", dict_select={
            "id": user_id
        }):
            result[r["setting_key"]] = r["setting_value"]
        return result

    def get_auth_list(self, handler):
        """
        権限定義（mst_auth）の一覧を取得する。

        Parameters
        ----------
        handler : functions.handler.base_handler.BaseHandler
            リクエスト処理クラス

        Returns
        -------
        dict
            権限名（function）と権限定義（id・name・ref_name）の辞書
        """
        result = {}
        for record in handler.ctrl_db["db_control"].select("mst_auth"):
            result[record["function"]] = {
                "id": record["function"],
                "name": record["name"],
                "ref_name": record["name"]
            }
        return result
