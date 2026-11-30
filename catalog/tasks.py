from celery import shared_task

from .importer import import_file
from .models import Vendor


@shared_task
def import_vendor_file(vendor_id, path):
    """Run an import in a worker. Safe to retry: the importer is idempotent."""
    vendor = Vendor.objects.get(pk=vendor_id)
    r = import_file(vendor, path)
    return {
        "rows": r.rows, "skipped": r.skipped,
        "products": [r.products_created, r.products_updated],
        "variants": [r.variants_created, r.variants_updated],
    }
