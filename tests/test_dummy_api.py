"""API automation test suite for DummyJSON (https://dummyjson.com)."""
import json
from typing import Optional

from tests import tcdata
from tests.api_helpers import api_call
def log_tc(tc_id: str, expected: str, actual: str):
    """Log test case validation step to console."""
    print(f"[TC] {tc_id} | Expected: {expected} | Actual: {actual}")


def api_request(path: str, method: str = "GET", payload: Optional[dict] = None, extra_headers: Optional[dict] = None):
    base_url = tcdata.get("base_url", "https://dummyjson.com").rstrip("/")
    return api_call(f"{base_url}{path}", method=method, payload=payload, headers=extra_headers)


def _assert_product_schema(product: dict):
    """Validate full product schema and value constraints."""
    assert isinstance(product.get("id"), int) and product["id"] > 0
    for str_field in ("title", "description", "category", "sku", "availabilityStatus"):
        val = product.get(str_field)
        assert isinstance(val, str) and len(val.strip()) > 0, f"Invalid {str_field}: {val!r}"

    assert isinstance(product.get("price"), (int, float)) and product["price"] > 0
    assert isinstance(product.get("discountPercentage"), (int, float)) and product["discountPercentage"] >= 0
    assert isinstance(product.get("rating"), (int, float)) and 0 <= product["rating"] <= 5
    assert isinstance(product.get("stock"), int) and product["stock"] >= 0

    tags = product.get("tags")
    assert isinstance(tags, list) and all(isinstance(t, str) for t in tags)

    dims = product.get("dimensions")
    assert isinstance(dims, dict) and all(k in dims for k in ("width", "height", "depth"))

    reviews = product.get("reviews")
    assert isinstance(reviews, list)
    for rev in reviews:
        assert isinstance(rev.get("rating"), (int, float)) and 1 <= rev["rating"] <= 5
        assert isinstance(rev.get("comment"), str)
        assert isinstance(rev.get("reviewerName"), str)
        assert isinstance(rev.get("reviewerEmail"), str) and "@" in rev["reviewerEmail"]


def test_get_products_list():
    """DUMMY-API-001: Get paginated list of products."""
    limit = int(tcdata.get("limit", "5"))
    status, body = api_request(f"/products?limit={limit}")
    assert status == 200
    assert len(body["products"]) == limit
    _assert_product_schema(body["products"][0])
    log_tc(
        "DUMMY-API-001",
        "HTTP 200 & 5 produk valid sesuai schema",
        json.dumps(
            {
                "http_status": status,
                "count": len(body["products"]),
                "schema": "OK",
                "sample": {
                    "id": body["products"][0]["id"],
                    "title": body["products"][0]["title"],
                    "category": body["products"][0]["category"],
                    "price": body["products"][0]["price"],
                    "stock": body["products"][0]["stock"],
                },
            },
            indent=2,
        ),
    )


def test_get_single_product():
    """DUMMY-API-002: Get a single product by valid ID."""
    pid = int(tcdata.get("product_id", "1"))
    status, body = api_request(f"/products/{pid}")
    assert status == 200
    assert body["id"] == pid
    _assert_product_schema(body)
    log_tc(
        "DUMMY-API-002",
        "HTTP 200 & detail produk id=1 valid sesuai schema",
        json.dumps(body, indent=2),
    )


def test_get_product_not_found():
    """DUMMY-API-003: Negative test for non-existent product ID."""
    pid = tcdata.get("product_id", "999999")
    status, body = api_request(f"/products/{pid}")
    assert status == 404
    assert "message" in body
    log_tc("DUMMY-API-003", "HTTP 404 dengan pesan error", f"HTTP {status}, message={body['message']}")


def test_search_products():
    """DUMMY-API-004: Search products by keyword."""
    q = tcdata.get("query", "phone")
    status, body = api_request(f"/products/search?q={q}")
    assert status == 200
    assert body["total"] > 0
    assert len(body["products"]) > 0
    log_tc("DUMMY-API-004", "HTTP 200 & produk cocok kata kunci phone", f"HTTP {status}, total={body['total']}")


def test_create_product():
    """DUMMY-API-005: Create a new product via POST."""
    payload = {"title": tcdata.get("title", "MahyrAI Test Product"), "price": float(tcdata.get("price", "199"))}
    status, body = api_request("/products/add", method="POST", payload=payload)
    assert status in (200, 201)
    assert body["title"] == payload["title"]
    assert body["price"] == payload["price"]
    assert "id" in body
    log_tc("DUMMY-API-005", "HTTP 201 & produk baru terbuat", f"HTTP {status}, id={body['id']}")


def test_update_product():
    """DUMMY-API-006: Update an existing product via PUT."""
    pid = int(tcdata.get("product_id", "1"))
    payload = {"title": tcdata.get("title", "Updated MahyrAI Product")}
    status, body = api_request(f"/products/{pid}", method="PUT", payload=payload)
    assert status == 200
    assert body["id"] == pid
    assert body["title"] == payload["title"]
    log_tc("DUMMY-API-006", "HTTP 200 & title produk id=1 terupdate", f"HTTP {status}, title={body['title']}")


def test_delete_product():
    """DUMMY-API-007: Delete a product via DELETE."""
    pid = int(tcdata.get("product_id", "1"))
    status, body = api_request(f"/products/{pid}", method="DELETE")
    assert status == 200
    assert body["id"] == pid
    assert body.get("isDeleted") is True
    log_tc("DUMMY-API-007", "HTTP 200 & isDeleted=true", f"HTTP {status}, isDeleted={body.get('isDeleted')}")


def test_auth_login_valid():
    """DUMMY-API-008: Authenticate with valid credentials."""
    uname = tcdata.get("username", "emilys")
    payload = {"username": uname, "password": tcdata.get("password", "emilyspass")}
    status, body = api_request("/auth/login", method="POST", payload=payload)
    assert status == 200
    assert body.get("username") == uname
    assert "accessToken" in body or "token" in body
    log_tc("DUMMY-API-008", "HTTP 200 & accessToken diterima", f"HTTP {status}, username={body.get('username')}")


def test_auth_login_invalid():
    """DUMMY-API-009: Negative test for invalid login credentials."""
    payload = {"username": tcdata.get("username", "emilys"), "password": tcdata.get("password", "wrongpassword")}
    status, body = api_request("/auth/login", method="POST", payload=payload)
    assert status == 400
    assert "message" in body
    log_tc("DUMMY-API-009", "HTTP 400 dengan pesan invalid credentials", f"HTTP {status}, message={body['message']}")


def test_put_then_get_product():
    """DUMMY-API-010: Chaining PUT lalu GET menggunakan value dari response PUT."""
    pid = int(tcdata.get("product_id", "1"))
    put_payload = {"title": tcdata.get("title", "Carry Over Product")}
    put_status, put_body = api_request(f"/products/{pid}", method="PUT", payload=put_payload)
    assert put_status == 200
    assert put_body["title"] == put_payload["title"]

    # Ambil id dari hasil PUT untuk dipakai di GET
    product_id = put_body["id"]
    get_status, get_body = api_request(f"/products/{product_id}")
    assert get_status == 200
    assert get_body["id"] == product_id
    _assert_product_schema(get_body)
    log_tc(
        "DUMMY-API-010",
        "PUT /products/1 lalu GET /products/{id} pakai value dari response PUT",
        json.dumps(
            {
                "put_id": product_id,
                "put_title": put_body["title"],
                "get_id": get_body["id"],
                "get_title": get_body["title"],
            },
            indent=2,
        ),
    )


def test_api_and_verify_db():
    """DUMMY-API-011: Check API response lalu simpan & verifikasi di SQLite DB."""
    import sqlite3

    # 1. Check API
    status, body = api_request("/products/1")
    assert status == 200
    _assert_product_schema(body)

    # 2. Simpan ke DB & verifikasi data di DB sama dengan response API
    conn = sqlite3.connect(":memory:")
    conn.execute("CREATE TABLE products (id INTEGER PRIMARY KEY, title TEXT, price REAL, stock INTEGER)")
    conn.execute(
        "INSERT INTO products (id, title, price, stock) VALUES (?, ?, ?, ?)",
        (body["id"], body["title"], body["price"], body["stock"]),
    )
    conn.commit()

    row = conn.execute("SELECT id, title, price, stock FROM products WHERE id = ?", (body["id"],)).fetchone()
    conn.close()

    assert row is not None
    assert row[0] == body["id"]
    assert row[1] == body["title"]
    assert row[2] == body["price"]
    assert row[3] == body["stock"]

    log_tc(
        "DUMMY-API-011",
        "API GET /products/1 & data tersimpan sesuai di SQLite DB",
        json.dumps(
            {
                "api_id": body["id"],
                "db_id": row[0],
                "db_title": row[1],
                "db_price": row[2],
                "db_stock": row[3],
                "match": True,
            },
            indent=2,
        ),
    )


def test_e2e_create_get_put_get_db():
    """DUMMY-API-012: E2E Create -> DB -> GET -> PUT -> DB -> GET."""
    import sqlite3

    conn = sqlite3.connect(":memory:")
    conn.execute("CREATE TABLE products (id INTEGER PRIMARY KEY, title TEXT, price REAL)")

    # 1. CREATE (POST /products/add) & simpan ke DB
    create_payload = {"title": tcdata.get("title", "E2E Initial Product"), "price": float(tcdata.get("price", "150"))}
    c_status, c_body = api_request("/products/add", method="POST", payload=create_payload)
    assert c_status in (200, 201)
    assert c_body["title"] == create_payload["title"]

    conn.execute(
        "INSERT INTO products (id, title, price) VALUES (?, ?, ?)",
        (c_body["id"], c_body["title"], c_body["price"]),
    )
    conn.commit()
    db_created = conn.execute("SELECT id, title, price FROM products WHERE id = ?", (c_body["id"],)).fetchone()
    assert db_created == (c_body["id"], create_payload["title"], float(create_payload["price"]))

    # 2. GET (/products/1)
    g1_status, g1_body = api_request("/products/1")
    assert g1_status == 200
    _assert_product_schema(g1_body)

    # 3. PUT (/products/1) & update ke DB
    put_payload = {"title": "E2E Updated Product", "price": 250}
    p_status, p_body = api_request("/products/1", method="PUT", payload=put_payload)
    assert p_status == 200
    assert p_body["title"] == put_payload["title"]

    conn.execute(
        "INSERT OR REPLACE INTO products (id, title, price) VALUES (?, ?, ?)",
        (p_body["id"], p_body["title"], p_body["price"]),
    )
    conn.commit()
    db_updated = conn.execute("SELECT id, title, price FROM products WHERE id = ?", (p_body["id"],)).fetchone()
    assert db_updated == (p_body["id"], put_payload["title"], float(put_payload["price"]))

    # 4. GET lagi (/products/1)
    g2_status, g2_body = api_request("/products/1")
    assert g2_status == 200
    assert g2_body["id"] == db_updated[0]
    _assert_product_schema(g2_body)
    conn.close()

    log_tc(
        "DUMMY-API-012",
        "E2E Create -> DB -> GET -> PUT -> DB -> GET berhasil",
        json.dumps(
            {
                "created": {"id": db_created[0], "title": db_created[1], "price": db_created[2]},
                "get_before_put_id": g1_body["id"],
                "updated_in_db": {"id": db_updated[0], "title": db_updated[1], "price": db_updated[2]},
                "get_after_put_id": g2_body["id"],
            },
            indent=2,
        ),
    )


def test_e2e_auth_bearer_token():
    """DUMMY-API-013: E2E Create Bearer Token via /auth/login lalu pakai di /auth/me."""
    # 1. Create token via POST /auth/login
    uname = tcdata.get("username", "emilys")
    login_payload = {"username": uname, "password": tcdata.get("password", "emilyspass")}
    l_status, l_body = api_request("/auth/login", method="POST", payload=login_payload)
    assert l_status == 200
    token = l_body.get("accessToken") or l_body.get("token")
    assert isinstance(token, str) and len(token) > 10

    # 2. Pakai Bearer token di GET /auth/me
    me_status, me_body = api_request(
        "/auth/me",
        method="GET",
        extra_headers={"Authorization": f"Bearer {token}"},
    )
    assert me_status == 200
    assert me_body["username"] == uname
    assert me_body["id"] == l_body["id"]

    log_tc(
        "DUMMY-API-013",
        "Create Bearer Token (/auth/login) lalu dipakai di /auth/me",
        json.dumps(
            {
                "token_preview": token[:20] + "...",
                "me_id": me_body["id"],
                "me_username": me_body["username"],
                "me_email": me_body.get("email"),
            },
            indent=2,
        ),
    )
