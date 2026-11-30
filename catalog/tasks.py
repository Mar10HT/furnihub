from pathlib import Path

from celery import shared_task
from django.conf import settings

from .importer import import_file
from .models import Vendor


def resolve_import_path(path):
    """Only files below settings.IMPORT_DIR can be imported by a worker."""
    candidate = Path(path)
    if not candidate.is_absolute():
        candidate = settings.IMPORT_DIR / candidate
    candidate = candidate.resolve()  # follows symlinks, so a link can't escape
    if not candidate.is_relative_to(settings.IMPORT_DIR):
        raise ValueError(f"{path} is outside the import directory")
    if not candidate.is_file():
        raise FileNotFoundError(candidate)
    return candidate


@shared_task(soft_time_limit=3600)
def import_vendor_file(vendor_id, path, file_format=None, batch_size=None):
    """Run an import in a worker. Safe to retry: the importer is idempotent."""
    vendor = Vendor.objects.get(pk=vendor_id)
    kwargs = {"batch_size": batch_size} if batch_size else {}
    r = import_file(vendor, resolve_import_path(path), file_format=file_format, **kwargs)
    return {
        "rows": r.rows, "skipped": r.skipped, "duplicates": r.duplicates,
        "products": [r.products_created, r.products_updated],
        "variants": [r.variants_created, r.variants_updated],
        "errors": r.errors,
    }
