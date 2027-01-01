"""Read and update only the store's order settings in MongoDB."""
from functools import lru_cache
import os

import certifi
from dotenv import load_dotenv
from pymongo import MongoClient

load_dotenv()
FIELDS = ("currentYear", "availableDate", "orderAvailable",
          "product1", "product2", "product3", "product4", "product5")


@lru_cache(maxsize=1)
def settings():
    database = os.environ["MONGO_DB"]
    host = os.environ["MONGO_CLUSTER"]
    client = MongoClient(
        f"mongodb+srv://{host}/{database}?retryWrites=true&w=majority",
        username=os.environ["MONGO_USER"], password=os.environ["MONGO_PWD"],
        tlsCAFile=certifi.where(), serverSelectionTimeoutMS=8000, timeoutMS=10000,
    )
    return client[database]["orderList_options"]


def load_order():
    return settings().find_one({}, {"_id": 0, **dict.fromkeys(FIELDS, 1)}) or {}


def update_order(values):
    if not settings().update_one({}, {"$set": values}).matched_count:
        raise RuntimeError("Missing order settings")


def update_date(values):
    update_order({"availableDate": values["availableDate"]})


def delete_date(values):
    result = settings().update_one({}, {"$pull": {"availableDate": values["availableDate"]}})
    return result.modified_count > 0
