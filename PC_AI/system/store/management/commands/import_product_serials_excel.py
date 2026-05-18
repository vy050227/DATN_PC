from pathlib import Path

import pandas as pd
from django.core.management.base import BaseCommand, CommandError

from store.utils.product_serial_excel_import import import_product_serials_from_dataframe


class Command(BaseCommand):
    help = "Import product serials from an Excel (.xlsx) file"

    def add_arguments(self, parser):
        parser.add_argument(
            "--file",
            dest="file_path",
            default=None,
            help="Path to .xlsx file (defaults to product_serials.xlsx in the current directory)",
        )
        parser.add_argument(
            "--sheet",
            dest="sheet_name",
            default=0,
            help="Excel sheet name or index (default: first sheet)",
        )
        parser.add_argument(
            "--template",
            action="store_true",
            help="Create a sample Excel template and exit",
        )

    def _resolve_excel_path(self, user_path):
        if user_path:
            path = Path(user_path)
            if not path.is_absolute():
                path = Path.cwd() / path
            return path
        return Path.cwd() / "product_serials.xlsx"

    def _create_template(self, target_path: Path):
        df = pd.DataFrame(
            [
                {
                    "serial_number": "SN-001",
                    "id_products": "",
                    "product_name": "Laptop Gaming A",
                    "status_serial": "available",
                    "imported_at": "",
                    "sold_at": "",
                    "warranty_expired_date": "",
                }
            ],
            columns=[
                "serial_number",
                "id_products",
                "product_name",
                "status_serial",
                "imported_at",
                "sold_at",
                "warranty_expired_date",
            ],
        )
        with pd.ExcelWriter(target_path, engine="openpyxl") as writer:
            df.to_excel(writer, index=False, sheet_name="serials")

    def handle(self, *args, **options):
        excel_path = self._resolve_excel_path(options["file_path"])

        if options["template"]:
            self._create_template(excel_path)
            self.stdout.write(self.style.SUCCESS(f"Template created at: {excel_path}"))
            return

        if not excel_path.exists():
            raise CommandError(f"Excel file not found: {excel_path}")

        try:
            df = pd.read_excel(excel_path, sheet_name=options["sheet_name"])
        except Exception as exc:
            raise CommandError(f"Cannot read Excel file: {exc}")

        try:
            stats = import_product_serials_from_dataframe(df)
        except Exception as exc:
            raise CommandError(str(exc))

        row_messages = []
        for row in stats.get("rows", []):
            if row.get("action") == "error":
                row_messages.append(f"Dòng {row['line']}: {row.get('message', 'Lỗi không xác định')}")

        message = (
            f"Import hoàn tất. Tạo mới: {stats.get('created', 0)}, "
            f"Cập nhật: {stats.get('updated', 0)}, Lỗi: {stats.get('errors', 0)}."
        )
        if row_messages:
            message += " " + " | ".join(row_messages[:10])

        self.stdout.write(self.style.SUCCESS(message))
