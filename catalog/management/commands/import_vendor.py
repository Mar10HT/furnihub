import time
from pathlib import Path

from django.core.management.base import BaseCommand, CommandError

from catalog.importer import BATCH_SIZE, import_file
from catalog.models import Vendor

EXT_FORMAT = {".csv": "csv", ".tsv": "tsv", ".json": "json"}


class Command(BaseCommand):
    help = "Import (upsert) a vendor catalog file. Safe to run repeatedly."

    def add_arguments(self, parser):
        parser.add_argument("file", help="Path to the vendor file (csv, tsv or json)")
        parser.add_argument("--vendor", required=True, help="Vendor name (created if missing)")
        parser.add_argument("--format", choices=["csv", "tsv", "json"],
                            help="File format; defaults to the vendor's, or the file extension")
        parser.add_argument("--batch-size", type=int, default=BATCH_SIZE)
        parser.add_argument("--async", dest="run_async", action="store_true",
                            help="Queue the import on Celery instead of running it here")

    def handle(self, *args, **opts):
        path = Path(opts["file"])
        if not path.is_file():
            raise CommandError(f"File not found: {path}")
        fmt = opts["format"] or EXT_FORMAT.get(path.suffix.lower())
        vendor, created = Vendor.objects.get_or_create(
            name=opts["vendor"], defaults={"file_format": fmt or "csv"}
        )
        if opts["format"] and vendor.file_format != opts["format"]:
            vendor.file_format = opts["format"]
            vendor.save(update_fields=["file_format"])
        if created:
            self.stdout.write(f"Created vendor {vendor.name!r} ({vendor.file_format})")

        if opts["run_async"]:
            from catalog.tasks import import_vendor_file

            job = import_vendor_file.delay(vendor.id, str(path.resolve()))
            self.stdout.write(self.style.SUCCESS(f"Queued import task {job.id}"))
            return

        started = time.perf_counter()
        r = import_file(vendor, path, batch_size=opts["batch_size"])
        elapsed = time.perf_counter() - started

        self.stdout.write(self.style.SUCCESS(
            f"{r.rows} rows in {elapsed:.1f}s | products: +{r.products_created} "
            f"~{r.products_updated} | variants: +{r.variants_created} ~{r.variants_updated} "
            f"| skipped: {r.skipped}"
        ))
        for err in r.errors:
            self.stderr.write(f"  {err}")
        if r.skipped > len(r.errors):
            self.stderr.write(f"  ... and {r.skipped - len(r.errors)} more")
