"""One durable storefront selection shared by the Gunicorn workers."""
from contextlib import closing, contextmanager
from dataclasses import dataclass
import os
import re
import sqlite3
from urllib.parse import urlsplit

import order_requests
from orders import PRODUCTS

DB = order_requests.DIRECTORY / "store-settings.sqlite3"
DEV = bool(os.environ.get("HORANG_DEV_SQLITE"))
SHEET_KEYS = {"gotgam": "SHEET_ID", "durup": "SHEET_ID_DURUP"}
LABELS = {"gotgam": "곶감", "durup": "두릅"}


class InvalidSetting(ValueError):
    pass


class Conflict(Exception):
    pass


@dataclass(frozen=True)
class Target:
    sheet_id: str
    tab: str

    def fields(self):
        url = self.sheet_id
        if url and not (DEV and url in PRODUCTS):
            url = f"https://docs.google.com/spreadsheets/d/{url}/edit"
        return {"url": url, "tab": self.tab}


@dataclass(frozen=True)
class Store:
    code: str
    sheets: dict[str, Target]
    version: int = 0
    order_version: int = 0

    @property
    def product(self):
        return PRODUCTS[self.code]

    @property
    def target(self):
        return self.sheets[self.code]

    def order_identity(self, data):
        initial = defaults().sheets[self.code]
        destination = None if initial == self.target else (self.target.sheet_id, self.target.tab)
        return order_requests.identity(data, initial.sheet_id, destination)

    def fields(self):
        return {"productType": self.code, "sheets": {k: v.fields() for k, v in self.sheets.items()}}


def defaults():
    code = os.getenv("PRODUCT_TYPE", "gotgam")
    sheets = {key: Target(os.getenv(env, ""), PRODUCTS[key].default_tab)
              for key, env in SHEET_KEYS.items()}
    if code not in PRODUCTS or not sheets[code].sheet_id:
        raise RuntimeError("Missing initial storefront configuration")
    return Store(code, sheets)


def parse_target(data):
    if not isinstance(data, dict) or data.keys() != {"url", "tab"}:
        raise InvalidSetting("스프레드시트 주소와 탭 이름을 확인해주세요.")
    url, tab = data["url"], data["tab"]
    if not isinstance(url, str) or len(url) > 2048:
        raise InvalidSetting("스프레드시트 주소를 확인해주세요.")
    sheet_id = url.strip()
    if sheet_id.startswith("https://"):
        try:
            parts = urlsplit(sheet_id)
        except ValueError:
            raise InvalidSetting("스프레드시트 주소를 확인해주세요.") from None
        match = re.fullmatch(r"/spreadsheets/(?:u/\d+/)?d/([A-Za-z0-9_-]+)(?:/.*)?", parts.path)
        if parts.netloc != "docs.google.com" or not match:
            raise InvalidSetting("Google 스프레드시트의 공유 주소를 입력해주세요.")
        sheet_id = match[1]
    if not re.fullmatch(r"[A-Za-z0-9_-]{20,128}", sheet_id) and not (DEV and sheet_id in PRODUCTS):
        raise InvalidSetting("Google 스프레드시트 주소 또는 문서 ID를 입력해주세요.")
    if not isinstance(tab, str) or not 1 <= len(tab.strip()) <= 100 or not tab.isprintable():
        raise InvalidSetting("탭 이름을 1~100자로 입력해주세요.")
    return Target(sheet_id, tab.strip())


def prepare(data, current):
    if not isinstance(data, dict) or data.keys() != {"productType", "sheets", "version"}:
        raise InvalidSetting("저장할 항목을 확인해주세요.")
    code, sheets = data["productType"], data["sheets"]
    if not isinstance(code, str) or code not in PRODUCTS:
        raise InvalidSetting("곶감 또는 두릅을 선택해주세요.")
    if not isinstance(sheets, dict) or sheets.keys() != PRODUCTS.keys():
        raise InvalidSetting("두 상품의 연결 정보를 확인해주세요.")
    if type(data["version"]) is not int or data["version"] != current.version:
        raise Conflict
    targets = {}
    for key, value in sheets.items():
        if key != code and not current.sheets[key].sheet_id and value == current.sheets[key].fields():
            targets[key] = current.sheets[key]
            continue
        try:
            targets[key] = parse_target(value)
        except InvalidSetting as exc:
            raise InvalidSetting(f"{LABELS[key]} {exc}") from None
    if targets["gotgam"] == targets["durup"]:
        raise InvalidSetting("두 상품은 서로 다른 문서나 탭에 연결해주세요.")
    changed = current.code != code or current.target != targets[code]
    return Store(code, targets, current.version + 1, current.order_version + int(changed))


@contextmanager
def _transaction(*, write=False):
    DB.parent.mkdir(exist_ok=True, mode=0o700)
    # Separate from the order receipt DB. Readers can accept orders concurrently.
    with closing(sqlite3.connect(DB, timeout=3)) as db, db:
        db.execute("""CREATE TABLE IF NOT EXISTS storefront (
            id INTEGER PRIMARY KEY CHECK(id=1), product TEXT NOT NULL,
            gotgam_id TEXT NOT NULL, gotgam_tab TEXT NOT NULL,
            durup_id TEXT NOT NULL, durup_tab TEXT NOT NULL,
            version INTEGER NOT NULL, order_version INTEGER NOT NULL)""")
        db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
        row = db.execute("""SELECT product, gotgam_id, gotgam_tab, durup_id, durup_tab,
                            version, order_version FROM storefront WHERE id=1""").fetchone()
        current = Store(row[0], {"gotgam": Target(*row[1:3]), "durup": Target(*row[3:5])},
                        row[5], row[6]) if row else defaults()
        yield db, current


@contextmanager
def snapshot():
    # A switch cannot commit halfway through an order append.
    with _transaction() as (_, current):
        yield current


def load():
    with snapshot() as current:
        return current


def save(candidate):
    # Google metadata was checked outside this transaction. Recheck the version
    # here in case another administrator saved while the network call ran.
    with _transaction(write=True) as (db, current):
        if current.version + 1 != candidate.version:
            raise Conflict
        gotgam, durup = candidate.sheets["gotgam"], candidate.sheets["durup"]
        db.execute("INSERT OR REPLACE INTO storefront VALUES (1, ?, ?, ?, ?, ?, ?, ?)",
                   (candidate.code, gotgam.sheet_id, gotgam.tab, durup.sheet_id, durup.tab,
                    candidate.version, candidate.order_version))
