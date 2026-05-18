from datetime import datetime
from decimal import Decimal, InvalidOperation

import pandas as pd
from django.db import transaction
from django.utils import timezone

from store.models import Product, ProductSerial


REQUIRED_COLUMNS = {"serial_number", "id_products"}
ALLOWED_STATUS = {"available", "sold", "warranty", "returned"}


def _clean_int(value, field_name):
    if pd.isna(value) or value == "":
        return None
    try:
        return int(float(value))
    except (TypeError, ValueError):
        raise ValueError(f"Field '{field_name}' must be an integer value.")


def _clean_datetime(value, field_name):
    if pd.isna(value) or value == "":
        return None
    if isinstance(value, datetime):
        return value
    if hasattr(value, "to_pydatetime"):
        return value.to_pydatetime()
    try:
        parsed = pd.to_datetime(value)
        if pd.isna(parsed):
            return None
        return parsed.to_pydatetime()
    except Exception:
        raise ValueError(f"Field '{field_name}' must be a valid date/time value.")


def _resolve_product(row, line_number):
    raw_id = row.get("id_products")
    raw_name = row.get("product_name")

    if pd.notna(raw_id) and str(raw_id).strip() != "":
        try:
            return Product.objects.get(id_products=int(float(raw_id)))
        except (Product.DoesNotExist, TypeError, ValueError):
            raise ValueError(f"Line {line_number}: Product id '{raw_id}' not found.")

    if pd.notna(raw_name) and str(raw_name).strip() != "":
        product = Product.objects.filter(name_products__iexact=str(raw_name).strip()).first()
        if not product:
            raise ValueError(f"Line {line_number}: Product name '{raw_name}' not found.")
        return product

    raise ValueError(f"Line {line_number}: either id_products or product_name is required.")


@transaction.atomic
def import_product_serials_from_dataframe(df):
    if df is None or df.empty:
        raise ValueError("Excel file is empty.")

    columns = {str(col).strip() for col in df.columns}
    missing_columns = REQUIRED_COLUMNS - columns
    if missing_columns:
        raise ValueError("Excel must contain these required columns: serial_number, id_products")

    stats = {
        "created": 0,
        "updated": 0,
        "errors": 0,
        "rows": [],
    }

    for index, row in df.iterrows():
        line_number = index + 2
        try:
            serial_number = str(row.get("serial_number") or "").strip()
            if not serial_number:
                raise ValueError(f"Line {line_number}: 'serial_number' is required.")

            product = _resolve_product(row, line_number)
            status = str(row.get("status_serial") or "available").strip() or "available"
            if status not in ALLOWED_STATUS:
                raise ValueError(
                    f"Line {line_number}: 'status_serial' must be one of {sorted(ALLOWED_STATUS)}."
                )

            imported_at = _clean_datetime(row.get("imported_at"), "imported_at")
            sold_at = _clean_datetime(row.get("sold_at"), "sold_at")
            warranty_expired_date = _clean_datetime(row.get("warranty_expired_date"), "warranty_expired_date")

            serial = ProductSerial.objects.filter(serial_number=serial_number).first()
            if serial:
                serial.id_products = product
                serial.status_serial = status
                if imported_at is not None:
                    serial.imported_at = imported_at
                if sold_at is not None:
                    serial.sold_at = sold_at
                if warranty_expired_date is not None:
                    serial.warranty_expired_date = warranty_expired_date.date()
                serial.save()
                stats["updated"] += 1
                stats["rows"].append(
                    {
                        "line": line_number,
                        "action": "updated",
                        "serial_id": serial.id_product_serials,
                        "serial_number": serial.serial_number,
                    }
                )
            else:
                serial = ProductSerial.objects.create(
                    id_products=product,
                    serial_number=serial_number,
                    status_serial=status,
                )
                if imported_at is not None or sold_at is not None or warranty_expired_date is not None:
                    update_fields = []
                    if imported_at is not None:
                        serial.imported_at = imported_at
                        update_fields.append("imported_at")
                    if sold_at is not None:
                        serial.sold_at = sold_at
                        update_fields.append("sold_at")
                    if warranty_expired_date is not None:
                        serial.warranty_expired_date = warranty_expired_date.date()
                        update_fields.append("warranty_expired_date")
                    if update_fields:
                        serial.save(update_fields=update_fields)

                stats["created"] += 1
                stats["rows"].append(
                    {
                        "line": line_number,
                        "action": "created",
                        "serial_id": serial.id_product_serials,
                        "serial_number": serial.serial_number,
                    }
                )
        except Exception as exc:
            stats["errors"] += 1
            stats["rows"].append({"line": line_number, "action": "error", "message": str(exc)})

    return stats
