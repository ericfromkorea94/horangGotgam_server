"""Google Sheets storage for the active storefront."""
from functools import lru_cache
import json
import os
import re

import gspread
from google.auth import identity_pool
from gspread.exceptions import APIError
from google.oauth2 import service_account as google_service_account

from store_settings import InvalidSetting
from sheet_rows import build_row, matches_contact, matches_lookup, normalize_row

SCOPES = ("https://www.googleapis.com/auth/spreadsheets",)


def credentials():
    path = os.environ.get("SHEETS_CREDENTIALS", "./auth/horang-gotgam-df58ef690daa.json")
    return _load_credentials(path, os.stat(path).st_mtime_ns)


@lru_cache(maxsize=1)
def _load_credentials(path, modified):
    """Reuse short-lived tokens per worker until google-auth refreshes them or the file changes."""
    with open(path, encoding="utf-8") as file:
        info = json.load(file)
    if info.get("type") == "service_account":
        return google_service_account.Credentials.from_service_account_info(info, scopes=SCOPES)
    # Only the server's certificate provider may impersonate the Sheets account.
    if (info.get("type") != "external_account"
            or info.get("subject_token_type") != "urn:ietf:params:oauth:token-type:mtls"
            or info.get("token_url") != "https://sts.mtls.googleapis.com/v1/token"
            or set(info.get("credential_source", {})) != {"certificate"}
            or not re.fullmatch(
                r"https://iamcredentials\.googleapis\.com/v1/projects/-/serviceAccounts/"
                r"[a-z0-9-]+@[a-z0-9-]+\.iam\.gserviceaccount\.com:generateAccessToken",
                info.get("service_account_impersonation_url", ""))):
        raise ValueError("Unsupported Sheets credential configuration")
    return identity_pool.Credentials.from_info(info, scopes=SCOPES)


def service_account():
    return credentials().service_account_email


def init_client():
    client = gspread.authorize(credentials())
    client.set_timeout((4, 12))
    return client


def inspect_sheet(sheet_id, tab, columns):
    """Check only spreadsheet metadata. Do not fetch order rows or append test data."""
    client = init_client()
    client.set_timeout((3, 6))
    try:
        metadata = client.http_client.fetch_sheet_metadata(sheet_id, params={
            "fields": "properties(title),sheets(properties(title,sheetType,gridProperties(columnCount)),"
                      "protectedRanges(range,warningOnly,requestingUserCanEdit))"
        })
    except APIError as exc:
        if exc.response.status_code in (400, 403, 404):
            raise InvalidSetting("문서를 열 수 없습니다. 주소와 편집자 공유 설정을 확인해주세요.") from None
        raise
    sheet = next((s for s in metadata["sheets"] if s["properties"]["title"] == tab), None)
    if not sheet:
        raise InvalidSetting("해당 탭을 찾지 못했습니다. 문서 하단의 탭 이름을 확인해주세요.")
    info = sheet["properties"]
    if info.get("sheetType") != "GRID" or info.get("gridProperties", {}).get("columnCount", 0) < columns:
        raise InvalidSetting(f"주문 탭에 최소 {columns}개 열이 필요합니다.")
    for protection in sheet.get("protectedRanges", []):
        area = protection.get("range", {})
        if (not protection.get("warningOnly") and not protection.get("requestingUserCanEdit")
                and area.get("startColumnIndex", 0) < columns and "endRowIndex" not in area):
            raise InvalidSetting("주문을 기록할 열이 보호되어 있습니다. 탭의 편집 권한을 확인해주세요.")
    return metadata["properties"]["title"]


def append_data(sheet_id, tab, data):
    sheet = init_client().open_by_key(sheet_id).worksheet(tab)
    sheet.append_row(build_row(data), table_range="A4", value_input_option="RAW")


def contains_order(sheet_id, tab, number):
    sheet = init_client().open_by_key(sheet_id).worksheet(tab)
    return number in sheet.col_values(3)


def find_orders(sheet_id, tab, **lookup):
    sheet = init_client().open_by_key(sheet_id).worksheet(tab)
    # Only fetch identifying columns first. Recheck each full row in case
    # the operator sorted the spreadsheet between the two requests.
    identifiers = sheet.get("C:H", value_render_option="UNFORMATTED_VALUE")
    ranges = []
    for n, fields in enumerate(identifiers, 1):
        if len(fields) < 6:
            continue
        if matches_contact(fields[0], fields[4], fields[5], **lookup):
            ranges.append(f"A{n}:W{n}")
    orders = []
    for start in range(0, len(ranges), 50):
        batches = sheet.batch_get(ranges[start:start+50])
        for batch in batches:
            if batch and matches_lookup(batch[0], **lookup):
                orders.append(normalize_row(batch[0]))
    return orders


def get_filtered_data_by_date(sheet_id, date_string, tab):
    sheet = init_client().open_by_key(sheet_id).worksheet(tab)
    return [normalize_row(row) for row in sheet.get_all_values()
            if len(row) > 10 and row[1] == date_string]
