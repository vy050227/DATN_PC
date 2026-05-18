from decimal import Decimal, InvalidOperation

import pandas as pd
from django.db import transaction

from store.models import Category, Product


REQUIRED_COLUMNS = {"name_products", "price"}
ALLOWED_STATUS = {"Đang kinh doanh", "Ngừng kinh doanh"}


def _clean_int(value, field_name):
    if pd.isna(value) or value == "":
        return None
    try:
        return int(float(value))
    except (TypeError, ValueError):
        raise ValueError(f"Field '{field_name}' must be an integer value.")


def _clean_decimal(value, field_name):
    if pd.isna(value) or value == "":
        raise ValueError(f"Field '{field_name}' is required and must be a number.")
    try:
        return Decimal(str(value)).quantize(Decimal("0.01"))
    except (InvalidOperation, ValueError, TypeError):
        raise ValueError(f"Field '{field_name}' must be a valid number.")


def _resolve_category(row, line_number):
    category_id = row.get("id_categories")
    category_name = row.get("category_name")

    if pd.notna(category_id) and str(category_id).strip() != "":
        try:
            return Category.objects.get(id_categories=int(float(category_id)))
        except (Category.DoesNotExist, ValueError, TypeError):
            raise ValueError(f"Line {line_number}: Category id '{category_id}' not found.")

    if pd.notna(category_name) and str(category_name).strip() != "":
        category = Category.objects.filter(name_categories__iexact=str(category_name).strip()).first()
        if not category:
            raise ValueError(f"Line {line_number}: Category name '{category_name}' not found.")
        return category

    return None


@transaction.atomic
def import_products_from_dataframe(df):
    if df is None or df.empty:
        raise ValueError("Excel file is empty.")

    columns = {str(col).strip() for col in df.columns}
    missing_columns = REQUIRED_COLUMNS - columns
    if missing_columns:
        raise ValueError("Excel must contain these required columns: name_products, price")

    stats = {
        "created": 0,
        "updated": 0,
        "errors": 0,
        "rows": [],
    }

    for index, row in df.iterrows():
        line_number = index + 2
        try:
            name_products = str(row.get("name_products") or "").strip()
            if not name_products:
                raise ValueError(f"Line {line_number}: 'name_products' is required.")

            price = _clean_decimal(row.get("price"), "price")
            brand = str(row.get("brand") or "").strip() or None
            stock = _clean_int(row.get("stock"), "stock")
            description = str(row.get("description") or "").strip() or None
            warranty_months = _clean_int(row.get("warranty_months"), "warranty_months")
            status = str(row.get("status") or "Đang kinh doanh").strip() or "Đang kinh doanh"
            if status not in ALLOWED_STATUS:
                raise ValueError(
                    f"Line {line_number}: 'status' must be one of {sorted(ALLOWED_STATUS)}."
                )

            category = _resolve_category(row, line_number)

            raw_id = row.get("id_products")
            product = None
            if pd.notna(raw_id) and str(raw_id).strip() != "":
                try:
                    product = Product.objects.filter(id_products=int(float(raw_id))).first()
                except (TypeError, ValueError):
                    raise ValueError(f"Line {line_number}: 'id_products' must be a valid integer.")

            if product:
                product.name_products = name_products
                product.brand = brand
                product.price = price
                product.stock = stock
                product.description = description
                product.warranty_months = warranty_months
                product.status = status
                product.id_categories = category
                product.save()
                stats["updated"] += 1
                stats["rows"].append({"line": line_number, "action": "updated", "product_id": product.id_products, "name": product.name_products})
            else:
                product = Product.objects.create(
                    name_products=name_products,
                    brand=brand,
                    price=price,
                    stock=stock,
                    description=description,
                    warranty_months=warranty_months,
                    status=status,
                    id_categories=category,
                )
                stats["created"] += 1
                stats["rows"].append({"line": line_number, "action": "created", "product_id": product.id_products, "name": product.name_products})
        except Exception as exc:
            stats["errors"] += 1
            stats["rows"].append({"line": line_number, "action": "error", "message": str(exc)})

    return stats
