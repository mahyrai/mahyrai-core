"""Unit tests for docs/NAMING_CONVENTION.md module normalization."""
from __future__ import annotations

from db import normalize_module_name


def test_normalize_module_name():
    assert normalize_module_name("Web Donor RSCM") == "Web Donor RSCM"
    assert normalize_module_name("Web SauceDemo") == "Web SauceDemo"
    assert normalize_module_name("dummy_api_web") == "Web Dummy API"
    assert normalize_module_name("dummy_db_web") == "Web Dummy DB"
    assert normalize_module_name("donor_rscm_web") == "Web Donor RSCM"
    assert normalize_module_name("payment_gateway_api") == "API Payment Gateway"
    assert normalize_module_name("klikindomaret_mobile") == "Mobile Klikindomaret"
    assert normalize_module_name("") == "General"
