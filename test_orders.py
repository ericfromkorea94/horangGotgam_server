import io
import os
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import horangApp_admin as api
import orders
import store_settings
import order_requests
from sheet_rows import build_row, normalize_phone, matches_lookup, normalize_row


class OrdersTest(unittest.TestCase):
    def setUp(self):
        self.client = api.app.test_client()
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        db = patch.object(order_requests, "DB", Path(temp.name) / "requests.sqlite")
        db.start()
        self.addCleanup(db.stop)
        config_db = patch.object(store_settings, "DB", Path(temp.name) / "store.sqlite")
        config_db.start()
        self.addCleanup(config_db.stop)
        self.settings = dict(orderAvailable="true", product1="2", availableDate=["01/02"])
        self.data = dict(productType="gotgam", product1="1", reserveDate="입금순 순차배송",
                         send_name="가", rcv_name="나", rcv_address="주소",
                         send_contact="01012345678", rcv_contact="01012345678")
        env = patch.dict(os.environ, PRODUCT_TYPE="gotgam", SHEET_ID="g", SHEET_ID_DURUP="d")
        env.start()
        self.addCleanup(env.stop)
        for module, key in [(api.mongo_server, "load_order"), (api.google_sheets, "append_data"),
                            (api.google_sheets, "find_orders"), (api.google_sheets, "contains_order")]:
            mock = patch.object(module, key)
            setattr(self, key, mock.start())
            self.addCleanup(mock.stop)
        self.load_order.return_value = self.settings

    def test_admin(self):
        for path in ("count-box", "get-all-data"):
            self.assertEqual(self.client.get("/" + path).status_code, 401)
        for path in ("admin/order", "image-text", "update-order", "delete-date", "add-date"):
            self.assertEqual(self.client.post("/" + path).status_code, 401)
        self.assertEqual(self.client.post("/admin/login", json={"password": ""}).status_code, 401)
        token = self.client.post("/admin/login", json={"password": os.environ["ADMIN_PASSWORD"]}).json["token"]
        with patch.object(api.mongo_server, "update_order") as update:
            for value, code in [(token + "x", 401), (token, 200)]:
                res = self.client.post("/update-order", json={"orderAvailable": "false"},
                                       headers={"Authorization": "Bearer " + value})
                self.assertEqual(res.status_code, code)
            update.assert_called_once()

    def test_recheck(self):
        self.client.get("/load-order")
        self.settings["orderAvailable"] = "false"
        self.assertEqual(self.client.post("/submit-order", json=self.data).status_code, 409)
        self.load_order.side_effect = RuntimeError()
        self.assertEqual(self.client.post("/submit-order", json=self.data).status_code, 503)
        self.append_data.assert_not_called()

    def test_invalid(self):
        for change in [dict(product1="0"), dict(product1="-1"), dict(product1="3"),
                       dict(reserveDate="old"), dict(totalAmount=1), dict(send_contact="")]:
            self.assertIn(self.client.post("/submit-order", json=self.data | change).status_code, (400, 409))
        self.append_data.assert_not_called()

    def test_both_sheets(self):
        for product, sheet, tab, url, total, qty in [
            ("gotgam", "g", "응답", "/submit-order", 36000, ["1", "", "", "", ""]),
            ("durup", "d", "설문지 응답", "/submit-order-durup", 60000, ["2", ""])
        ]:
            os.environ["PRODUCT_TYPE"] = product
            self.assertEqual(self.client.get("/store-config").json["productType"], product)
            self.data.update(sheetName="wrong", productType=product, durup1=2,
                             reserveDate="즉시배송" if product == "durup" else orders.delivery_date("1/2"))
            wrong = "/submit-order" if product == "durup" else "/submit-order-durup"
            self.assertEqual(self.client.post(wrong, json=self.data).status_code, 409)
            self.assertEqual(self.client.post(url, json=self.data).json["totalAmount"], total)
            self.assertEqual(self.append_data.call_args.args[:2], (sheet, tab))
            row = [""] * (14 if product == "gotgam" else 15) + qty
            row.extend([""] * (1 if product == "gotgam" else 2) + [str(total)])
            self.find_orders.return_value = [row]
            res = self.client.post("/check-order", json=dict(name="가", phoneNumber="01012345678"))
            self.assertEqual(res.json[0]["orderList"], qty)
            self.assertEqual(res.json[0]["totalFee"], total)
            self.find_orders.assert_called_with(sheet, tab, name="가", phone="01012345678", order_number="")

    def submit(self, **overrides):
        return self.client.post("/submit-order", json=self.data | overrides)

    def test_catalog_and_threshold(self):
        catalog = self.client.get("/store-config").json
        self.assertEqual(catalog["prices"], orders.GOTGAM.prices)
        self.assertEqual(catalog["shippingThreshold"], 50000)
        self.assertEqual(orders.GOTGAM.totals(0)["shippingFee"], 0)
        self.assertEqual(orders.GOTGAM.totals(49999)["totalAmount"], 53999)
        self.assertEqual(orders.GOTGAM.totals(50000)["totalAmount"], 50000)
        self.assertEqual(orders.GOTGAM.totals(50001)["shippingFee"], 0)
        with patch.dict(orders.GOTGAM.prices, product1=50000):
            self.assertEqual(self.client.get("/load-order").json["prices"]["product1"], 50000)
            self.assertEqual(self.submit(totalAmount=50000).status_code, 200)
            self.assertEqual(self.append_data.call_args.args[2]["shippingFee"], 0)

    def test_year_and_shipping_dates(self):
        self.settings.update(currentYear="2026", availableDate=["2/10", "2/29", "02/10", "2/11"])
        response = self.client.get("/load-order").json
        self.assertEqual(response["currentYear"], "2026")
        self.assertEqual(response["deliveryOptions"], ["입금순 순차배송", "2월 10일(화)", "2월 11일(수)"])
        self.assertEqual(self.submit(reserveDate="2월 10일(수)").status_code, 409)
        self.assertEqual(self.submit(reserveDate="2월 10일(화)").status_code, 200)
        self.settings.update(currentYear=2028, availableDate=["2/29"])
        self.assertIn("2월 29일(화)", self.client.get("/load-order").json["deliveryOptions"])

    def test_durup_minimum_and_no_shipping(self):
        os.environ["PRODUCT_TYPE"] = "durup"
        self.data.update(productType="durup", reserveDate="즉시배송", durup1="1", durup2="1")
        self.assertEqual(self.client.get("/load-order").json["minimums"]["durup2"], 2)
        for qty in (1, "1", "01", "1.0", 11):
            res = self.client.post("/submit-order-durup", json=self.data | {"durup2": qty})
            self.assertIn(res.status_code, (400, 409))
        self.append_data.assert_not_called()
        self.data.update(durup1="", durup2="2")
        result = self.client.post("/submit-order-durup", json=self.data)
        row = build_row(self.append_data.call_args.args[2])
        self.assertEqual(row[15:20], ["", 2, 40000, 0, 40000])
        self.assertEqual(orders.DURUP.summary(row)["orderNumber"], result.json["orderNumber"])
        self.assertEqual(orders.DURUP.summary(row)["totalFee"], 40000)

    def test_phone_and_legacy_rows(self):
        self.assertEqual(normalize_phone(1012345678, legacy=True), "01012345678")
        self.assertEqual(normalize_phone("010-1234-5678"), "01012345678")
        self.assertEqual(normalize_phone("021234567"), "021234567")
        self.assertFalse(normalize_phone(1012345678))
        self.assertEqual(self.submit(send_contact="1012345678").status_code, 400)
        self.assertEqual(self.submit().status_code, 200)
        row = build_row(self.append_data.call_args.args[2])
        self.assertEqual((row[7], row[9]), ("01012345678", "01012345678"))
        self.assertEqual(row[20:23], [32000, 4000, 36000])
        row[7] = 1012345678
        row[9] = "1000001111"
        self.assertEqual(normalize_row(row)[7:10:2], ["01012345678", "01000001111"])
        self.assertTrue(matches_lookup(row, name="가", phone="01012345678", order_number=""))
        self.assertFalse(matches_lookup(row, name="가", phone="01000005678", order_number=""))
        self.assertEqual(orders.GOTGAM.summary(row[:20]+["36,000원"])["totalFee"], 36000)
        self.assertEqual(orders.GOTGAM.summary(row[:20]+["32,000", "4,000", "₩37,000"])["totalFee"], 37000)
        self.assertEqual(orders.GOTGAM.summary(row[:20]+["32,000", "4,000"])["totalFee"], 36000)

    def test_lookup_privacy(self):
        self.submit(send_name="테스트", rcv_name="수령인", rcv_address="비공개 상세주소")
        row = build_row(self.append_data.call_args.args[2])
        self.find_orders.return_value = [row]
        for invalid in ({"name": "테스트", "phoneNumber": "5678"},
                        {"orderNumber": "1", "phoneNumber": "5678"},
                        {"name": ["이름"], "phoneNumber": "9876"}):
            self.assertEqual(self.client.post("/check-order", json=invalid).status_code, 400)
        self.find_orders.assert_not_called()
        for body in [dict(name="테스트", phoneNumber="010-1234-5678"),
                     dict(orderNumber=row[2].lower().replace("-", ""), phoneNumber="5678")]:
            res = self.client.post("/check-order", json=body)
            self.assertEqual(res.status_code, 200)
            self.assertIn("no-store", res.headers["Cache-Control"])
            item = res.json[0]
            self.assertEqual(item["orderNumber"], row[2])
            self.assertEqual(item["send_contact"], "010-****-5678")
            self.assertNotIn("rcv_address", item)
            for raw in ("테스트", "수령인", "01012345678", "비공개 상세주소"):
                self.assertNotIn(raw, str(item))
            self.assertTrue(matches_lookup(row, **orders.lookup_key(body)))
        self.assertFalse(matches_lookup(row, name="", phone="2222", order_number=row[2]))

    def test_lookup_rate_limit(self):
        self.find_orders.return_value = []
        for n in range(13):
            data = dict(name="테스트", phoneNumber=f"0101234{n:04d}")
            res = self.client.post("/check-order", json=data)
            self.assertEqual(res.status_code, 200 if n < 12 else 429)
        self.assertEqual(self.find_orders.call_count, 12)

    def test_idempotent_submission(self):
        key = "a" * 32
        first = self.submit(requestId=key)
        self.assertRegex(first.json["orderNumber"], r"^HG(-[0-9A-F]{4}){4}$")
        self.settings["orderAvailable"] = "false"
        self.assertEqual(self.submit(requestId=key).json, first.json)
        self.assertEqual(self.submit(requestId=key, product1="2").status_code, 409)
        self.assertEqual(self.submit(requestId="bad").status_code, 400)
        self.append_data.assert_called_once()
        self.settings["orderAvailable"] = "true"
        second = self.submit(requestId="b"*32)
        self.assertNotEqual(first.json["orderNumber"], second.json["orderNumber"])
        self.assertEqual(self.append_data.call_count, 2)
        self.assertNotIn(b"01012345678", order_requests.DB.read_bytes())

    def test_concurrent_requests_write_once(self):
        import threading
        from concurrent.futures import ThreadPoolExecutor
        barrier = threading.Barrier(2)
        def read_settings():
            barrier.wait(timeout=5)
            return self.settings
        self.load_order.side_effect = read_settings
        def send(_):
            return api.app.test_client().post("/submit-order", json=self.data | {"requestId": "d"*32})
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(send, (1, 2)))
        self.assertEqual(sorted(r.status_code for r in results), [200, 409])
        self.append_data.assert_called_once()

    def test_interrupted_append_reconciles(self):
        self.append_data.side_effect = TimeoutError()
        self.assertEqual(self.submit().status_code, 503)
        number = self.append_data.call_args.args[2]["orderNumber"]
        self.assertEqual(self.submit().json["code"], "request_pending")
        self.contains_order.return_value = True
        with patch.object(order_requests, "RETRY_DELAY", 0):
            self.assertEqual(self.submit().json["orderNumber"], number)
        self.append_data.assert_called_once()

    def test_missing_append_retries_with_original_number(self):
        self.append_data.side_effect = [TimeoutError(), None]
        self.assertEqual(self.submit().status_code, 503)
        number = self.append_data.call_args.args[2]["orderNumber"]
        self.contains_order.return_value = False
        with patch.object(order_requests, "RETRY_DELAY", 0):
            self.assertEqual(self.submit().json["orderNumber"], number)
        self.assertEqual(self.append_data.call_count, 2)

    def admin_headers(self):
        return {"Authorization": "Bearer " + api.admin_auth.tokens.dumps("admin")}

    def test_admin_settings_validation(self):
        headers = self.admin_headers()
        with patch.object(api.mongo_server, "update_order") as update:
            for invalid in ({"currentYear": "26"}, {"orderAvailable": True},
                            {"product1": "-1"}, {"product2": "1.5"}, {"other": "yes"}):
                result = self.client.post("/update-order", json=invalid, headers=headers)
                self.assertEqual(result.status_code, 400)
            update.assert_not_called()
            self.client.post("/update-order", json={"currentYear": 2027}, headers=headers)
            update.assert_called_once_with({"currentYear": "2027"})
        with patch.object(api.mongo_server, "update_date") as change_dates:
            self.settings["currentYear"] = "2026"
            for dates in (["2/29"], ["2/1", "02/01"], ["3/32"], "3/1"):
                res = self.client.post("/add-date", json={"availableDate": dates}, headers=headers)
                self.assertEqual(res.status_code, 400)
            change_dates.assert_not_called()
            self.settings["currentYear"] = "2028"
            self.assertEqual(self.client.post("/add-date", json={"availableDate": ["2/29"]},
                                              headers=headers).status_code, 200)
            change_dates.assert_called_once_with({"availableDate": ["2/29"]})

    def test_admin_manual_checks_and_sequential_print(self):
        headers = self.admin_headers()
        self.settings["orderAvailable"] = "false"
        self.assertEqual(self.client.post("/admin/order", json=self.data, headers=headers).status_code, 409)
        self.append_data.assert_not_called()
        self.settings["orderAvailable"] = "true"
        response = self.client.post("/admin/order", json=self.data, headers=headers)
        self.assertEqual(response.json["totalAmount"], 36000)
        row = build_row(self.append_data.call_args.args[2])
        with patch.object(api.google_sheets, "get_filtered_data_by_date", return_value=[row]) as read:
            args = {"formattedDate": orders.SEQUENTIAL}
            res = self.client.get("/get-all-data", query_string=args, headers=headers)
            self.assertEqual(res.json[0][2], response.json["orderNumber"])
            read.assert_called_once_with("g", orders.SEQUENTIAL, "응답")
            self.assertEqual(self.client.get("/count-box", query_string=args, headers=headers).json, {"1_1": 1})
            self.assertEqual(self.client.get("/get-all-data?formattedDate=2/31", headers=headers).status_code, 400)

    def test_reject_large_or_invalid_payload(self):
        self.assertEqual(self.submit(send_name="a\nb").status_code, 400)
        self.assertEqual(self.submit(request_etc="x" * 65536).status_code, 413)
        self.assertEqual(self.submit(send_name="\ud800").status_code, 400)
        self.assertEqual(self.client.post("/check-order",
                         json={"name": "\ud800", "phoneNumber": "01000000000"}).status_code, 400)
        self.append_data.assert_not_called()
        self.find_orders.assert_not_called()

    def test_admin_image_input(self):
        from PIL import Image
        def upload(raw):
            response = self.client.post("/image-text", headers=self.admin_headers(),
                                        data={"file": (io.BytesIO(raw), "order.png")})
            self.addCleanup(response.request.input_stream.close)
            self.addCleanup(response.close)
            return response
        buf = io.BytesIO()
        Image.new("RGBA", (40, 40)).save(buf, format="PNG")
        with patch.object(api.google_ocr, "detect_text", return_value="모의 주문") as recognize:
            self.assertEqual(upload(b"invalid").status_code, 400)
            self.assertEqual(upload(b"x" * (10 * 1024 * 1024 + 1)).status_code, 413)
            recognize.assert_not_called()
            res = upload(buf.getvalue())
            self.assertEqual(res.json, "모의 주문")
            self.assertIn("no-store", res.headers["Cache-Control"])
            self.assertEqual(Image.open(io.BytesIO(recognize.call_args.args[0])).mode, "RGB")
            recognize.return_value = ""
            self.assertEqual(upload(buf.getvalue()).status_code, 422)
            recognize.side_effect = TimeoutError()
            self.assertEqual(upload(buf.getvalue()).status_code, 503)


@unittest.skipIf(api.DEV, "The development image uses SQLite in place of gspread")
class GoogleSheetsTest(unittest.TestCase):
    def test_raw_append(self):
        with patch.object(api.google_sheets, "init_client") as client:
            sheet = client.return_value.open_by_key.return_value.worksheet.return_value
            data = dict(productType="gotgam", orderNumber="HG-1111-2222-3333-4444",
                        send_name="=example", rcv_name="테스트", send_contact="01000000001",
                        rcv_contact="01000000002", rcv_address="모의 주소",
                        reserveDate=orders.SEQUENTIAL, request_delivery="", request_etc="",
                        subtotal=32000, shippingFee=4000, totalAmount=36000,
                        product1=1, product2="", product3="", product4="", product5="")
            api.google_sheets.append_data("g", "응답", data)
            args, kwargs = sheet.append_row.call_args
            self.assertEqual(kwargs["value_input_option"], "RAW")
            self.assertEqual(args[0][2], data["orderNumber"])
            self.assertEqual(args[0][6:10], ["=example", "01000000001", "테스트", "01000000002"])
            self.assertEqual(args[0][20:23], [32000, 4000, 36000])

    def test_recheck_after_sheet_sort(self):
        with patch.object(api.google_sheets, "init_client") as client:
            sheet = client.return_value.open_by_key.return_value.worksheet.return_value
            match = ["", "", "", "", "가", 1012345678]
            other = ["", "", "", "", "나", 1098765432]
            sheet.get.return_value = [[], match, other, match]
            sheet.batch_get.return_value = [[["", ""] + other + ["", "", ""]],
                                            [["", ""] + match + ["", "", ""]]]
            result = api.google_sheets.find_orders("g", "응답", name="가",
                                                   phone="01012345678", order_number="")
            sheet.batch_get.assert_called_once_with(["A2:W2", "A4:W4"])
            self.assertEqual(len(result), 1)
            self.assertEqual(result[0][6:8], ["가", "01012345678"])
