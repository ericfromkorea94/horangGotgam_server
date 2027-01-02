import os
import re
import time

from flask import Flask, jsonify, request, send_file, redirect
from flask_cors import CORS
from werkzeug.exceptions import BadRequest, RequestEntityTooLarge

DEV = bool(os.environ.get("HORANG_DEV_SQLITE"))
if DEV:
    import dev_store as google_sheets
    import dev_store as mongo_server
else:
    import mongo_server
    import google_sheets
import admin_auth
import google_ocr
import orders
import order_requests
import store_settings
from sheet_rows import aggregate_box_data

app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = 64 * 1024
CORS(app)


@app.after_request
def private_api(response):
    if (request.method == "POST" or request.path.startswith("/admin/")
            or request.path in {"/get-all-data", "/count-box", "/load-order", "/store-config"}):
        response.headers["Cache-Control"] = "private, no-store"
    return response


@app.errorhandler(RequestEntityTooLarge)
def request_too_large(error):
    return jsonify(error="이미지 또는 입력 내용이 너무 큽니다."), 413


@app.errorhandler(BadRequest)
def bad_request(error):
    return jsonify(error="입력 내용을 확인해주세요."), 400


app.post("/admin/login")(admin_auth.login)


@app.get("/")
@app.get("/public/")
def index():
    if DEV:
        return jsonify(service="horang-dev")
    if not os.path.isfile("index.html") or not os.path.getsize("index.html"):
        return jsonify(service="horang")
    if request.path == "/public/":
        return redirect("/")
    return send_file("index.html")


@app.get("/store-config")
def store_config():
    return jsonify(store_settings.load().product.catalog())


def inspect_target(code, target):
    try:
        return google_sheets.inspect_sheet(
            target.sheet_id, target.tab, orders.PRODUCTS[code].total_index + 1)
    except store_settings.InvalidSetting as exc:
        raise store_settings.InvalidSetting(f"{store_settings.LABELS[code]} {exc}") from None


@app.errorhandler(store_settings.InvalidSetting)
def invalid_setting(error):
    return jsonify(error=str(error)), 400


@app.errorhandler(store_settings.Conflict)
def settings_conflict(error):
    return jsonify(error="다른 화면에서 판매 연결을 변경했습니다. 최신 설정을 다시 불러와주세요."), 409


@app.post("/admin/store-settings/check")
@admin_auth.admin_only
def check_sheet():
    data = request.get_json(silent=True)
    if not isinstance(data, dict) or data.keys() != {"productType", "sheet"}:
        raise store_settings.InvalidSetting("확인할 상품과 문서를 선택해주세요.")
    code = data["productType"]
    if not isinstance(code, str) or code not in orders.PRODUCTS:
        raise store_settings.InvalidSetting("상품을 확인해주세요.")
    target = store_settings.parse_target(data["sheet"])
    try:
        title = inspect_target(code, target)
    except store_settings.InvalidSetting:
        raise
    except Exception as exc:
        app.logger.warning("Sheet inspection unavailable (%s)", type(exc).__name__)
        return jsonify(error="문서를 확인하지 못했습니다. 잠시 후 다시 시도해주세요."), 503
    return jsonify(title=title, tab=target.tab)


@app.route("/admin/store-settings", methods=["GET", "POST"])
@admin_auth.admin_only
def admin_store_settings():
    try:
        current = store_settings.load()
        account = google_sheets.service_account()
        defaults = store_settings.defaults().fields()
        if request.method == "POST":
            candidate = store_settings.prepare(request.get_json(silent=True), current)
            if candidate.code != current.code or candidate.sheets != current.sheets:
                for code, target in candidate.sheets.items():
                    if target != current.sheets[code] or (code == candidate.code and code != current.code):
                        inspect_target(code, target)
                store_settings.save(candidate)
                current = candidate
        return jsonify(**current.fields(), version=current.version,
                       defaults=defaults, development=DEV, serviceAccount=account)
    except (store_settings.InvalidSetting, store_settings.Conflict):
        raise
    except Exception as exc:
        app.logger.warning("Store settings unavailable (%s)", type(exc).__name__)
        return jsonify(error="판매 연결을 처리하지 못했습니다. 잠시 후 설정을 다시 불러와주세요."), 503


@app.post("/check-order")
def check_order():
    lookup = orders.lookup_key(request.get_json(silent=True))
    if not lookup:
        return jsonify(error="주문자 성함과 전체 연락처 또는 주문번호와 연락처 끝 네 자리를 확인해주세요."), 400
    try:
        store = store_settings.load()
        if not order_requests.allow_lookup(store.code, lookup):
            return jsonify(error="조회 횟수가 많습니다. 1분 후 다시 시도해주세요."), 429
        matches = google_sheets.find_orders(store.target.sheet_id, store.target.tab, **lookup)
    except Exception:
        app.logger.warning("Order lookup unavailable")
        return jsonify(error="주문 내역을 불러오지 못했습니다. 잠시 후 다시 시도해주세요."), 503
    result = [store.product.summary(row) for row in matches if len(row) > 10]
    return jsonify(result if result else {"error": "일치하는 주문이 없습니다."})


def filtered_rows(store):
    if request.args.get("storeVersion", str(store.order_version)) != str(store.order_version):
        raise store_settings.Conflict
    if store.code == "durup":
        date = orders.IMMEDIATE
    elif request.args.get("formattedDate") == orders.SEQUENTIAL:
        date = orders.SEQUENTIAL
    else:
        year = orders.season_year(mongo_server.load_order())
        try:
            date = orders.delivery_date(request.args.get("formattedDate"), year)
        except ValueError:
            raise BadRequest("발송일을 확인해주세요.") from None
    return google_sheets.get_filtered_data_by_date(store.target.sheet_id, date, store.target.tab)


@app.get("/count-box")
@admin_auth.admin_only
def count_box():
    store = store_settings.load()
    return jsonify(aggregate_box_data(filtered_rows(store), store.product.columns))


@app.get("/get-all-data")
@admin_auth.admin_only
def get_all_data_route():
    return jsonify(filtered_rows(store_settings.load()))


@app.post("/submit-order", defaults={"product": "gotgam"})
@app.post("/submit-order-durup", defaults={"product": "durup"})
def submit_order(product):
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify(error="잘못된 주문입니다."), 400
    try:
        with store_settings.snapshot() as store:
            if (product is not None and product != store.code) or data.get("productType") != store.code:
                return jsonify(error="판매 상품이 변경되었습니다. 홈에서 다시 주문해주세요."), 409
            version = data.get("storeVersion", store.order_version)
            if type(version) is not int or version != store.order_version:
                return jsonify(error="판매 설정이 변경되었습니다. 새로고침 후 다시 주문해주세요."), 409
            try:
                identity = store.order_identity(data)
            except ValueError:
                return jsonify(error="주문 요청 번호를 확인해주세요."), 400
            return save_order(data, identity, store)
    except order_requests.RequestConflict:
        return jsonify(error="이전 요청과 내용이 다릅니다. 주문 내역을 확인한 뒤 새 주문을 시작해주세요.",
                       code="request_conflict"), 409
    except order_requests.RequestPending:
        return jsonify(error="이전 주문을 확인 중입니다. 주문 조회 후 같은 내용으로 다시 시도해주세요.",
                       code="request_pending"), 409
    except Exception as exc:
        # No payload, tokens, customer information or third-party error body in logs.
        app.logger.warning("Order submission unavailable (%s)", type(exc).__name__)
        return jsonify(error="접수 여부를 확인할 수 없습니다. 먼저 주문을 조회한 뒤 다시 시도해주세요."), 503


def save_order(data, identity, store):
    previous = order_requests.existing(identity)
    if previous:
        if not previous["done"]:
            # Never issue another append while the first worker can still be writing.
            if time.time() - previous["updated"] < order_requests.RETRY_DELAY:
                raise order_requests.RequestPending
            if google_sheets.contains_order(store.target.sheet_id, store.target.tab, previous["number"]):
                order_requests.complete(previous["number"])
                return receipt(previous["number"], previous["total"])
        else:
            return receipt(previous["number"], previous["total"])

    settings = mongo_server.load_order()
    issue = store.product.validate(data, settings)
    if issue:
        message, code = issue
        return jsonify(error=message), code
    number = order_requests.reserve(identity, data["totalAmount"], previous)
    data["orderNumber"] = number
    google_sheets.append_data(store.target.sheet_id, store.target.tab, data)
    order_requests.complete(number)
    app.logger.info("Order accepted product=%s", store.code)
    return receipt(number, data["totalAmount"])


def receipt(number, total):
    return jsonify(success=True, orderNumber=number, totalAmount=total)


@app.post("/admin/order")
@admin_auth.admin_only
def manual_order():
    return submit_order(None)


@app.post("/image-text")
@admin_auth.admin_only
def image_text():
    request.max_content_length = 12 * 1024 * 1024
    file = request.files.get("file")
    if not file:
        return jsonify(error="이미지를 선택해주세요."), 400
    from PIL import Image
    raw = file.read(10 * 1024 * 1024 + 1)
    if len(raw) > 10 * 1024 * 1024:
        raise RequestEntityTooLarge()
    try:
        content = google_ocr.prepare_image(raw)
    except (Image.DecompressionBombError, OSError, ValueError, SyntaxError):
        return jsonify(error="2천만 화소 이하의 JPG, PNG 또는 WebP 이미지를 선택해주세요."), 400
    try:
        text = google_ocr.detect_text(content)
    except Exception as exc:
        app.logger.warning("OCR unavailable (%s)", type(exc).__name__)
        return jsonify(error="문자를 인식하지 못했습니다. 더 선명한 이미지로 다시 시도해주세요."), 503
    if not text:
        return jsonify(error="읽을 수 있는 글자가 없습니다."), 422
    return jsonify(text)


@app.get("/load-order")
def load_order():
    store = store_settings.load()
    return jsonify(**store.product.public_settings(mongo_server.load_order()), storeVersion=store.order_version)


@app.post("/update-order")
@admin_auth.admin_only
def update_order():
    data = request.get_json(silent=True)
    quantity_keys = {f"product{i}" for i in range(1, 6)}
    if not isinstance(data, dict) or not data or data.keys() - (quantity_keys | {"orderAvailable", "currentYear"}):
        return jsonify(error="설정 항목을 확인해주세요."), 400
    if "currentYear" in data and not re.fullmatch(r"[12][0-9]{3}", str(data["currentYear"])):
        return jsonify(error="판매 연도를 네 자리로 입력해주세요."), 400
    if "orderAvailable" in data and data["orderAvailable"] not in ("true", "false"):
        return jsonify(error="주문 가능 여부를 확인해주세요."), 400
    for key in quantity_keys.intersection(data):
        if not re.fullmatch(r"[0-9]{1,4}", str(data[key])):
            return jsonify(error="수량은 0~9999 사이의 정수로 입력해주세요."), 400
    mongo_server.update_order({key: str(value) for key, value in data.items()})
    return jsonify(success=True)


@app.post("/add-date")
@admin_auth.admin_only
def add_date():
    data = request.get_json(silent=True)
    dates = data.get("availableDate") if isinstance(data, dict) else None
    if not isinstance(dates, list):
        return jsonify(error="날짜를 확인해주세요."), 400
    try:
        year = orders.season_year(mongo_server.load_order())
        labels = [orders.delivery_date(value, year) for value in dates]
    except ValueError:
        return jsonify(error="판매 연도에 맞는 날짜를 입력해주세요."), 400
    if len(set(labels)) != len(dates):
        return jsonify(error="이미 등록된 날짜입니다."), 400
    mongo_server.update_date({"availableDate": dates})
    return jsonify(success=True)


@app.post("/delete-date")
@admin_auth.admin_only
def delete_date():
    data = request.get_json(silent=True)
    if not isinstance(data, dict) or not isinstance(data.get("availableDate"), str):
        return jsonify(error="날짜를 확인해주세요."), 400
    if mongo_server.delete_date({"availableDate": data["availableDate"]}):
        return jsonify(success=True)
    return jsonify(success=False), 404
