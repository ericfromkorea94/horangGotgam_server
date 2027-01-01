"""Pricing, delivery and the public order lookup contract."""
import os
import re
from datetime import datetime

from sheet_rows import KST, ORDER_NUMBER, normalize_phone

PRODUCT = os.getenv("PRODUCT_TYPE", "gotgam")
SEQUENTIAL = "입금순 순차배송"
IMMEDIATE = "즉시배송"
if PRODUCT == "gotgam":
    SHEET_ID = os.environ["SHEET_ID"]
    TAB = "응답"
    COLUMNS = range(14, 19)
    TOTAL = 22
    PRICES = dict(product1=32000, product2=45000, product3=65000,
                  product4=85000, product5=110000)
    MINIMUMS = dict.fromkeys(PRICES, 1)
    MAXIMUMS = {}
    SHIPPING_THRESHOLD, SHIPPING_FEE = 50000, 4000
elif PRODUCT == "durup":
    SHEET_ID = os.environ["SHEET_ID_DURUP"]
    TAB = "설문지 응답"
    COLUMNS = range(15, 17)
    TOTAL = 19
    PRICES = dict(durup1=30000, durup2=20000)
    MINIMUMS = dict(durup1=1, durup2=2)
    MAXIMUMS = dict(durup1=10, durup2=10)
    SHIPPING_THRESHOLD, SHIPPING_FEE = 0, 0
else:
    raise ValueError("Invalid PRODUCT_TYPE")


def catalog():
    return dict(productType=PRODUCT, prices=PRICES, minimums=MINIMUMS,
                maximums=MAXIMUMS, shippingThreshold=SHIPPING_THRESHOLD,
                shippingFee=SHIPPING_FEE)


def season_year(settings):
    raw = str(settings.get("currentYear", "")).strip()
    return int(raw) if re.fullmatch(r"[12][0-9]{3}", raw) else datetime.now(KST).year


def delivery_date(value, year=None):
    if value == "가능한 빨리(1월초 순차배송)":
        return "가능한빨리"
    if not isinstance(value, str) or not re.fullmatch(r"[0-9]{1,2}/[0-9]{1,2}", value):
        raise ValueError("Invalid month/day")
    year = year or datetime.now(KST).year
    date = datetime.strptime(f"{year}/{value}", "%Y/%m/%d")
    return f"{date.month}월 {date.day}일({'월화수목금토일'[date.weekday()]})"


def delivery_options(settings):
    if PRODUCT == "durup":
        return [IMMEDIATE]
    dates = [SEQUENTIAL]
    for value in settings.get("availableDate") or []:
        try:
            label = delivery_date(value, season_year(settings))
        except ValueError:
            continue
        if label not in dates:
            dates.append(label)
    return dates


def public_settings(settings):
    return {**settings, **catalog(), "currentYear": str(season_year(settings)),
            "deliveryOptions": delivery_options(settings)}


def totals(subtotal):
    shipping = SHIPPING_FEE if 0 < subtotal < SHIPPING_THRESHOLD else 0
    return dict(subtotal=subtotal, shippingFee=shipping, totalAmount=subtotal + shipping)


def validate(data, settings):
    if settings.get("orderAvailable") != "true":
        return "주문 접수가 마감되었습니다.", 409
    for key in ("send_name", "rcv_name", "rcv_address"):
        if not isinstance(data.get(key), str) or not data[key].strip():
            return "이름과 주소를 확인해주세요.", 400
        data[key] = data[key].strip()
        if key != "rcv_address" and not data[key].isprintable():
            return "성함에 사용할 수 없는 문자가 있습니다.", 400
        if len(data[key]) > (300 if key == "rcv_address" else 80):
            return "이름 또는 주소가 너무 깁니다.", 400
    for key in ("send_contact", "rcv_contact"):
        data[key] = normalize_phone(data.get(key))
        if not data[key]:
            return "연락처를 0으로 시작하는 전체 번호로 입력해주세요.", 400
    for key in ("request_etc", "request_delivery"):
        if not isinstance(data.setdefault(key, ""), str) or len(data[key]) > 500:
            return "요청사항은 500자 이내로 입력해주세요.", 400

    if data.get("reserveDate") not in delivery_options(settings):
        return "발송일을 다시 선택해주세요.", 409

    subtotal = 0
    for key, price in PRICES.items():
        raw = str(data.get(key, ""))
        if not re.fullmatch(r"[0-9]{0,6}", raw):
            return "상품 수량을 확인해주세요.", 400
        qty = int(raw or 0)
        if 0 < qty < MINIMUMS[key]:
            return f"곁순두릅은 {MINIMUMS[key]}kg 이상 주문해주세요.", 400
        limit = MAXIMUMS.get(key, settings.get(key))
        if qty and (not str(limit).isdecimal() or qty > int(limit)):
            return "주문 가능 수량이 변경되었습니다.", 409
        data[key] = qty or ""
        subtotal += qty * price
    if not subtotal:
        return "상품을 선택해주세요.", 400
    amounts = totals(subtotal)
    if data.get("totalAmount", amounts["totalAmount"]) != amounts["totalAmount"]:
        return "주문 금액이 변경되었습니다. 새로고침 후 다시 시도해주세요.", 409
    data.update(amounts)


def lookup_key(data):
    """Name + full phone works for historical orders with no order number."""
    if not isinstance(data, dict):
        return None
    name, number, phone = (data.get(key, "") for key in ("name", "orderNumber", "phoneNumber"))
    if not all(isinstance(v, str) for v in (name, number, phone)):
        return None
    if number.strip():
        code = re.sub(r"[\s-]", "", number).upper()
        if not re.fullmatch(r"HG[0-9A-F]{16}", code) or not re.fullmatch(r"[0-9]{4}", phone):
            return None
        canonical = "HG" + "".join("-" + code[i:i+4] for i in range(2, 18, 4))
        return dict(order_number=canonical, name="", phone=phone)
    phone = normalize_phone(phone)
    if not phone or not 1 <= len(name.strip()) <= 80 or not name.strip().isprintable():
        return None
    return dict(name=name.strip(), order_number="", phone=phone)


def masked_contact(raw):
    phone = normalize_phone(raw, legacy=True)
    if not phone:
        return ""
    prefix = phone[:2] if phone.startswith("02") else phone[:3]
    return f"{prefix}-****-{phone[-4:]}"


def masked_name(raw):
    value = str(raw).strip()
    return value[:1] + "*" * max(1, len(value) - 1) if value else ""


def amount_at(row, index):
    if index >= len(row):
        return None
    cleaned = re.sub(r"[\s,₩원]", "", str(row[index]))
    return int(cleaned) if re.fullmatch(r"[0-9]{1,12}", cleaned) else None


def summary(row):
    # Older appends put the shipping-inclusive amount in U and left V/W empty.
    total = amount_at(row, TOTAL)
    if total is None:
        subtotal = amount_at(row, TOTAL - 2)
        if subtotal is not None:
            total = subtotal + (amount_at(row, TOTAL - 1) or 0)
    return dict(productType=PRODUCT, expected_date=row[1],
                orderNumber=row[2] if ORDER_NUMBER.fullmatch(str(row[2])) else "",
                send_name=masked_name(row[6]), send_contact=masked_contact(row[7]),
                rcv_name=masked_name(row[8]), rcv_contact=masked_contact(row[9]),
                orderList=[row[i] if i < len(row) else "" for i in COLUMNS],
                totalFee=total)
