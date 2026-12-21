"""SQLite DB automation test suite (CRUD, JOIN/aggregation, and constraint tests)."""

import json
import sqlite3

import pytest

def log_tc(tc_id: str, expected: str, actual: str):
    """Log test case validation step to console."""
    print(f"[TC] {tc_id} | Expected: {expected} | Actual: {actual}")


def _init_db() -> sqlite3.Connection:
    """Create an in-memory SQLite database with sample schema and seed data."""
    conn = sqlite3.connect(":memory:")
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute(
        """
        CREATE TABLE products (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            sku TEXT UNIQUE NOT NULL,
            title TEXT NOT NULL,
            price REAL NOT NULL CHECK(price > 0),
            stock INTEGER NOT NULL DEFAULT 0
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE orders (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            product_id INTEGER NOT NULL REFERENCES products(id),
            qty INTEGER NOT NULL CHECK(qty > 0)
        )
        """
    )
    conn.execute(
        "INSERT INTO products (sku, title, price, stock) VALUES (?, ?, ?, ?)",
        ("SKU-001", "Starter Pack", 50.0, 100),
    )
    conn.commit()
    return conn


def test_db_insert_and_select():
    """DUMMY-DB-001: Insert new row and verify via SELECT."""
    conn = _init_db()
    conn.execute(
        "INSERT INTO products (sku, title, price, stock) VALUES (?, ?, ?, ?)",
        ("SKU-002", "Data Booster", 25.5, 40),
    )
    conn.commit()

    row = conn.execute(
        "SELECT sku, title, price, stock FROM products WHERE sku = ?", ("SKU-002",)
    ).fetchone()
    conn.close()

    assert row == ("SKU-002", "Data Booster", 25.5, 40)
    log_tc(
        "DUMMY-DB-001",
        "INSERT & SELECT data produk di SQLite",
        json.dumps({"sku": row[0], "title": row[1], "price": row[2], "stock": row[3]}, indent=2),
    )


def test_db_update_and_verify():
    """DUMMY-DB-002: Update existing row and verify updated values."""
    conn = _init_db()
    conn.execute("UPDATE products SET price = ?, stock = ? WHERE sku = ?", (75.0, 80, "SKU-001"))
    conn.commit()

    row = conn.execute("SELECT price, stock FROM products WHERE sku = ?", ("SKU-001",)).fetchone()
    conn.close()

    assert row == (75.0, 80)
    log_tc(
        "DUMMY-DB-002",
        "UPDATE price & stock lalu verifikasi di SQLite",
        json.dumps({"sku": "SKU-001", "price": row[0], "stock": row[1]}, indent=2),
    )


def test_db_delete_and_verify():
    """DUMMY-DB-003: Delete row and verify it no longer exists."""
    conn = _init_db()
    conn.execute("DELETE FROM products WHERE sku = ?", ("SKU-001",))
    conn.commit()

    row = conn.execute("SELECT * FROM products WHERE sku = ?", ("SKU-001",)).fetchone()
    conn.close()

    assert row is None
    log_tc("DUMMY-DB-003", "DELETE row & verifikasi data terhapus", json.dumps({"deleted_sku": "SKU-001", "exists": False}, indent=2))


def test_db_join_and_aggregation():
    """DUMMY-DB-004: JOIN products & orders with SUM aggregation."""
    conn = _init_db()
    conn.execute("INSERT INTO orders (product_id, qty) VALUES (1, 2), (1, 3)")
    conn.commit()

    row = conn.execute(
        """
        SELECT p.title, SUM(o.qty) AS total_qty, SUM(o.qty * p.price) AS total_amount
        FROM orders o
        JOIN products p ON p.id = o.product_id
        WHERE p.id = 1
        GROUP BY p.id
        """
    ).fetchone()
    conn.close()

    assert row == ("Starter Pack", 5, 250.0)
    log_tc(
        "DUMMY-DB-004",
        "JOIN orders & products + agregasi SUM",
        json.dumps({"title": row[0], "total_qty": row[1], "total_amount": row[2]}, indent=2),
    )


def test_db_unique_constraint_negative():
    """DUMMY-DB-005: Negative test for duplicate UNIQUE sku."""
    conn = _init_db()
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(
            "INSERT INTO products (sku, title, price, stock) VALUES (?, ?, ?, ?)",
            ("SKU-001", "Duplicate SKU", 10.0, 5),
        )
    conn.close()
    log_tc("DUMMY-DB-005", "IntegrityError saat insert duplicate SKU", json.dumps({"sku": "SKU-001", "error": "IntegrityError"}, indent=2))


def test_db_e2e_all_queries():
    """DUMMY-DB-006: E2E semua query (INSERT, SELECT, UPDATE, JOIN+SUM, DELETE, Constraint) dalam 1 skenario."""
    conn = _init_db()

    # 1. INSERT & SELECT
    conn.execute(
        "INSERT INTO products (sku, title, price, stock) VALUES (?, ?, ?, ?)",
        ("SKU-E2E", "E2E Pack", 40.0, 20),
    )
    conn.commit()
    inserted = conn.execute("SELECT id, title, price, stock FROM products WHERE sku = ?", ("SKU-E2E",)).fetchone()
    assert inserted is not None and inserted[1:] == ("E2E Pack", 40.0, 20)
    prod_id = inserted[0]

    # 2. UPDATE & SELECT
    conn.execute("UPDATE products SET price = ?, stock = ? WHERE id = ?", (60.0, 15, prod_id))
    conn.commit()
    updated = conn.execute("SELECT price, stock FROM products WHERE id = ?", (prod_id,)).fetchone()
    assert updated == (60.0, 15)

    # 3. JOIN & SUM Aggregation
    conn.execute("INSERT INTO orders (product_id, qty) VALUES (?, 2), (?, 3)", (prod_id, prod_id))
    conn.commit()
    agg = conn.execute(
        """
        SELECT SUM(o.qty), SUM(o.qty * p.price)
        FROM orders o JOIN products p ON p.id = o.product_id
        WHERE p.id = ?
        """,
        (prod_id,),
    ).fetchone()
    assert agg == (5, 300.0)

    # 4. DELETE orders & product, lalu verifikasi terhapus
    conn.execute("DELETE FROM orders WHERE product_id = ?", (prod_id,))
    conn.execute("DELETE FROM products WHERE id = ?", (prod_id,))
    conn.commit()
    deleted = conn.execute("SELECT * FROM products WHERE id = ?", (prod_id,)).fetchone()
    assert deleted is None

    # 5. Constraint check (duplicate SKU-001)
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(
            "INSERT INTO products (sku, title, price, stock) VALUES (?, ?, ?, ?)",
            ("SKU-001", "Duplicate", 10.0, 1),
        )
    conn.close()

    log_tc(
        "DUMMY-DB-006",
        "E2E semua query SQL (INSERT, SELECT, UPDATE, JOIN+SUM, DELETE, Constraint) berhasil",
        json.dumps(
            {
                "inserted": {"id": prod_id, "title": "E2E Pack", "price": 40.0},
                "updated": {"price": updated[0], "stock": updated[1]},
                "join_sum": {"total_qty": agg[0], "total_amount": agg[1]},
                "deleted": True,
                "constraint_error": "IntegrityError",
            },
            indent=2,
        ),
    )
