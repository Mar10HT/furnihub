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
                            help="File format. Default: file extension, then the vendor's format")
        parser.add_argument("--batch-size", type=int, default=BATCH_SIZE)
        parser.add_argument("--async", dest="run_async", action="store_true",
                            help="Queue the import on Celery (file must be under IMPORT_DIR)")

    def handle(self, *args, **opts):
        path = Path(opts["file"])
        if not path.is_file():
            raise CommandError(f"File not found: {path}")
        # Format: explicit flag > file extension > vendor default. Never persisted.
        ext_format = EXT_FORMAT.get(path.suffix.lower())
        vendor, created = Vendor.objects.get_or_create(
            name=opts["vendor"], defaults={"file_format": opts["format"] or ext_format or "csv"}
        )
        fmt = opts["format"] or ext_format or vendor.file_format
        if created:
            self.stdout.write(f"Created vendor {vendor.name!r} ({vendor.file_format})")

        if opts["run_async"]:
            from catalog.tasks import import_vendor_file, resolve_import_path

            try:
                resolved = resolve_import_path(path.resolve())
            except (ValueError, FileNotFoundError) as exc:
                raise CommandError(f"--async needs a file under IMPORT_DIR: {exc}")
            job = import_vendor_file.delay(vendor.id, str(resolved), fmt, opts["batch_size"])
            self.stdout.write(self.style.SUCCESS(f"Queued import task {job.id}"))
            return

        started = time.perf_counter()
        try:
            r = import_file(vendor, path, batch_size=opts["batch_size"], file_format=fmt)
        except UnicodeDecodeError as exc:
            raise CommandError(f"{path} is not valid UTF-8 ({exc.reason}); re-save it as UTF-8")
        except ValueError as exc:  # bad JSON / csv.Error
            raise CommandError(f"Could not read {path}: {exc}")
        elapsed = time.perf_counter() - started

        self.stdout.write(self.style.SUCCESS(
            f"{r.rows} rows in {elapsed:.1f}s | products: +{r.products_created} "
            f"~{r.products_updated} | variants: +{r.variants_created} ~{r.variants_updated} "
            f"| skipped: {r.skipped} | duplicate variant rows: {r.duplicates}"
        ))
        for err in r.errors:
            self.stderr.write(f"  {err}")
        if r.skipped > len(r.errors):
            self.stderr.write(f"  ... and {r.skipped - len(r.errors)} more")
        if r.rows and r.skipped == r.rows:
            raise CommandError("Every row was skipped; check the file format and columns")
