"""Google Sheets storage for the active storefront."""
import os

import gspread
from google.oauth2.service_account import Credentials

from sheet_rows import build_row, matches_contact, matches_lookup, normalize_row


def init_client():
    key = os.environ.get("SHEETS_CREDENTIALS", "./auth/horang-gotgam-df58ef690daa.json")
    creds = Credentials.from_service_account_file(
        key, scopes=["https://www.googleapis.com/auth/spreadsheets"])
    client = gspread.authorize(creds)
    client.set_timeout((4, 12))
    return client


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
