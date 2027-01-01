"""Local development storage. No Google or MongoDB credentials required."""
import json
import os
import sqlite3
from contextlib import closing
from datetime import datetime

from sheet_rows import KST, build_row, matches_lookup, normalize_row

DB = os.environ["HORANG_DEV_SQLITE"]
with closing(sqlite3.connect(DB)) as db, db:
    db.execute("CREATE TABLE IF NOT EXISTS orders (product TEXT, payload TEXT)")
    db.execute("CREATE TABLE IF NOT EXISTS settings (id INTEGER PRIMARY KEY, payload TEXT)")
    defaults = dict(currentYear=str(datetime.now(KST).year), orderAvailable="true", availableDate=[],
                    **{f"product{i}": "10" for i in range(1, 6)})
    db.execute("INSERT OR IGNORE INTO settings VALUES (1, ?)", (json.dumps(defaults),))


def load_order():
    with closing(sqlite3.connect(DB)) as db:
        return json.loads(db.execute("SELECT payload FROM settings WHERE id=1").fetchone()[0])


def update_order(values):
    with closing(sqlite3.connect(DB)) as db, db:
        db.execute("UPDATE settings SET payload=json_patch(payload, ?) WHERE id=1", (json.dumps(values),))


def update_date(values):
    update_order({"availableDate": values["availableDate"]})


def delete_date(values):
    dates = load_order()["availableDate"]
    if values["availableDate"] not in dates:
        return False
    dates.remove(values["availableDate"])
    update_date({"availableDate": dates})
    return True


def append_data(product, tab, data):
    row = [str(value) for value in build_row(data)]
    with closing(sqlite3.connect(DB)) as db, db:
        db.execute("INSERT INTO orders VALUES (?, ?)", (product, json.dumps(row)))


def rows(product):
    with closing(sqlite3.connect(DB)) as db:
        for (payload,) in db.execute("SELECT payload FROM orders WHERE product=?", (product,)):
            yield json.loads(payload)


def contains_order(product, tab, number):
    return any(len(row) > 2 and row[2] == number for row in rows(product))


def find_orders(product, tab, **lookup):
    return [normalize_row(row) for row in rows(product) if matches_lookup(row, **lookup)]


def get_filtered_data_by_date(product, value, tab):
    return [normalize_row(row) for row in rows(product) if row[1] == value]
