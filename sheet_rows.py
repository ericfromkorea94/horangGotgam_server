"""Row formats shared by Google Sheets and the SQLite development store."""
import re
from datetime import datetime
from zoneinfo import ZoneInfo

KST = ZoneInfo("Asia/Seoul")
ORDER_NUMBER = re.compile(r"HG(?:-[0-9A-F]{4}){4}")


def normalize_phone(value, *, legacy=False):
    """Repair old numeric sheet cells without ever converting new phones to ints."""
    if not isinstance(value, (str, int)):
        return ""
    digits = re.sub(r"[\s()-]", "", str(value))
    if digits.startswith("+82"):
        digits = "0" + digits[3:].removeprefix("0")
    if legacy and re.fullmatch(r"[1-9][0-9]{7,9}", digits):
        digits = "0" + digits
    return digits if re.fullmatch(r"0[0-9]{8,10}", digits) else ""


def normalize_row(row):
    result = list(row)
    for col in (7, 9):
        if len(result) > col:
            result[col] = normalize_phone(result[col], legacy=True) or result[col]
    return result


def build_row(data):
    # A–K are shared. C is the existing number column. H and J must be RAW strings.
    row = [
        datetime.now(KST).strftime("%Y. %m. %d %p %I:%M:%S"),
        data["reserveDate"], data["orderNumber"], "", "", "",
        data["send_name"], data["send_contact"], data["rcv_name"],
        data["rcv_contact"], data["rcv_address"],
    ]
    if data["productType"] == "gotgam":
        row.extend([data["request_delivery"], "", data["request_etc"]])
        row.extend(data[f"product{i}"] for i in range(1, 6))
        row.append("")  # T, 기타
    else:
        row.extend(["", "", data["request_delivery"], data["request_etc"],
                    data["durup1"], data["durup2"]])
    # U/V/W (곶감) or R/S/T (두릅).
    row.extend([data["subtotal"], data["shippingFee"], data["totalAmount"]])
    return row


def aggregate_box_data(data, columns=range(14, 19)):
    counts = {}
    for row in data:
        for number, index in enumerate(columns, 1):
            value = str(row[index]).strip() if index < len(row) else ""
            if re.fullmatch(r"[0-9]{1,6}", value) and int(value) > 0:
                key = f"{number}_{int(value)}"
                counts[key] = counts.get(key, 0) + 1
    return counts


def matches_contact(code, customer, contact, *, name, phone, order_number):
    contact = normalize_phone(contact, legacy=True)
    if order_number:
        return code == order_number and bool(contact) and contact.endswith(phone)
    return str(customer).strip() == name and bool(contact) and contact == phone


def matches_lookup(row, **lookup):
    return len(row) >= 11 and matches_contact(row[2], row[6], row[7], **lookup)
