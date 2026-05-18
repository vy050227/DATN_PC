from decimal import Decimal, InvalidOperation
from pathlib import Path

import pandas as pd
from django.core.management.base import BaseCommand, CommandError

from store.models import Category, Product, ProductImage


class Command(BaseCommand):
    help = "Import products from an Excel (.xlsx) file"

    REQUIRED_COLUMNS = {"name_products", "price"}
    OPTIONAL_COLUMNS = {
        "id_products",
        "brand",
        "stock",
        "description",
        "warranty_months",
        "status",
        "id_categories",
        "category_name",
        "image_url",
        "image_main_url",
        "image_urls",
        "replace_images",
    }
    ALLOWED_STATUS = {"Đang kinh doanh", "Ngừng kinh doanh"}

    def add_arguments(self, parser):
        parser.add_argument(
            "--file",
            dest="file_path",
            default=None,
            help="Path to .xlsx file (defaults to products.xlsx in the current directory)",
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
        return Path.cwd() / "products.xlsx"

    def _create_template(self, target_path: Path):
        df = pd.DataFrame(
            [
                {
                    "id_products": "",
                    "name_products": "Ví dụ: Laptop Gaming A",
                    "brand": "Ví dụ: ASUS",
                    "price": 25000000,
                    "stock": 10,
                    "description": "Mô tả sản phẩm",
                    "warranty_months": 24,
                    "status": "Đang kinh doanh",
                    "id_categories": "",
                    "category_name": "Laptop",
                    "image_main_url": "https://example.com/images/laptop-a-main.jpg",
                    "image_urls": "https://example.com/images/laptop-a-1.jpg|https://example.com/images/laptop-a-2.jpg",
                    "replace_images": "1",
                }
            ],
            columns=[
                "id_products",
                "name_products",
                "brand",
                "price",
                "stock",
                "description",
                "warranty_months",
                "status",
                "id_categories",
                "category_name",
                "image_main_url",
                "image_urls",
                "replace_images",
            ],
        )
        with pd.ExcelWriter(target_path, engine="openpyxl") as writer:
            df.to_excel(writer, index=False, sheet_name="products")

    def _is_truthy(self, value):
        if pd.isna(value):
            return False
        return str(value).strip().lower() in {"1", "true", "yes", "y", "on"}

    def _split_image_urls(self, raw_value):
        if pd.isna(raw_value) or raw_value is None:
            return []

        raw_text = str(raw_value).strip()
        if not raw_text:
            return []

        parts = pd.Series([raw_text]).str.split(r"[\n,;|]+", regex=True).explode().tolist()
        cleaned = []
        for item in parts:
            value = str(item or "").strip()
            if value and value not in cleaned:
                cleaned.append(value)
        return cleaned

    def _sync_product_images(self, product, row):
        main_image_url = str(row.get("image_main_url") or row.get("image_url") or "").strip()
        extra_urls = self._split_image_urls(row.get("image_urls"))

        urls = []
        if main_image_url:
            urls.append(main_image_url)
        for url in extra_urls:
            if url not in urls:
                urls.append(url)

        if not urls:
            return 0, 0

        if self._is_truthy(row.get("replace_images")):
            ProductImage.objects.filter(id_products=product).delete()

        existing_qs = ProductImage.objects.filter(id_products=product)
        current_main = existing_qs.filter(is_main=True).first()

        created_count = 0
        skipped_count = 0
        created_images = []

        for index, url in enumerate(urls):
            image, created = ProductImage.objects.get_or_create(
                id_products=product,
                image_url=url,
                defaults={
                    "sort_order": index,
                    "is_main": False,
                },
            )
            if created:
                created_count += 1
                created_images.append(image)
            else:
                skipped_count += 1

        if main_image_url:
            existing_qs.filter(is_main=True).exclude(image_url=main_image_url).update(is_main=False)
            ProductImage.objects.filter(id_products=product, image_url=main_image_url).update(is_main=True)
        elif not current_main and created_images:
            ProductImage.objects.filter(id_products=product, image_url=created_images[0].image_url).update(is_main=True)

        return created_count, skipped_count

    def _clean_int(self, value, field_name, allow_blank=True):
        if pd.isna(value) or value == "":
            return None if allow_blank else 0
        try:
            return int(float(value))
        except (TypeError, ValueError):
            raise CommandError(f"Field '{field_name}' must be an integer value.")

    def _clean_decimal(self, value, field_name):
        if pd.isna(value) or value == "":
            raise CommandError(f"Field '{field_name}' is required and must be a number.")
        try:
            return Decimal(str(value)).quantize(Decimal("0.01"))
        except (InvalidOperation, ValueError, TypeError):
            raise CommandError(f"Field '{field_name}' must be a valid number.")

    def _resolve_category(self, row, line_number):
        category_id = row.get("id_categories")
        category_name = row.get("category_name")

        if pd.notna(category_id) and str(category_id).strip() != "":
            try:
                return Category.objects.get(id_categories=int(float(category_id)))
            except (Category.DoesNotExist, ValueError, TypeError):
                raise CommandError(f"Line {line_number}: Category id '{category_id}' not found.")

        if pd.notna(category_name) and str(category_name).strip() != "":
            category = Category.objects.filter(name_categories__iexact=str(category_name).strip()).first()
            if not category:
                raise CommandError(f"Line {line_number}: Category name '{category_name}' not found.")
            return category

        return None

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

        if df.empty:
            raise CommandError("Excel file is empty.")

        columns = set(df.columns.astype(str).str.strip())
        missing_columns = self.REQUIRED_COLUMNS - columns
        if missing_columns:
            raise CommandError(
                "Excel must contain these required columns: "
                + ", ".join(sorted(self.REQUIRED_COLUMNS))
            )

        created_count = 0
        updated_count = 0
        skipped_count = 0
        error_count = 0
        image_created_count = 0
        image_skipped_count = 0

        for index, row in df.iterrows():
            line_number = index + 2  # header is line 1

            try:
                name_products = str(row.get("name_products") or "").strip()
                if not name_products:
                    raise CommandError(f"Line {line_number}: 'name_products' is required.")

                price = self._clean_decimal(row.get("price"), "price")
                brand = str(row.get("brand") or "").strip() or None
                stock = self._clean_int(row.get("stock"), "stock")
                description = str(row.get("description") or "").strip() or None
                warranty_months = self._clean_int(row.get("warranty_months"), "warranty_months")
                status = str(row.get("status") or "Đang kinh doanh").strip() or "Đang kinh doanh"
                if status not in self.ALLOWED_STATUS:
                    raise CommandError(
                        f"Line {line_number}: 'status' must be one of {sorted(self.ALLOWED_STATUS)}."
                    )

                category = self._resolve_category(row, line_number)

                raw_id = row.get("id_products")
                product = None
                if pd.notna(raw_id) and str(raw_id).strip() != "":
                    try:
                        product = Product.objects.filter(id_products=int(float(raw_id))).first()
                    except (TypeError, ValueError):
                        raise CommandError(f"Line {line_number}: 'id_products' must be a valid integer.")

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
                    img_created, img_skipped = self._sync_product_images(product, row)
                    image_created_count += img_created
                    image_skipped_count += img_skipped
                    updated_count += 1
                    self.stdout.write(self.style.SUCCESS(f"Line {line_number}: updated product #{product.id_products} - {product.name_products}"))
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
                    img_created, img_skipped = self._sync_product_images(product, row)
                    image_created_count += img_created
                    image_skipped_count += img_skipped
                    created_count += 1
                    self.stdout.write(self.style.SUCCESS(f"Line {line_number}: created product #{product.id_products} - {product.name_products}"))

            except CommandError as exc:
                error_count += 1
                self.stdout.write(self.style.ERROR(str(exc)))
            except Exception as exc:
                error_count += 1
                self.stdout.write(self.style.ERROR(f"Line {line_number}: unexpected error: {exc}"))

        self.stdout.write(
            self.style.SUCCESS(
                "Import finished. "
                f"Created={created_count}, Updated={updated_count}, Skipped={skipped_count}, Errors={error_count}, "
                f"ImageCreated={image_created_count}, ImageSkipped={image_skipped_count}"
            )
        )
