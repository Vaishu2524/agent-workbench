import os
os.environ.setdefault("WORKBENCH_NO_APP", "1")  # tests build their own app

import sqlite3
from pathlib import Path

import pytest

from workbench.build_db import SCHEMA
from workbench.tools import build_tools

DOCS = Path(__file__).resolve().parents[1] / "docs"


@pytest.fixture()
def db(tmp_path) -> Path:
    """A tiny store: 3 invoices, one cancelled."""
    path = tmp_path / "store.db"
    con = sqlite3.connect(path)
    con.executescript(SCHEMA)
    con.executemany("INSERT INTO products VALUES (?, ?)", [("10001", "MUG"), ("10002", "CUP")])
    con.executemany("INSERT INTO orders VALUES (?, ?, ?, ?, ?)", [
        ("1", "A", "United Kingdom", "2011-01-05 10:00", 0),
        ("2", "B", "France", "2011-02-07 11:00", 0),
        ("C3", "A", "United Kingdom", "2011-02-08 09:00", 1)])
    con.executemany("INSERT INTO order_lines VALUES (?, ?, ?, ?)", [
        ("1", "10001", 10, 2.5), ("1", "10002", 4, 1.25), ("2", "10001", 6, 2.5), ("C3", "10001", -2, 2.5)])
    con.commit()
    con.close()
    return path


@pytest.fixture()
def tools(db):
    return build_tools(db, DOCS)
