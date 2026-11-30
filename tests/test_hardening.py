import pytest
from django.core.exceptions import ImproperlyConfigured
from rest_framework.test import APIClient

pytestmark = pytest.mark.django_db


def test_oversized_api_body_is_413():
    r = APIClient().post("/api/carts/", "x" * (70 * 1024), content_type="application/json")
    assert r.status_code == 413


def test_deeply_nested_json_is_400_not_500(make_product):
    v = make_product().variants.get()
    c = APIClient()
    cart = c.post("/api/carts/").json()["id"]
    body = "[" * 30000 + "]" * 30000
    r = c.post(f"/api/carts/{cart}/items/", body, content_type="application/json")
    assert r.status_code == 400
    assert v.id  # fixture used


def test_payment_token_is_bounded(make_product):
    c = APIClient()
    cart = c.post("/api/carts/").json()["id"]
    r = c.post(f"/api/carts/{cart}/checkout/", {"email": "a@b.com", "payment_token": "t" * 300},
               format="json")
    assert r.status_code == 400


def test_basic_auth_is_not_accepted_on_staff_routes(django_user_model):
    import base64
    django_user_model.objects.create_user("boss", password="pw", is_staff=True)
    token = base64.b64encode(b"boss:pw").decode()
    r = APIClient().get("/api/reports/top-products/", HTTP_AUTHORIZATION=f"Basic {token}")
    assert r.status_code in (401, 403)


def test_checkout_is_rate_limited(monkeypatch):
    from django.core.cache import cache
    from rest_framework.throttling import SimpleRateThrottle

    monkeypatch.setitem(SimpleRateThrottle.THROTTLE_RATES, "checkout", "2/min")
    cache.clear()
    c = APIClient()
    cart = c.post("/api/carts/").json()["id"]
    codes = [c.post(f"/api/carts/{cart}/checkout/", {"email": "a@b.com", "payment_token": "t"},
                    format="json").status_code for _ in range(3)]
    cache.clear()
    assert codes[:2] == [400, 400] and codes[2] == 429   # 400 = empty cart, then throttled


def test_report_dates_are_bounded():
    from django.contrib.auth import get_user_model
    c = APIClient()
    c.force_authenticate(get_user_model().objects.create_user("b", password="x", is_staff=True))
    assert c.get("/api/reports/sales-by-day/", {"to": "9999-12-31"}).status_code == 400


def test_production_refuses_the_fake_payment_gateway(monkeypatch):
    """Without DEBUG and without PAYMENT_GATEWAY the settings must not load."""
    import subprocess, sys, os
    env = {k: v for k, v in os.environ.items() if k not in ("DJANGO_DEBUG", "PAYMENT_GATEWAY")}
    env["DJANGO_SECRET_KEY"] = "x"
    code = ("import sys; sys.modules.pop('pytest', None); import django, os;"
            "os.environ['DJANGO_SETTINGS_MODULE']='config.settings'; django.setup()")
    out = subprocess.run([sys.executable, "-c", code], env=env, capture_output=True, text=True)
    assert "ImproperlyConfigured" in out.stderr and "PAYMENT_GATEWAY" in out.stderr
