import pytest

from catalog.models import Product, Variant, Vendor


@pytest.fixture
def vendor(db):
    return Vendor.objects.create(name="Maderas del Sur", file_format="csv")


@pytest.fixture
def make_product(vendor):
    def _make(sku="SOFA-1", name="Sofa Oslo", category="sofas", prices=(100,), stock=5, **kw):
        kw.setdefault("vendor", vendor)
        product = Product.objects.create(sku=sku, name=name, category=category, **kw)
        for i, price in enumerate(prices):
            Variant.objects.create(
                product=product, sku=f"{sku}-V{i}", color=f"c{i}", price=price, stock=stock
            )
        return product

    return _make
