"""Inputs rebuilt the same way every time instead of being committed.

``sales`` has the columns of ``large_sample_data_250k_rows.xlsx`` from the
team's functional-testing folder: a Customers sheet (9 columns) and a
Transactions sheet (12 columns), by default 500 and 10,000 rows. The full
250k-row size is far too slow to extract in a test run. A fixed seed makes the
content identical across runs.
"""
from __future__ import annotations

import os
import random
import tempfile
from datetime import datetime, timedelta
from pathlib import Path

_VERSION = 2
_CITIES = {
    "Chennai": "South", "Bengaluru": "South", "Hyderabad": "South", "Kochi": "South",
    "Mumbai": "West", "Pune": "West", "Ahmedabad": "West",
    "Delhi": "North", "Jaipur": "North", "Lucknow": "North",
    "Kolkata": "East", "Bhubaneswar": "East",
}
_FIRST = ("Arjun", "Divya", "Kavya", "Rahul", "Priya", "Vikram", "Ananya", "Rohit", "Meera", "Sanjay")
_LAST = ("Iyer", "Kumar", "Nair", "Reddy", "Sharma", "Gupta", "Das", "Patel", "Singh", "Menon")
_TIERS = ("Bronze", "Silver", "Gold", "Platinum")
_CATEGORIES = {"Beauty": "BEA", "Grocery": "GRO", "Home": "HOM", "Electronics": "ELE", "Fashion": "FAS"}
_PAYMENTS = ("UPI", "Cash", "Debit Card", "Credit Card", "Net Banking")
_STATUSES = ("Delivered", "Delivered", "Delivered", "Returned", "Cancelled")


def _sales(path: Path, customers: int = 500, transactions: int = 10_000) -> None:
    from openpyxl import Workbook

    rng = random.Random(20250101)
    wb = Workbook(write_only=True)
    cust = wb.create_sheet("Customers")
    cust.append(["CustomerID", "FirstName", "LastName", "Email", "City", "Region", "SignupDate", "Age", "LoyaltyTier"])
    cities = list(_CITIES)
    for i in range(1, customers + 1):
        first, last, city = rng.choice(_FIRST), rng.choice(_LAST), rng.choice(cities)
        cust.append([
            f"CUST{i:06d}", first, last, f"{first.lower()}.{last.lower()}{i}@example.com",
            city, _CITIES[city], datetime(2020, 1, 1) + timedelta(days=rng.randrange(1800)),
            rng.randrange(18, 75), rng.choice(_TIERS),
        ])
    txn = wb.create_sheet("Transactions")
    txn.append([
        "TransactionID", "OrderDateTime", "CustomerID", "City", "Category", "Product",
        "Quantity", "UnitPrice", "Discount", "TotalAmount", "PaymentMethod", "Status",
    ])
    when = datetime(2025, 1, 1)
    categories = list(_CATEGORIES)
    for i in range(1, transactions + 1):
        when += timedelta(seconds=rng.randrange(5, 240))
        category = rng.choice(categories)
        qty = rng.randrange(1, 9)
        price = round(rng.uniform(5, 1000), 2)
        discount = rng.choice((0, 0, 0.05, 0.1, 0.15, 0.2))
        txn.append([
            f"TXN{i:08d}", when, f"CUST{rng.randrange(1, customers + 1):06d}", rng.choice(cities),
            category, f"{_CATEGORIES[category]}-{rng.randrange(1, 200):04d}", qty, price, discount,
            round(qty * price * (1 - discount), 2), rng.choice(_PAYMENTS), rng.choice(_STATUSES),
        ])
    wb.save(path)


GENERATORS = {"sales": _sales}


def generated_input(name: str, filename: str) -> Path:
    """Build (once) and return the generated input file."""
    root = Path(os.environ.get("DHARA_E2E_CACHE_DIR") or Path(tempfile.gettempdir()) / "dhara-e2e-inputs")
    path = root / f"v{_VERSION}-{name}" / filename
    if not path.is_file():
        path.parent.mkdir(parents=True, exist_ok=True)
        partial = path.with_suffix(path.suffix + ".partial")
        GENERATORS[name](partial)
        partial.replace(path)
    return path
