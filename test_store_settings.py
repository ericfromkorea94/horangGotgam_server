"""The web switcher must work without a process reload or real Sheets writes."""
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
import unittest
from unittest.mock import patch

import horangApp_admin as api
import orders
import order_requests
import store_settings as config
from sheet_rows import build_row

PATH = "/admin/store-settings"
GOTGAM_ID = "1" + "g" * 43
DURUP_ID = "1" + "d" * 43
NEW_ID = "1" + "s" * 43
EMAIL = "example@service.example"


class StoreSettingsTest(unittest.TestCase):
    def setUp(self):
        self.client = api.app.test_client()
        self.headers = {"Authorization": "Bearer " + api.admin_auth.tokens.dumps("admin")}
        temp = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch.object(config, "DB", temp / "store.sqlite3"))
        self.enterContext(patch.object(order_requests, "DB", temp / "orders.sqlite3"))
        self.enterContext(patch.dict(os.environ, PRODUCT_TYPE="gotgam", SHEET_ID=GOTGAM_ID,
                                     SHEET_ID_DURUP=DURUP_ID))
        self.enterContext(patch.object(api.google_sheets, "service_account", return_value=EMAIL))
        self.inspect = self.enterContext(patch.object(api.google_sheets, "inspect_sheet", return_value="주문 문서"))
        self.append = self.enterContext(patch.object(api.google_sheets, "append_data"))
        self.enterContext(patch.object(api.mongo_server, "load_order",
                                      return_value=dict(product1="5", orderAvailable="true")))
        self.payload = dict(**config.defaults().fields(), version=0)
        self.data = dict(productType="gotgam", product1=1, reserveDate=orders.SEQUENTIAL,
                         send_name="테스트", send_contact="01000001234", rcv_name="수신",
                         rcv_contact="01000001235", rcv_address="모의주소", requestId="a" * 32)

    def read(self):
        result = self.client.get(PATH, headers=self.headers)
        self.assertEqual(result.status_code, 200)
        self.assertIn("no-store", result.headers["Cache-Control"])
        return result.json

    def save(self, data):
        return self.client.post(PATH, headers=self.headers, json=data)

    def test_only_authenticated_admin_can_see_or_edit_destinations(self):
        for method, path in (("GET", PATH), ("POST", PATH), ("POST", PATH + "/check")):
            for headers in ({}, {"Authorization": "Bearer invalid"}):
                res = self.client.open(path, method=method, headers=headers)
                self.assertEqual(res.status_code, 401)
                self.assertIn("no-store", res.headers["Cache-Control"])
        first = self.read()
        self.assertEqual(first["defaults"], config.defaults().fields())
        self.assertEqual(first["serviceAccount"], EMAIL)
        self.assertEqual(first.keys(), {"productType", "sheets", "version", "defaults",
                                        "development", "serviceAccount"})
        for path in ("/store-config", "/load-order"):
            response = self.client.get(path)
            self.assertEqual(response.status_code, 200)
            for private in [GOTGAM_ID, DURUP_ID, "sheets", EMAIL, "serviceAccount", "defaults"]:
                self.assertNotIn(private, response.text)
        self.inspect.assert_not_called()

    def test_switch_applies_to_entire_order_flow_and_retains_defaults(self):
        self.payload["productType"] = "durup"
        self.payload["sheets"]["durup"] = dict(
            url=f" https://docs.google.com/spreadsheets/u/1/d/{NEW_ID}/edit?usp=sharing#gid=97 ", tab=" 봄 주문 ")
        saved = self.save(self.payload)
        self.assertEqual(saved.status_code, 200)
        self.inspect.assert_called_once_with(NEW_ID, "봄 주문", 20)
        self.assertEqual(saved.json, self.read())
        self.assertEqual(saved.json["sheets"]["durup"]["url"], f"https://docs.google.com/spreadsheets/d/{NEW_ID}/edit")
        self.assertEqual(os.environ["PRODUCT_TYPE"], "gotgam")
        self.assertEqual(self.client.get("/store-config").json["productType"], "durup")
        settings = self.client.get("/load-order").json
        self.assertEqual(settings["deliveryOptions"], [orders.IMMEDIATE])
        self.assertEqual(settings["storeVersion"], 1)
        self.assertEqual(self.client.post("/submit-order", json=self.data).status_code, 409)
        order = dict(self.data, productType="durup", durup1=1, reserveDate=orders.IMMEDIATE, storeVersion=1)
        res = self.client.post("/submit-order-durup", json=order)
        self.assertEqual(res.json["totalAmount"], 30000)
        self.assertEqual(self.append.call_args.args[:2], (NEW_ID, "봄 주문"))
        row = build_row(self.append.call_args.args[2])
        with patch.object(api.google_sheets, "find_orders", return_value=[row]) as lookup:
            found = self.client.post("/check-order", json={"name": "테스트", "phoneNumber": "01000001234"})
            self.assertEqual(found.json[0]["productType"], "durup")
            self.assertEqual(lookup.call_args.args, (NEW_ID, "봄 주문"))
        with patch.object(api.google_sheets, "get_filtered_data_by_date", return_value=[row]) as read:
            self.assertEqual(self.client.get("/count-box", headers=self.headers).json, {"1_1": 1})
            self.assertEqual(self.client.get("/get-all-data", headers=self.headers).json, [row])
            read.assert_called_with(NEW_ID, orders.IMMEDIATE, "봄 주문")
            self.assertEqual(self.client.get("/get-all-data?storeVersion=0", headers=self.headers).status_code, 409)
        restored = self.save(dict(saved.json["defaults"], version=1))
        self.assertEqual(restored.json["productType"], "gotgam")
        self.assertEqual(restored.json["sheets"], config.defaults().fields()["sheets"])

    def test_reject_bad_input_and_never_follow_user_urls(self):
        for item in ({"productType": []}, {"productType": "other"}, {"sheets": {}},
                     {"ADMIN_PASSWORD": "new"}, {"version": False}):
            self.assertIn(self.save(self.payload | item).status_code, (400, 409))
        for bad in (dict(url=""), dict(url=[]), dict(tab=" "), dict(tab="x\ny"), dict(tab=["응답"]),
                    dict(tab="x"*101), dict(url="https://example.org/spreadsheets/d/" + NEW_ID),
                    dict(url=f"https://docs.google.com@invalid.test/spreadsheets/d/{NEW_ID}/edit"),
                    dict(url=f"http://docs.google.com/spreadsheets/d/{NEW_ID}"), dict(url="file:///path"),
                    dict(url="../" + NEW_ID), dict(sheetId="unrecognized"), self.payload["sheets"]["durup"]):
            data = deepcopy(self.payload)
            data["sheets"]["gotgam"].update(bad)
            self.assertEqual(self.save(data).status_code, 400)
        self.inspect.assert_not_called()
        self.assertEqual(self.read()["version"], 0)

    def test_check_is_read_only_failed_verification_preserves_both_links(self):
        target = {"url": NEW_ID, "tab": "다음 시즌"}
        result = self.client.post(PATH + "/check", headers=self.headers, json={"productType": "gotgam", "sheet": target})
        self.assertEqual(result.json, dict(title="주문 문서", tab="다음 시즌"))
        self.inspect.assert_called_once_with(NEW_ID, "다음 시즌", 23)
        self.assertEqual(self.read()["version"], 0)
        self.payload["sheets"]["gotgam"] = target
        self.payload["productType"] = "durup"
        for error, status in [(config.InvalidSetting("탭이 없습니다."), 400), (TimeoutError("PRIVATE"), 503)]:
            self.inspect.side_effect = ["ok", error]
            result = self.save(self.payload)
            self.assertEqual(result.status_code, status)
            self.assertNotIn("PRIVATE", result.text)
            self.assertEqual(self.read()["sheets"], config.defaults().fields()["sheets"])
            self.assertEqual(self.read()["productType"], "gotgam")
        self.append.assert_not_called()

    def test_inactive_swap_does_not_invalidate_checkout_but_active_swap_does(self):
        self.payload["sheets"]["durup"]["url"] = NEW_ID
        self.assertEqual(self.save(self.payload).status_code, 200)
        self.assertEqual(self.client.get("/load-order").json["storeVersion"], 0)
        previous = self.client.post("/submit-order", json=dict(self.data, storeVersion=0))
        self.assertEqual(previous.status_code, 200)
        self.assertEqual(self.save(self.payload).status_code, 409)
        self.payload["version"] = 1
        self.payload["sheets"]["gotgam"] = dict(url=NEW_ID, tab="다른 탭")
        self.assertEqual(self.save(self.payload).status_code, 200)
        for path in ("/submit-order", "/admin/order"):
            stale = self.client.post(path, json=dict(self.data, storeVersion=0), headers=self.headers)
            self.assertEqual(stale.status_code, 409)
            retry = self.client.post(path, json=dict(self.data, storeVersion=1), headers=self.headers)
            self.assertEqual(retry.json["code"], "request_conflict")
        self.append.assert_called_once()
        res = self.client.post("/admin/order", json=dict(self.data, storeVersion=1, requestId="b"*32),
                               headers=self.headers)
        self.assertEqual(res.status_code, 200)
        self.assertEqual(self.append.call_args.args[:2], (NEW_ID, "다른 탭"))

    def test_switch_waits_for_append_and_racing_settings_cannot_overwrite(self):
        first = config.prepare(dict(self.payload, productType="durup"), config.load())
        second = config.prepare(self.payload, config.load())
        entered, release = Event(), Event()
        def append(*args):
            entered.set()
            self.assertTrue(release.wait(4))
        self.append.side_effect = append
        with ThreadPoolExecutor(max_workers=2) as pool:
            accepting = pool.submit(api.app.test_client().post, "/submit-order", json=self.data)
            self.assertTrue(entered.wait(3))
            switching = pool.submit(config.save, first)
            try:
                self.assertFalse(switching.done())
            finally:
                release.set()
            self.assertEqual(accepting.result(timeout=4).status_code, 200)
            switching.result(timeout=4)
        self.assertEqual(self.append.call_args.args[:2], (GOTGAM_ID, "응답"))
        self.assertEqual(config.load().code, "durup")
        with self.assertRaises(config.Conflict):
            config.save(second)


@unittest.skipIf(api.DEV, "Development storage does not call Google")
class SheetsCredentialsTest(unittest.TestCase):
    def setUp(self):
        self.sheets = api.google_sheets
        self.path = Path(self.enterContext(TemporaryDirectory())) / "auth.json"
        self.enterContext(patch.dict(os.environ, SHEETS_CREDENTIALS=str(self.path)))
        self.addCleanup(self.sheets._load_credentials.cache_clear)
        self.account = "orders@sample-project.iam.gserviceaccount.com"
        self.config = {
            "type": "external_account",
            "audience": "//iam.googleapis.com/projects/123456/locations/global/workloadIdentityPools/orders/providers/api",
            "subject_token_type": "urn:ietf:params:oauth:token-type:mtls",
            "token_url": "https://sts.mtls.googleapis.com/v1/token",
            "credential_source": {"certificate": {"certificate_config_location": "/app/auth/example.json"}},
            "service_account_impersonation_url": (
                "https://iamcredentials.googleapis.com/v1/projects/-/serviceAccounts/"
                f"{self.account}:generateAccessToken"
            ),
        }

    def test_certificate_identity_is_shared_by_admin_and_orders(self):
        self.path.write_text(json.dumps(self.config))
        creds = self.sheets.credentials()
        self.assertEqual(self.sheets.service_account(), self.account)
        self.assertEqual(tuple(creds.scopes), ("https://www.googleapis.com/auth/spreadsheets",))
        self.assertIs(self.sheets.init_client().http_client.auth, creds)
        self.assertFalse(creds.valid)  # No network request just to display the address.

    def test_legacy_key_and_credential_rotation(self):
        legacy = {"type": "service_account"}
        self.path.write_text(json.dumps(legacy))
        stamp = self.path.stat().st_mtime_ns
        with patch.object(self.sheets.google_service_account.Credentials, "from_service_account_info") as load:
            self.assertIs(self.sheets.credentials(), load.return_value)
            load.assert_called_once_with(legacy, scopes=self.sheets.SCOPES)
        self.path.write_text(json.dumps(self.config))
        os.utime(self.path, ns=(stamp, stamp + 1_000_000_000))
        self.assertEqual(self.sheets.service_account(), self.account)

    def test_reject_other_token_sources_or_impersonation_endpoints(self):
        for changes in ({"type": "authorized_user"}, {"credential_source": {"url": "https://example.org"}},
                        {"service_account_impersonation_url": "https://example.org/iamcredentials.googleapis.com"},
                        {"token_url": "https://sts.mtls.googleapis.com.example.org/v1/token"}):
            with self.subTest(changes=changes):
                self.path.write_text(json.dumps(dict(self.config, **changes)))
                with self.assertRaisesRegex(ValueError, "Unsupported Sheets"):
                    self.sheets.credentials()


@unittest.skipIf(api.DEV, "Development storage does not call Google")
class SheetInspectionTest(unittest.TestCase):
    def test_only_metadata_is_read_and_unusable_tabs_are_rejected(self):
        tab = dict(title="응답", sheetType="GRID", gridProperties=dict(columnCount=23))
        sheet = dict(properties=tab)
        with patch.object(api.google_sheets, "init_client") as init:
            http = init.return_value.http_client
            http.fetch_sheet_metadata.return_value = dict(properties={"title": "문서"}, sheets=[sheet])
            inspect = api.google_sheets.inspect_sheet
            self.assertEqual(inspect(NEW_ID, "응답", 23), "문서")
            self.assertIn("fields", http.fetch_sheet_metadata.call_args.kwargs["params"])
            self.assertNotIn("data", http.fetch_sheet_metadata.call_args.kwargs["params"]["fields"])
            for title, columns in (("없는 탭", 23), ("응답", 24)):
                with self.assertRaises(config.InvalidSetting):
                    inspect(NEW_ID, title, columns)
            sheet["protectedRanges"] = [{"requestingUserCanEdit": False, "range": {"startColumnIndex": 2}}]
            with self.assertRaises(config.InvalidSetting):
                inspect(NEW_ID, "응답", 23)
            init.return_value.open_by_key.assert_not_called()
