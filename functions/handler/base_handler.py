# -*- coding: utf-8 -*-

import json
import uuid
import traceback
import threading
import urllib.parse
from datetime import datetime
from collections import OrderedDict
from tornado import web, escape
from tornado.options import options
from tornado.log import app_log
from functions.common.initialize_data import InitializeData
from functions.common.control_db import ControlDB
from functions.auth.base_auth import BaseAuth

class BaseHandler(web.RequestHandler):
    """
    HTTPリクエスト処理基底クラス

    Attributes
    ----------
    pages : list of functions.page.*.Page
        ユーザ定義Pageクラスの配列
    admin_page : boolean
        本リクエスト処理が管理者用機能であるかどうかを示す。
        True : 管理者用
        False : 一般利用者用
    ctrl_define : functions.common.control_define.ControlDefine
        定義管理クラス
    auth : functions.auth.base_auth.BaseAuth
        認証クラス（案件ごとにBaseAuthを継承したAuthクラスがあればそのインスタンス）
    ctrl_db : functions.common.control_db.ControlDB
        DB管理クラス
    lock : threading.Lock
        排他制御オブジェクト
    prm_cmn : dict
        汎用パラメータ格納辞書
    prm_get : dict
        GETパラメータ格納辞書
    prm_req : dict
        POSTパラメータ格納辞書

    Notes
    -----
    新たなリクエスト処理を実装する場合、本クラスを継承して実装すること。
    """

    # 認証クラス。initializeで認証クラスを渡されなかった場合（単体テスト等）の既定値
    auth = BaseAuth()

    # 無操作タイムアウト（分）。以前の参照（BaseHandler.TOKEN_IDLE_TIMEOUT_MINUTES）を保つための
    # 別名で、認証の処理はこの値を使わない。値を変える場合は認証クラスを継承して
    # TOKEN_IDLE_TIMEOUT_MINUTESを上書きし、参照する場合はhandler.auth.TOKEN_IDLE_TIMEOUT_MINUTESを使うこと
    TOKEN_IDLE_TIMEOUT_MINUTES = BaseAuth.TOKEN_IDLE_TIMEOUT_MINUTES

    def initialize(self, pages, ctrl_define, auth=None):
        """
        初期化処理

        Parameters
        ----------
        pages : Pageクラス配列
            ユーザ定義Pageクラスの配列
        ctrl_define : ControlDefine
            定義管理クラス
        auth : BaseAuth, default None
            認証クラス。未指定の場合はBaseAuthを使う
        """
        self.pages = pages
        self.ctrl_define = ctrl_define
        if auth is not None:
            self.auth = auth
        self.lock = threading.Lock()
        # 応答の確定（finish）を遅らせるか。Trueの間、view_json・view_downloadは
        # 応答を書き込むだけでfinishしない（ApiHandler.call_apiがコミットの成功後にfinishする）
        self.defer_finish = False

        # 汎用パラメータ
        self.prm_cmn = OrderedDict()
        # GETパラメータ
        self.prm_get = OrderedDict()
        # リクエストパラメータ
        self.prm_req = OrderedDict()

    def prepare(self):
        """
        リクエスト前処理
        """
        # DB制御
        self.ctrl_db = ControlDB(self.ctrl_define)

        # 基本設定読込
        self.prm_cmn["use_ssl"] = options.ssl
        if not options.ssl:
            self.prm_cmn["http_host"] = "http://{0}:{1}".format(options.host_name, options.port)
            self.prm_cmn["websocket_host"] = "ws://{0}:{1}".format(options.host_name, options.port)
        else:
            self.prm_cmn["http_host"] = "https://{0}:{1}".format(options.host_name, options.ssl_port)
            self.prm_cmn["websocket_host"] = "wss://{0}:{1}".format(options.host_name, options.ssl_port)
        self.prm_cmn["use_ldap"] = options.ldap

        self.is_error = False
        try:
            for param in self.request.query.split("&"):
                if param == "":
                    break
                key = param.split("=")
                self.prm_get[key[0]] = self.get_query_arguments(key[0])
            for key in self.request.arguments.keys():
                self.prm_req[key] = self.get_arguments(key)
            self.prm_file = OrderedDict()
            for key in self.request.files.keys():
                self.prm_file[key] = self.request.files[key]

            # 初期設定の要否確認
            self.lock.acquire()
            try:
                tbl_setting = self.ctrl_db["db_control"].select("tbl_setting")
            except:
                tbl_setting = []
            if len(tbl_setting) == 0:
                InitializeData.exec(self)
            self.lock.release()

            for record in self.ctrl_db["db_control"].select("tbl_setting"):
                self.prm_cmn[record["setting_key"]] = record["setting_value"]
        except web.HTTPError:
            # クエリ文字列・フォームの値がUTF-8として復号できない場合、Tornadoの
            # decode_argument（get_query_arguments・get_argumentsから呼ばれる）が
            # 400のHTTPErrorを送出する。リクエストの誤りであり予期しないエラー（500 CE-9999）
            # ではないため、そのまま送出し、応答の形式は各ハンドラに任せる
            # （ApiHandler.prepareは400 VALIDATION_ERRORのJSONで返す）
            raise
        except Exception as e:
            self.append_log(self.prm_cmn.get("account_id", "Non Login"), "alert")
            print(e)
            self.append_message("CE-9999", [str(e)])
            for m in str(traceback.format_exc()).splitlines():
                print(m)
                self.append_message("", [m], "alert")
            self.is_error = True

    def on_finish(self):
        """
        リクエスト後処理
        """
        # DBクローズ
        self.ctrl_db.__del__()

    def get(self, *args):
        """
        GETリクエスト処理
        """
        self.proc_access("get", args)

    def post(self, *args):
        """
        POSTリクエスト処理
        """
        self.proc_access("post", args)

    def put(self, *args):
        """
        PUTリクエスト処理
        """
        self.proc_access("put", args)

    def patch(self, *args):
        """
        PUTリクエスト処理
        """
        self.proc_access("patch", args)

    def delete(self, *args):
        """
        DELETEリクエスト処理
        """
        self.proc_access("delete", args)

    def proc_access(self, mode, args):
        """
        共通リクエスト処理
        """
        pass

    def view_download(self, file_name, file_io):
        """
        ファイルダウンロード応答処理

        Parameters
        ----------
        file_name : string
            ダウンロードファイル名
        file_io : FileIO
            ダウンロード対象のファイルIOオブジェクト
        """
        self.set_header("Content-Type", "application/octet-stream")
        quote_name = urllib.parse.quote(file_name)
        self.set_header("Content-Disposition", f"attachment; filename={quote_name}; filename*=UTF-8'{quote_name}'")
        buf_size = 4096
        while True:
            data = file_io.read(buf_size)
            if not data:
                break
            self.write(data)
        self.finish_response()

    def view_json(self, resonse):
        """
        JSON応答処理

        Parameters
        ----------
        response : dict
            応答電文
        """
        self.set_header("Content-Type", "application/json")
        self.write(json.dumps(resonse))
        self.finish_response()

    def finish_response(self):
        """
        応答確定処理

        defer_finishがTrueの間は確定しない（書き込んだ応答はバッファに残り、
        呼び出し側がコミットの成功後にfinishする）
        """
        if self.defer_finish:
            return
        self.finish()

    def raise_http_error(self, http_cd, msg_cd, msg_prm=[]):
        """
        HTTPエラー例外生成処理
        
        Parameters
        ----------
        http_cd : int
            HTTPステータスコード
        msg_cd : string
            メッセージコード
        msg_prm : array, default []
            メッセージ付随情報
        
        Raises
        -------
        HTTPError
            HTTPエラー例外
        """
        raise web.HTTPError(http_cd, log_message=self.get_message(msg_cd, msg_prm))

    def set_http_status(self, http_cd, msg_cd=None, msg_prm=[]):
        """
        HTTPステータスコード設定処理
        
        Parameters
        ----------
        http_cd : int
            HTTPステータスコード
        msg_cd : string
            メッセージコード
        msg_prm : array, default []
            メッセージ付随情報
        """
        self.set_status(http_cd, reason=self.get_message(msg_cd, msg_prm) if msg_cd is not None else None)
    
    def return_error_json(self, http_cd, msg_cd, msg_prm=[], details={}):
        """
        エラー発生時用JSON応答処理
        
        Parameters
        ----------
        http_cd : int
            HTTPステータスコード
        msg_cd : string
            メッセージコード
        msg_prm : array, default []
            メッセージ付随情報
        details :  dict or list, default {}
            エラー詳細を項目名(key)と詳細(value)で定義。同じ項目名を複数返す場合は
            (項目名, 詳細) のリストで渡す（並べた順に返す）
        """
        self.set_http_status(http_cd, msg_cd, msg_prm)
        result = {
            "error": {
                "code": msg_cd,
                "message": self.get_message(msg_cd, msg_prm)
            }
        }
        items = list(details.items()) if isinstance(details, dict) else list(details)
        if len(items) > 0:
            result["error"]["details"] = []
            for key, message in items:
                result["error"]["details"].append({
                    "field": key,
                    "message": message
                })
        self.view_json(result)

    def get_cookie_value(self, key):
        """
        cookie取得処理

        Parameters
        ----------
        key : string
            cookieのキー値
        """
        value = self.get_signed_cookie(key)
        if not value: return None
        return escape.xhtml_unescape(value)

    def set_cookie_value(self, key, value):
        """
        cookie設定処理

        Parameters
        ----------
        key : string
            cookieのキー値
        value : string
            cookieの設定値
        """
        self.set_signed_cookie(key, escape.xhtml_escape(value))

    def get_message(self, msg_cd, msg_prm=[]):
        """
        メッセージ取得処理

        Parameters
        ----------
        msg_cd : string
            メッセージID
        msg_prm : list of string ,default []
            メッセージに埋め込むパラメータ配列。

        Returns
        -------
        string
            フォーマットされたメッセージ文字列。
            メッセージ未定義の場合、および必要なパラメータが不足していて
            埋め込みに失敗した場合は「[コード] メッセージ未定義」を返す。
        """
        undefined_message = f"[{msg_cd}] メッセージ未定義"
        def_message = self.ctrl_define["message"]["def"].get(msg_cd, {})
        try:
            return def_message.get("text", undefined_message).format(msg_prm)
        except (IndexError, KeyError, ValueError):
            # パラメータ不足でエラー応答自体が500になることを避け、
            # 未定義扱いとしてフロント側のコード別メッセージへフォールバックさせる
            return undefined_message

    def append_message(self, msg_cd, msg_prm=[], msg_type="normal"):
        """
        メッセージ追加処理（基底実装）

        PageHandler等のサブクラスで画面表示用にオーバーライドされる。
        基底クラスではログ出力のみ行う。

        Parameters
        ----------
        msg_cd : string
            メッセージコード
        msg_prm : list of string, default []
            メッセージに埋め込むパラメータ配列
        msg_type : string, default normal
            メッセージ種別(alert,warning,normal,debug)
        """
        message = self.get_message(msg_cd, msg_prm) if msg_cd else " ".join(msg_prm)
        self.append_log(message, msg_type)

    def append_log(self, message, msg_type="normal"):
        """
        APPログ出力処理

        Parameters
        ----------
        message : string
            出力するログメッセージ。
        msg_type : string, default normal
            ログレベル(alert,warning,normal,debug)。
        """
        if msg_type == "alert":
            app_log.error(message)
        elif msg_type == "warning":
            app_log.warning(message)
        elif msg_type == "normal":
            app_log.info(message)
        else:
            app_log.debug(message)

    def append_access_hist(self):
        """
        操作履歴追加処理

        Parameters
        ----------
        op : string
            操作名
        return_op : string
            表示操作
        """
        access_data = {
            "access_date": datetime.now().strftime("%Y-%m-%d"),
            "account_id": self.prm_cmn["account_id"]
        }
        if len(self.ctrl_db["db_control"].select("tbl_access_hist", access_data)) > 0:
            return
        self.ctrl_db["db_control"].begin()
        self.ctrl_db["db_control"].insert("tbl_access_hist", [access_data])
        self.ctrl_db["db_control"].commit()

    def get_operation_id(self):
        """
        操作ID取得処理

        Returns
        -------
        string
            操作ID
        """
        operation_id = self.prm_req.get("_xsrf")
        if operation_id is None:
            operation_id = uuid.uuid4().hex
        else:
            operation_id = operation_id[0].split("|")[2]
        return operation_id

    def get_operation(self):
        """
        操作履歴取得処理
        """
        operation_id = self.get_operation_id()
        return self.ctrl_db["db_control"].select("tbl_operation_hist", { "operation_id": operation_id })

    def append_operation(self, op, return_op):
        """
        操作履歴追加処理

        Parameters
        ----------
        op : string
            操作名
        return_op : string
            表示操作
        """
        self.ctrl_db["db_control"].begin()
        operation_id = self.get_operation_id()
        operation_data = {
            "operation_date": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "operation_id": operation_id,
            "account_id": self.prm_cmn["account_id"],
            "operation": op,
            "return_operation": return_op,
            "args": json.dumps(self.prm_req)
        }
        self.ctrl_db["db_control"].insert("tbl_operation_hist", [operation_data])
        self.ctrl_db["db_control"].commit()

    # ------------------------------------------------------------------
    # 認証処理（認証クラス self.auth への委譲）
    #
    # 実装は認証クラス（functions.auth.base_auth.BaseAuth、または案件ごとにそれを継承した
    # Authクラス）にある。処理を変える場合は本クラスを書き換えず、認証クラスを継承して
    # オーバーライドすること。以下は、Page・Apiクラスからの呼び出し
    # （handler.check_login()・handler.create_token(...)等）のための窓口で、
    # 引数・戻り値は認証クラスの同名のメソッドを参照
    # ------------------------------------------------------------------

    def check_login(self):
        """ログイン確認処理"""
        return self.auth.check_login(self)

    def check_auth(self, need_auth):
        """権限確認処理"""
        return self.auth.check_auth(self, need_auth)

    def check_ldap(self, user_id, user_password):
        """LDAP認証処理"""
        return self.auth.check_ldap(self, user_id, user_password)

    def create_token(self, param):
        """トークン生成処理"""
        return self.auth.create_token(self, param)

    def extract_token(self):
        """トークン取得処理"""
        return self.auth.extract_token(self)

    def verify_token(self, token):
        """トークン認証処理"""
        return self.auth.verify_token(self, token)

    def refresh_token(self, user_id, token):
        """トークン有効期限更新処理"""
        self.auth.refresh_token(self, user_id, token)

    def get_token_account_id(self, user_id):
        """トークンのアカウントID（tbl_account_token.id）の値を返す"""
        return self.auth.get_token_account_id(self, user_id)

    def get_account_id(self, user_id):
        """アカウントID（tbl_account.id）の値を返す"""
        return self.auth.get_account_id(self, user_id)

    def get_token_expires_at(self):
        """トークンの有効期限（tbl_account_token.expires_at）を返す"""
        return self.auth.get_token_expires_at(self)

    def extend_token(self, user_id, token):
        """トークン有効期限延長処理（ログイン確認）"""
        self.auth.extend_token(self, user_id, token)

    def invalidate_token(self, user_id):
        """トークン無効化処理"""
        self.auth.invalidate_token(self, user_id)

    def check_token_revoked(self, token):
        """トークン無効状態確認処理"""
        return self.auth.check_token_revoked(self, token)

    def commit_token_change(self, change):
        """トークンの更新を、1つのトランザクションでコミットする"""
        self.auth.commit_token_change(self, change)

    def create_secret(self):
        """シークレットキー生成処理"""
        return self.auth.create_secret(self)

    def create_secret_uri(self, secret, user_id):
        """シークレット登録用URI生成処理"""
        return self.auth.create_secret_uri(self, secret, user_id)

    def create_qrcode(self, data):
        """QRコード生成処理"""
        return self.auth.create_qrcode(self, data)

    def verify_secret(self, secret, code):
        """MFAコード認証処理"""
        return self.auth.verify_secret(self, secret, code)

    def get_account(self, user_id, input_password):
        """ユーザーIDとパスワードで有効なアカウントを取得する"""
        return self.auth.get_account(self, user_id, input_password)

    def get_account_auth(self, user_id):
        """アカウントの権限を取得する"""
        return self.auth.get_account_auth(self, user_id)

    def get_account_settings(self, user_id):
        """アカウントの設定を取得する"""
        return self.auth.get_account_settings(self, user_id)

    def get_auth_list(self):
        """権限定義の一覧を取得する"""
        return self.auth.get_auth_list(self)
