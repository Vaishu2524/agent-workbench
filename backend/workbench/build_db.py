"""Build data/store.db from the public UCI Online Retail file (541,909 invoice lines, Dec 2010 - Dec 2011).

    python -m workbench.build_db            # downloads the file if it is not in data/
"""
from __future__ import annotations

import csv
from collections import Counter
import sqlite3
import sys
import urllib.request
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
URL = ("https://raw.githubusercontent.com/databricks/Spark-The-Definitive-Guide/master/"
       "data/retail-data/all/online-retail-dataset.csv")

SCHEMA = """
CREATE TABLE products (sku TEXT PRIMARY KEY, description TEXT);
CREATE TABLE orders (invoice TEXT PRIMARY KEY, customer_id TEXT, country TEXT NOT NULL,
                     invoice_date TEXT NOT NULL, is_cancelled INTEGER NOT NULL);
CREATE TABLE order_lines (invoice TEXT NOT NULL REFERENCES orders(invoice),
                          sku TEXT NOT NULL REFERENCES products(sku),
                          quantity INTEGER NOT NULL, unit_price REAL NOT NULL);
CREATE INDEX lines_invoice ON order_lines(invoice);
CREATE INDEX lines_sku ON order_lines(sku);
CREATE INDEX orders_date ON orders(invoice_date);
CREATE INDEX orders_customer ON orders(customer_id);
"""


def build(csv_path: Path, db_path: Path) -> dict:
    db_path.unlink(missing_ok=True)
    con = sqlite3.connect(db_path)
    con.executescript(SCHEMA)
    names: dict[str, Counter] = {}
    orders, lines = {}, []
    with csv_path.open(newline="", encoding="utf-8", errors="replace") as f:
        for r in csv.DictReader(f):
            inv, sku = r["InvoiceNo"].strip(), r["StockCode"].strip()
            desc = (r["Description"] or "").strip()
            names.setdefault(sku, Counter())
            if desc and float(r["UnitPrice"]) > 0:   # staff notes such as "mailout" sit on 0-price lines
                names[sku][desc] += 1
            elif desc:
                names[sku][desc] += 0.001
            if inv not in orders:
                when = datetime.strptime(r["InvoiceDate"], "%m/%d/%Y %H:%M").strftime("%Y-%m-%d %H:%M")
                orders[inv] = (inv, r["CustomerID"].strip() or None, r["Country"].strip(), when, int(inv.startswith("C")))
            lines.append((inv, sku, int(r["Quantity"]), float(r["UnitPrice"])))
    products = {sku: (c.most_common(1)[0][0] if c else None) for sku, c in names.items()}
    with con:
        con.executemany("INSERT INTO products VALUES (?, ?)", products.items())
        con.executemany("INSERT INTO orders VALUES (?, ?, ?, ?, ?)", orders.values())
        con.executemany("INSERT INTO order_lines VALUES (?, ?, ?, ?)", lines)
    con.execute("VACUUM")
    con.close()
    return {"products": len(products), "orders": len(orders), "lines": len(lines)}


def main() -> None:
    data = ROOT / "data"
    data.mkdir(exist_ok=True)
    csv_path = data / "online_retail.csv"
    if not csv_path.exists():
        print("downloading the dataset (about 45 MB) ...")
        urllib.request.urlretrieve(URL, csv_path)
    counts = build(csv_path, data / "store.db")
    print(f"data/store.db: {counts}")


if __name__ == "__main__":
    sys.exit(main())
