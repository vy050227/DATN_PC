import json
from django.contrib import admin, messages
from django import forms
import os
import re
from django.conf import settings
from django.core.files.storage import default_storage
from django.db.models import Count, Prefetch, Sum
from django.core.exceptions import ValidationError
from django.shortcuts import redirect
from django.urls import path, reverse
from django.utils.html import format_html, format_html_join
from django.utils.safestring import mark_safe
from django.utils.text import get_valid_filename
import pandas as pd

from .models import (
	CartItem,
	Category,
	Order,
	OrderItem,
	Product,
	ProductImage,
	ProductSerial,
	Review,
	SearchHistory,
	User,
	UserAddress,
	UserBehavior,
	Discount,
	DiscountProduct,
	DiscountCategory,
	Promotion,
	PromotionProduct,
	WebsiteSettings,
	Warranty,
)
from .serial_warranty_services import assign_serials_for_order
from .utils.product_excel_import import import_products_from_dataframe
from .utils.product_serial_excel_import import import_product_serials_from_dataframe
from .utils.email_notifications import send_order_email
admin.site.site_header = "Quản trị LTC Computer"
admin.site.site_title = "Trang quản trị LTC Computer"
admin.site.index_title = "Bảng điều khiển quản trị cửa hàng"


STATUS_LABELS = {
	"pending": "Chờ xử lý",
	"confirmed": "Đã xác nhận",
	"shipping": "Đang giao",
	"completed": "Hoàn thành",
	"cancelled": "Đã hủy",
}


STATUS_CHOICES = [(code, label) for code, label in STATUS_LABELS.items()]
BOOLEAN_STATUS_CHOICES = (
	(True, "Đang hoạt động"),
	(False, "Ngừng hoạt động"),
)


def _save_uploaded_media_file(uploaded_file, folder):
	"""Luu file upload vao MEDIA_ROOT va tra ve duong dan luu DB."""
	if not uploaded_file:
		return ""

	original_name = os.path.basename(str(uploaded_file.name or "").replace("\\", "/"))
	base_name, _ext = os.path.splitext(original_name)
	_ext = _ext.lower() or ".jpg"
	safe_name = get_valid_filename(base_name or "upload")[:80] or "upload"
	filename = f"{folder}/{safe_name}{_ext}"
	saved_name = default_storage.save(filename, uploaded_file)
	return str(saved_name or "").replace("\\", "/")


def _normalize_media_url(raw_value):
	"""Chuan hoa URL anh cu/de duong dan tu DB hien thi dung trong admin."""
	if not raw_value:
		return ""

	value = str(raw_value).strip().replace("\\", "/")
	if not value:
		return ""

	if value.startswith(("http://", "https://", "//", "data:")):
		return value

	if value.startswith("/"):
		return value

	media_url = (settings.MEDIA_URL or "/media/")
	if not media_url.endswith("/"):
		media_url = media_url + "/"

	if value.startswith(media_url):
		return value

	if value.lower().startswith("media/"):
		value = value[6:]

	return f"{media_url}{value.lstrip('/')}"


def _split_banner_values(raw_value):
	if not raw_value:
		return []
	if isinstance(raw_value, (list, tuple)):
		parts = [str(item) for item in raw_value]
	else:
		parts = re.split(r"[\n,;|]+", str(raw_value))
	cleaned = []
	for item in parts:
		value = (item or "").strip()
		if value and value not in cleaned:
			cleaned.append(value)
	return cleaned


def _parse_banner_layout(raw_value):
	default_layout = {
		"main": [],
		"side": [],
		"bottom": [],
	}

	if not raw_value:
		return default_layout

	serialized = (str(raw_value) or "").strip()
	if not serialized:
		return default_layout

	compact_match = re.findall(r"(?:^|;)([msb])=([^;]*)", serialized)
	if compact_match:
		group_map = {"m": [], "s": [], "b": []}
		for key, packed_values in compact_match:
			group_map[key] = _split_banner_values(str(packed_values).replace("|", "\n"))
		return {
			"main": group_map["m"][:3],
			"side": group_map["s"][:2],
			"bottom": group_map["b"][:3],
		}

	try:
		parsed = json.loads(serialized)
		if isinstance(parsed, dict):
			main_values = _split_banner_values(parsed.get("main", []))
			side_values = _split_banner_values(parsed.get("side", []))
			bottom_values = _split_banner_values(parsed.get("bottom", []))
			return {
				"main": main_values[:3],
				"side": side_values[:2],
				"bottom": bottom_values[:3],
			}
	except (TypeError, ValueError, json.JSONDecodeError):
		pass

	legacy_values = _split_banner_values(serialized)
	return {
		"main": legacy_values[:3],
		"side": legacy_values[3:5],
		"bottom": legacy_values[5:8],
	}


def _serialize_banner_layout(layout):
	main_urls = [str(item).strip() for item in list(layout.get("main", []) or [])[:3] if str(item).strip()]
	side_urls = [str(item).strip() for item in list(layout.get("side", []) or [])[:2] if str(item).strip()]
	bottom_urls = [str(item).strip() for item in list(layout.get("bottom", []) or [])[:3] if str(item).strip()]
	return "m={};s={};b={}".format("|".join(main_urls), "|".join(side_urls), "|".join(bottom_urls))


def _build_banner_preview_html(urls):
	if not urls:
		return "<em>Chưa có ảnh</em>"

	chunks = []
	for item in urls:
		normalized = _normalize_media_url(item)
		if not normalized:
			continue
		chunks.append(
			'<img src="{}" alt="Banner" style="width:108px;height:68px;object-fit:cover;border-radius:8px;border:1px solid #e2e8f0;background:#fff;" />'.format(normalized)
		)

	if not chunks:
		return "<em>Chưa có ảnh</em>"

	return '<div style="display:flex;gap:8px;flex-wrap:wrap;">{}</div>'.format("".join(chunks))


def format_vi_date(value):
	if not value:
		return ""
	return f"{value.day:02d}/{value.month}/{value.year}"


ALLOWED_STATUS_TRANSITIONS = {
	"pending": {"pending", "confirmed", "cancelled"},
	"confirmed": {"confirmed", "shipping", "cancelled"},
	"shipping": {"shipping", "completed", "cancelled"},
	"completed": {"completed"},
	"cancelled": {"cancelled"},
}

WARRANTY_ALLOWED_STATUS_TRANSITIONS = {
	"pending": {"pending", "in_progress", "rejected"},
	"in_progress": {"in_progress", "completed", "rejected"},
	"completed": {"completed"},
	"rejected": {"rejected"},
}


class VietnameseAdminMixin:
	"""Viet hoa nhan tren form nhap lieu trong trang quan tri."""
	field_labels = {}
	list_per_page = 15
	list_max_show_all = 150

	def formfield_for_dbfield(self, db_field, request, **kwargs):
		formfield = super().formfield_for_dbfield(db_field, request, **kwargs)
		if formfield and db_field.name in self.field_labels:
			formfield.label = self.field_labels[db_field.name]
		return formfield


class VietnameseInlineMixin:
	"""Viet hoa nhan tren form inline trong trang quan tri."""
	field_labels = {}

	def formfield_for_dbfield(self, db_field, request, **kwargs):
		formfield = super().formfield_for_dbfield(db_field, request, **kwargs)
		if formfield and db_field.name in self.field_labels:
			formfield.label = self.field_labels[db_field.name]
		return formfield


class TransitionStatusSelect(forms.Select):
	"""Hien thi day du trang thai, nhung khoa (mo di) trang thai khong duoc chon."""

	def __init__(self, *args, allowed_statuses=None, **kwargs):
		super().__init__(*args, **kwargs)
		self.allowed_statuses = set(allowed_statuses or [])

	def create_option(self, name, value, label, selected, index, subindex=None, attrs=None):
		option = super().create_option(name, value, label, selected, index, subindex=subindex, attrs=attrs)
		if self.allowed_statuses and str(value) not in self.allowed_statuses:
			option.setdefault("attrs", {})["disabled"] = "disabled"
		return option


class OrderAdminForm(forms.ModelForm):
	class Meta:
		model = Order
		fields = "__all__"

	def __init__(self, *args, **kwargs):
		super().__init__(*args, **kwargs)
		if "status_orders" in self.fields:
			allowed = set(code for code, _label in STATUS_CHOICES)
			if self.instance and self.instance.pk:
				current_status = self.instance.status_orders
				allowed = ALLOWED_STATUS_TRANSITIONS.get(current_status, {current_status})

			self.fields["status_orders"].choices = STATUS_CHOICES
			self.fields["status_orders"].widget = TransitionStatusSelect(
				choices=STATUS_CHOICES,
				allowed_statuses=allowed,
			)

	def clean_status_orders(self):
		new_status = self.cleaned_data.get("status_orders")
		if not self.instance or not self.instance.pk:
			return new_status

		current_status = self.instance.status_orders
		allowed = ALLOWED_STATUS_TRANSITIONS.get(current_status, {current_status})
		if new_status not in allowed:
			raise forms.ValidationError(
				f"Không thể chuyển trạng thái từ '{STATUS_LABELS.get(current_status, current_status)}' "
				f"sang '{STATUS_LABELS.get(new_status, new_status)}'."
			)
		return new_status


class WarrantyAdminForm(forms.ModelForm):
	class Meta:
		model = Warranty
		fields = "__all__"

	def __init__(self, *args, **kwargs):
		super().__init__(*args, **kwargs)
		status_field = self.fields.get("status_warranty")
		if status_field:
			status_field.choices = Warranty.STATUS_CHOICES
			allowed = set(code for code, _label in Warranty.STATUS_CHOICES)
			if self.instance and self.instance.pk:
				current_status = self.instance.status_warranty
				allowed = WARRANTY_ALLOWED_STATUS_TRANSITIONS.get(current_status, {current_status})
			status_field.widget = TransitionStatusSelect(
				choices=Warranty.STATUS_CHOICES,
				allowed_statuses=allowed,
			)

	def clean_status_warranty(self):
		new_status = self.cleaned_data.get("status_warranty")
		if not self.instance or not self.instance.pk:
			return new_status

		current_status = self.instance.status_warranty
		allowed = WARRANTY_ALLOWED_STATUS_TRANSITIONS.get(current_status, {current_status})
		if new_status not in allowed:
			raise forms.ValidationError(
				f"Không thể chuyển trạng thái từ '{dict(Warranty.STATUS_CHOICES).get(current_status, current_status)}' "
				f"sang '{dict(Warranty.STATUS_CHOICES).get(new_status, new_status)}'."
			)
		return new_status


class DiscountAdminForm(forms.ModelForm):
	class Meta:
		model = Discount
		fields = "__all__"

	def __init__(self, *args, **kwargs):
		super().__init__(*args, **kwargs)
		status_field = self.fields.get("status")
		if status_field:
			status_field.widget = forms.Select(choices=BOOLEAN_STATUS_CHOICES)
			status_field.label = "Trạng thái"


class PromotionAdminForm(forms.ModelForm):
	class Meta:
		model = Promotion
		fields = "__all__"

	def __init__(self, *args, **kwargs):
		super().__init__(*args, **kwargs)
		status_field = self.fields.get("status")
		if status_field:
			status_field.widget = forms.Select(choices=BOOLEAN_STATUS_CHOICES)
			status_field.label = "Trạng thái"


class MultipleFileInput(forms.ClearableFileInput):
	allow_multiple_selected = True

	def value_from_datadict(self, data, files, name):
		return files.getlist(name)


class MultipleFileField(forms.FileField):
	def clean(self, data, initial=None):
		if data in self.empty_values:
			return []

		if not isinstance(data, (list, tuple)):
			data = [data]

		cleaned_files = []
		errors = []
		for item in data:
			try:
				cleaned_files.append(super().clean(item, initial))
			except ValidationError as exc:
				errors.extend(exc.error_list)

		if errors:
			raise ValidationError(errors)

		return cleaned_files


class ProductImageInlineForm(forms.ModelForm):
	image_file = forms.ImageField(required=False, label="Chọn ảnh từ máy")

	class Meta:
		model = ProductImage
		fields = ("is_main", "sort_order")

	def __init__(self, *args, **kwargs):
		super().__init__(*args, **kwargs)
		image_file = self.fields.get("image_file")
		if image_file:
			if self.instance and self.instance.pk and self.instance.image_url:
				image_file.help_text = "Đã có ảnh. Chọn file mới nếu muốn thay ảnh hiện tại."
			else:
				image_file.help_text = "Chọn ảnh từ máy tính để thêm vào sản phẩm."

	def clean(self):
		cleaned_data = super().clean()
		if not self.instance.pk and self.has_changed() and not cleaned_data.get("image_file"):
			raise forms.ValidationError("Vui lòng chọn ảnh từ máy tính cho ảnh sản phẩm mới.")
		return cleaned_data

	def save(self, commit=True):
		instance = super().save(commit=False)
		uploaded_file = self.cleaned_data.get("image_file")
		if uploaded_file:
			instance.image_url = _save_uploaded_media_file(uploaded_file, "product_images")
		if commit:
			instance.save()
		return instance


class WebsiteSettingsAdminForm(forms.ModelForm):
	logo_file = forms.ImageField(required=False, label="Tải lên logo")
	main_banner_urls = forms.CharField(
		required=False,
		label="Banner chính (3 ảnh)",
		widget=forms.Textarea(attrs={"rows": 3}),
	)
	side_banner_urls = forms.CharField(
		required=False,
		label="Banner phụ bên trái/phải (2 ảnh)",
		widget=forms.Textarea(attrs={"rows": 2}),
	)
	bottom_banner_urls = forms.CharField(
		required=False,
		label="Banner phụ dưới (3 ảnh)",
		widget=forms.Textarea(attrs={"rows": 3}),
	)
	main_banner_files = MultipleFileField(
		required=False,
		label="Tải lên banner chính (tối đa 3 ảnh)",
		widget=MultipleFileInput(),
	)
	side_banner_files = MultipleFileField(
		required=False,
		label="Tải lên banner phụ bên (tối đa 2 ảnh)",
		widget=MultipleFileInput(),
	)
	bottom_banner_files = MultipleFileField(
		required=False,
		label="Tải lên banner phụ dưới (tối đa 3 ảnh)",
		widget=MultipleFileInput(),
	)

	class Meta:
		model = WebsiteSettings
		fields = "__all__"
		widgets = {
			"footer_about": forms.Textarea(attrs={"rows": 3}),
			"footer_address": forms.Textarea(attrs={"rows": 2}),
		}

	def __init__(self, *args, **kwargs):
		super().__init__(*args, **kwargs)
		self.fields["logo_url"].help_text = "Có thể nhập URL trực tiếp hoặc tải lên logo từ máy."
		self.fields["main_banner_urls"].help_text = "Nhập URL, cách nhau bằng xuống dòng, dấu phẩy, ; hoặc |."
		self.fields["side_banner_urls"].help_text = "Nhập URL, cách nhau bằng xuống dòng, dấu phẩy, ; hoặc |."
		self.fields["bottom_banner_urls"].help_text = "Nhập URL, cách nhau bằng xuống dòng, dấu phẩy, ; hoặc |."

		if self.instance and self.instance.pk:
			layout = _parse_banner_layout(getattr(self.instance, "banner_url", ""))
			self.fields["main_banner_urls"].initial = "\n".join(layout["main"])
			self.fields["side_banner_urls"].initial = "\n".join(layout["side"])
			self.fields["bottom_banner_urls"].initial = "\n".join(layout["bottom"])

	def save(self, commit=True):
		instance = super().save(commit=False)

		logo_file = self.cleaned_data.get("logo_file")
		if logo_file:
			instance.logo_url = _save_uploaded_media_file(logo_file, "website")

		main_text_urls = _split_banner_values(self.cleaned_data.get("main_banner_urls", ""))
		side_text_urls = _split_banner_values(self.cleaned_data.get("side_banner_urls", ""))
		bottom_text_urls = _split_banner_values(self.cleaned_data.get("bottom_banner_urls", ""))

		main_file_urls = [
			_save_uploaded_media_file(file_obj, "website/bm")
			for file_obj in (self.files.getlist("main_banner_files") if hasattr(self, "files") else [])
		]
		side_file_urls = [
			_save_uploaded_media_file(file_obj, "website/bs")
			for file_obj in (self.files.getlist("side_banner_files") if hasattr(self, "files") else [])
		]
		bottom_file_urls = [
			_save_uploaded_media_file(file_obj, "website/bb")
			for file_obj in (self.files.getlist("bottom_banner_files") if hasattr(self, "files") else [])
		]

		main_urls = [item for item in (main_file_urls + main_text_urls) if item][:3]
		side_urls = [item for item in (side_file_urls + side_text_urls) if item][:2]
		bottom_urls = [item for item in (bottom_file_urls + bottom_text_urls) if item][:3]

		instance.banner_url = _serialize_banner_layout(
			{
				"main": main_urls,
				"side": side_urls,
				"bottom": bottom_urls,
			}
		)

		if commit:
			instance.save()
		return instance


class DiscountCategoryInline(VietnameseInlineMixin, admin.TabularInline):
	"""Inline để quản lý các danh mục áp dụng chiết khấu"""
	model = DiscountCategory
	extra = 1
	fields = ("id_categories",)
	field_labels = {
		"id_categories": "Danh mục",
	}
	verbose_name = "Danh mục"
	verbose_name_plural = "Danh mục áp dụng"


class DiscountProductInline(VietnameseInlineMixin, admin.TabularInline):
	"""Inline để quản lý các sản phẩm áp dụng chiết khấu"""
	model = DiscountProduct
	extra = 1
	fields = ("id_products",)
	field_labels = {
		"id_products": "Sản phẩm",
	}
	verbose_name = "Sản phẩm"
	verbose_name_plural = "Sản phẩm áp dụng"


class PromotionProductInline(VietnameseInlineMixin, admin.TabularInline):
	"""Inline để quản lý các sản phẩm áp dụng mã giảm giá"""
	model = PromotionProduct
	extra = 1
	fields = ("id_products",)
	field_labels = {
		"id_products": "Sản phẩm",
	}
	verbose_name = "Sản phẩm"
	verbose_name_plural = "Sản phẩm áp dụng"


class ProductPromotionInline(VietnameseInlineMixin, admin.TabularInline):
	"""Inline để chọn mã giảm giá áp dụng cho sản phẩm."""
	model = PromotionProduct
	fk_name = "id_products"
	extra = 1
	fields = ("id_promotions",)
	field_labels = {
		"id_promotions": "Mã giảm giá",
	}
	verbose_name = "Mã giảm giá"
	verbose_name_plural = "Mã giảm giá áp dụng"

	def formfield_for_foreignkey(self, db_field, request, **kwargs):
		if db_field.name == "id_promotions":
			queryset = Promotion.objects.order_by("-status", "code")
			kwargs["queryset"] = queryset
			formfield = super().formfield_for_foreignkey(db_field, request, **kwargs)
			formfield.label_from_instance = lambda obj: f"{obj.code}"
			return formfield
		return super().formfield_for_foreignkey(db_field, request, **kwargs)


class ProductImageInline(VietnameseInlineMixin, admin.TabularInline):
	"""Inline để thêm/sửa ảnh cho sản phẩm."""
	model = ProductImage
	form = ProductImageInlineForm
	fk_name = "id_products"
	extra = 1
	fields = ("image_file", "image_preview", "is_main")
	readonly_fields = ("image_preview",)
	field_labels = {
		"image_file": "Chọn ảnh từ máy",
		"image_preview": "Ảnh",
		"is_main": "Ảnh chính",
	}
	verbose_name = "Ảnh sản phẩm"
	verbose_name_plural = "Ảnh sản phẩm"

	def image_preview(self, obj):
		if not obj or not obj.image_url:
			return mark_safe(
				'<div class="product-image-preview-wrap" data-product-image-preview data-original-src="" style="width:96px;height:96px;border:1px dashed #cbd5e1;border-radius:8px;display:flex;align-items:center;justify-content:center;color:#94a3b8;font-size:12px;background:#f8fafc;">Chưa có ảnh</div>'
			)
		normalized_url = _normalize_media_url(obj.image_url)
		if not normalized_url:
			return mark_safe(
				'<div class="product-image-preview-wrap" data-product-image-preview data-original-src="" style="width:96px;height:96px;border:1px dashed #cbd5e1;border-radius:8px;display:flex;align-items:center;justify-content:center;color:#94a3b8;font-size:12px;background:#f8fafc;">Chưa có ảnh</div>'
			)
		return mark_safe(
			'<div class="product-image-preview-wrap" data-product-image-preview data-original-src="{}" style="position:relative;display:inline-block;">'
			'<img src="{}" alt="Ảnh" style="width:96px;height:96px;object-fit:cover;border-radius:8px;border:1px solid #e5e7eb;background:#fff;" />'
			'</div>'.format(normalized_url, normalized_url)
		)

	image_preview.short_description = "Ảnh"


class UserAddressInline(VietnameseInlineMixin, admin.TabularInline):
	"""Inline để quản lý địa chỉ giao hàng của người dùng."""
	model = UserAddress
	fk_name = "id_users"
	extra = 1
	fields = ("address_name", "full_address", "phone_address", "is_default")
	field_labels = {
		"address_name": "Tên địa chỉ",
		"full_address": "Địa chỉ đầy đủ",
		"phone_address": "Số điện thoại",
		"is_default": "Địa chỉ mặc định",
	}
	verbose_name = "Địa chỉ"
	verbose_name_plural = "Địa chỉ giao hàng"



@admin.register(User)
class UserAdmin(VietnameseAdminMixin, admin.ModelAdmin):
	inlines = [UserAddressInline]
	list_display = ("display_id", "display_name", "email", "display_role", "status", "display_created_at")
	list_editable = ("status",)
	search_fields = ("name_users", "email", "role")
	list_filter = ("role", "status", "created_at_users")
	ordering = ("-id_users",)
	list_display_links = ("display_id",)
	actions = ("lock_users", "unlock_users")
	field_labels = {
		"id_users": "ID người dùng",
		"name_users": "Họ tên",
		"email": "Email",
		"password": "Mật khẩu",
		"gender_users": "Giới tính",
		"phone_users": "Số điện thoại",
		"address_users": "Địa chỉ",
		"status": "Trạng thái",
		"role": "Vai trò",
		"created_at_users": "Ngày tạo",
	}
	verbose_name = "Người dùng"
	verbose_name_plural = "Người dùng"

	@admin.display(description="ID", ordering="id_users")
	def display_id(self, obj):
		return obj.id_users

	@admin.display(description="Họ tên", ordering="name_users")
	def display_name(self, obj):
		return obj.name_users

	@admin.display(description="Vai trò", ordering="role")
	def display_role(self, obj):
		return obj.get_role_display() if hasattr(obj, "get_role_display") else obj.role

	@admin.display(description="Trạng thái", ordering="status")
	def display_status(self, obj):
		return obj.get_status_display() if hasattr(obj, "get_status_display") else ("Đang hoạt động" if obj.status == 1 else "Ngừng hoạt động")

	@admin.display(description="Ngày tạo", ordering="created_at_users")
	def display_created_at(self, obj):
		if not obj.created_at_users:
			return ""
		return obj.created_at_users.strftime("%d/%m/%Y %H:%M")

	def _user_has_orders(self, user_obj):
		return Order.objects.filter(id_users_id=user_obj.id_users).exists()

	@admin.action(description="Khóa tài khoản đã chọn")
	def lock_users(self, request, queryset):
		updated = queryset.update(status=0)
		self.message_user(request, f"Đã khóa {updated} tài khoản.", level=messages.WARNING)

	@admin.action(description="Mở khóa tài khoản đã chọn")
	def unlock_users(self, request, queryset):
		updated = queryset.update(status=1)
		self.message_user(request, f"Đã mở khóa {updated} tài khoản.", level=messages.SUCCESS)

	def delete_model(self, request, obj):
		if self._user_has_orders(obj):
			if obj.status != 0:
				obj.status = 0
				obj.save(update_fields=["status"])
			self.message_user(
				request,
				"Tài khoản đã có đơn hàng nên được chuyển sang trạng thái khóa thay vì xóa.",
				level=messages.WARNING,
			)
			return
		super().delete_model(request, obj)

	def delete_queryset(self, request, queryset):
		user_ids = list(queryset.values_list("id_users", flat=True))
		if not user_ids:
			return

		users_with_orders = set(
			Order.objects.filter(id_users_id__in=user_ids).values_list("id_users_id", flat=True)
		)

		if users_with_orders:
			queryset.filter(id_users__in=users_with_orders).update(status=0)
			self.message_user(
				request,
				"Một số tài khoản có đơn hàng đã được khóa thay vì xóa.",
				level=messages.WARNING,
			)

		queryset.exclude(id_users__in=users_with_orders).delete()


@admin.register(Category)
class CategoryAdmin(VietnameseAdminMixin, admin.ModelAdmin):
	list_display = ("id_categories", "name_categories", "product_count", "status", "is_visible")
	list_editable = ("status", "is_visible")
	list_filter = ("status", "is_visible")
	search_fields = ("name_categories",)
	ordering = ("-id_categories",)
	list_display_links = ("id_categories",)
	field_labels = {
		"id_categories": "ID danh mục",
		"name_categories": "Tên danh mục",
		"status": "Trạng thái",
		"is_visible": "Hiển thị",
	}
	actions = ("activate_categories", "deactivate_categories", "show_categories", "hide_categories")
	verbose_name = "Danh mục"
	verbose_name_plural = "Danh mục"

	def get_queryset(self, request):
		queryset = super().get_queryset(request)
		return queryset.annotate(product_count_total=Count("product", distinct=True))

	@admin.display(description="Số sản phẩm", ordering="product_count_total")
	def product_count(self, obj):
		return getattr(obj, "product_count_total", 0)

	def _category_has_products(self, obj):
		return Product.objects.filter(id_categories_id=obj.id_categories).exists()

	@admin.action(description="Kích hoạt danh mục")
	def activate_categories(self, request, queryset):
		updated = queryset.update(status=1)
		self.message_user(request, f"Đã kích hoạt {updated} danh mục.", level=messages.SUCCESS)

	@admin.action(description="Ngừng hoạt động danh mục")
	def deactivate_categories(self, request, queryset):
		updated = queryset.update(status=0)
		self.message_user(request, f"Đã ngừng hoạt động {updated} danh mục.", level=messages.SUCCESS)

	@admin.action(description="Hiển thị danh mục")
	def show_categories(self, request, queryset):
		updated = queryset.update(is_visible=True)
		self.message_user(request, f"Đã hiển thị {updated} danh mục.", level=messages.SUCCESS)

	@admin.action(description="Ẩn danh mục")
	def hide_categories(self, request, queryset):
		updated = queryset.update(is_visible=False)
		self.message_user(request, f"Đã ẩn {updated} danh mục.", level=messages.SUCCESS)

	def delete_model(self, request, obj):
		if self._category_has_products(obj):
			if obj.status != 0 or obj.is_visible:
				obj.status = 0
				obj.is_visible = False
				obj.save(update_fields=["status", "is_visible"])
			self.message_user(
				request,
				"Danh mục đã có sản phẩm nên được chuyển sang trạng thái ngừng hoạt động và ẩn thay vì xóa.",
				level=messages.WARNING,
			)
			return
		super().delete_model(request, obj)

	def delete_queryset(self, request, queryset):
		category_ids = list(queryset.values_list("id_categories", flat=True))
		if not category_ids:
			return

		categories_with_products = set(
			Product.objects.filter(id_categories_id__in=category_ids).values_list("id_categories_id", flat=True)
		)
		if categories_with_products:
			queryset.filter(id_categories__in=categories_with_products).update(status=0, is_visible=False)
			self.message_user(
				request,
				"Một số danh mục đã có sản phẩm nên được chuyển sang trạng thái ngừng hoạt động và ẩn thay vì xóa.",
				level=messages.WARNING,
			)

		queryset.exclude(id_categories__in=categories_with_products).delete()


@admin.register(Product)
class ProductAdmin(VietnameseAdminMixin, admin.ModelAdmin):
	change_list_template = "admin/store/product/change_list.html"
	inlines = [ProductImageInline, ProductPromotionInline]
	fields = ("name_products", "brand", "price", "stock", "description", "id_categories", "warranty_months", "status")
	list_display = (
		"display_id",
		"display_main_image",
		"display_name",
		"display_brand",
		"display_price",
		"display_stock",
		"display_category",
		"status",
		"display_promotion_codes",
	)
	list_editable = ("status",)
	search_fields = ("name_products", "brand", "description")
	list_filter = ("id_categories", "brand", "status")
	list_select_related = ("id_categories",)
	ordering = ("-id_products",)
	list_display_links = ("display_id",)
	field_labels = {
		"id_products": "ID sản phẩm",
		"name_products": "Tên sản phẩm",
		"brand": "Thương hiệu",
		"description": "Mô tả",
		"price": "Giá gốc",
		"discount_price": "Giá giảm",
		"stock": "Tồn kho",
		"warranty_months": "Thời hạn bảo hành (tháng)",
		"id_categories": "Danh mục",
		"status": "Trạng thái",
	}
	verbose_name = "Sản phẩm"
	verbose_name_plural = "Sản phẩm"

	def get_urls(self):
		urls = super().get_urls()
		custom_urls = [
			path(
				"import-excel/",
				self.admin_site.admin_view(self.import_excel_view),
				name="store_product_import_excel",
			),
		]
		return custom_urls + urls

	def changelist_view(self, request, extra_context=None):
		extra_context = extra_context or {}
		extra_context["import_excel_url"] = reverse("admin:store_product_import_excel")
		return super().changelist_view(request, extra_context=extra_context)

	def import_excel_view(self, request):
		if not self.has_change_permission(request):
			self.message_user(request, "Bạn không có quyền import sản phẩm.", level=messages.ERROR)
			return redirect(reverse("admin:store_product_changelist"))

		if request.method != "POST":
			return redirect(reverse("admin:store_product_changelist"))

		uploaded_file = request.FILES.get("excel_file")
		if not uploaded_file:
			self.message_user(request, "Vui lòng chọn file Excel để import.", level=messages.ERROR)
			return redirect(reverse("admin:store_product_changelist"))

		try:
			df = pd.read_excel(uploaded_file, engine="openpyxl")
			stats = import_products_from_dataframe(df)
		except Exception as exc:
			self.message_user(request, f"Import thất bại: {exc}", level=messages.ERROR)
			return redirect(reverse("admin:store_product_changelist"))

		row_messages = []
		for row in stats.get("rows", []):
			if row.get("action") == "error":
				row_messages.append(f"Dòng {row['line']}: {row.get('message', 'Lỗi không xác định')}")

		message = (
			f"Import hoàn tất. Tạo mới: {stats.get('created', 0)}, "
			f"Cập nhật: {stats.get('updated', 0)}, Lỗi: {stats.get('errors', 0)}."
		)
		if row_messages:
			message += " " + " | ".join(row_messages[:5])

		self.message_user(request, message, level=messages.SUCCESS if stats.get('errors', 0) == 0 else messages.WARNING)
		return redirect(reverse("admin:store_product_changelist"))

	def _product_has_order_items(self, product_obj):
		return OrderItem.objects.filter(id_products_id=product_obj.id_products).exists()

	def _product_has_cart_items(self, product_obj):
		return CartItem.objects.filter(id_products_id=product_obj.id_products).exists()

	def _archive_product(self, product_obj, reason, request):
		updated_fields = []
		if product_obj.status != "Ngừng kinh doanh":
			product_obj.status = "Ngừng kinh doanh"
			updated_fields.append("status")

		if updated_fields:
			product_obj.save(update_fields=updated_fields)

		self.message_user(
			request,
			reason,
			level=messages.WARNING,
		)

	@admin.display(description="ID", ordering="id_products")
	def display_id(self, obj):
		return obj.id_products

	@admin.display(description="Tên sản phẩm", ordering="name_products")
	def display_name(self, obj):
		return obj.name_products

	@admin.display(description="Ảnh chính")
	def display_main_image(self, obj):
		images = list(obj.images.all())
		if not images:
			return mark_safe(
				'<div style="width:64px;height:64px;border:1px dashed #cbd5e1;border-radius:8px;display:flex;align-items:center;justify-content:center;color:#94a3b8;font-size:11px;background:#f8fafc;">No image</div>'
			)

		main_image = next((image for image in images if image.is_main), images[0])
		normalized_url = _normalize_media_url(main_image.image_url)
		if not normalized_url:
			return mark_safe(
				'<div style="width:64px;height:64px;border:1px dashed #cbd5e1;border-radius:8px;display:flex;align-items:center;justify-content:center;color:#94a3b8;font-size:11px;background:#f8fafc;">No image</div>'
			)

		return format_html(
			'<img src="{}" alt="Ảnh chính" style="width:64px;height:64px;object-fit:cover;border-radius:8px;border:1px solid #e5e7eb;background:#fff;" />',
			normalized_url,
		)

	@admin.display(description="Thương hiệu", ordering="brand")
	def display_brand(self, obj):
		return obj.brand

	@admin.display(description="Giá", ordering="price")
	def display_price(self, obj):
		return obj.price

	@admin.display(description="Tồn kho", ordering="stock")
	def display_stock(self, obj):
		return obj.stock

	@admin.display(description="Danh mục", ordering="id_categories")
	def display_category(self, obj):
		return obj.id_categories

	@admin.display(description="Trạng thái", ordering="status")
	def display_status(self, obj):
		colors = {
			"Đang kinh doanh": "#28a745",
			"Ngừng kinh doanh": "#dc3545",
		}
		color = colors.get(obj.status, "#6c757d")
		return format_html(
			'<span style="color: white; background-color: {}; padding: 3px 10px; border-radius: 3px; font-weight: bold;">{}</span>',
			color,
			obj.status
		)

	def get_queryset(self, request):
		queryset = super().get_queryset(request)
		return queryset.prefetch_related(
			Prefetch("images", queryset=ProductImage.objects.order_by("-is_main", "sort_order", "id_product_images")),
			"promotionproduct_set__id_promotions",
		)

	def delete_model(self, request, obj):
		if self._product_has_order_items(obj) or self._product_has_cart_items(obj):
			self._archive_product(
				obj,
				"Sản phẩm đã phát sinh trong đơn hàng/giỏ hàng nên được chuyển sang trạng thái ngừng kinh doanh thay vì xóa.",
				request,
			)
			return
		super().delete_model(request, obj)

	def delete_queryset(self, request, queryset):
		product_ids = list(queryset.values_list("id_products", flat=True))
		if not product_ids:
			return

		referenced_product_ids = set(
			OrderItem.objects.filter(id_products_id__in=product_ids).values_list("id_products_id", flat=True)
		)
		referenced_product_ids.update(
			CartItem.objects.filter(id_products_id__in=product_ids).values_list("id_products_id", flat=True)
		)

		if referenced_product_ids:
			queryset.filter(id_products__in=referenced_product_ids).update(status="Ngừng kinh doanh")
			self.message_user(
				request,
				"Một số sản phẩm đã có trong đơn hàng/giỏ hàng nên được chuyển sang trạng thái ngừng kinh doanh thay vì xóa.",
				level=messages.WARNING,
			)

		queryset.exclude(id_products__in=referenced_product_ids).delete()

	@admin.display(description="Mã giảm giá áp dụng")
	def display_promotion_codes(self, obj):
		codes = [
			item.id_promotions.code
			for item in obj.promotionproduct_set.all()
			if item.id_promotions and item.id_promotions.code
		]
		if not codes:
			return "-"
		return ", ".join(sorted(set(codes)))





# Đăng ký các model mới
@admin.register(Discount)
class DiscountAdmin(VietnameseAdminMixin, admin.ModelAdmin):
	form = DiscountAdminForm
	inlines = [DiscountCategoryInline, DiscountProductInline]
	fields = (
		"name",
		"discount_type",
		"discount_value",
		"apply_type",
		"start_date",
		"end_date",
		"status",
	)
	list_display = (
		"display_id",
		"display_name",
		"display_discount_type",
		"display_discount_value",
		"display_apply_type",
		"status",
		"display_start_date",
		"display_end_date",
	)
	list_editable = ("status",)
	search_fields = ("name",)
	list_filter = ("discount_type", "apply_type", "status")
	ordering = ("-id_discounts",)
	list_display_links = ("display_id",)
	field_labels = {
		"name": "Tên chương trình",
		"discount_type": "Loại giảm",
		"discount_value": "Giá trị giảm",
		"apply_type": "Loại áp dụng",
		"start_date": "Ngày bắt đầu",
		"end_date": "Ngày kết thúc",
		"status": "Trạng thái",
	}
	verbose_name = "Khuyến mãi"
	verbose_name_plural = "Khuyến mãi"

	@admin.display(description="ID", ordering="id_discounts")
	def display_id(self, obj):
		return obj.id_discounts

	@admin.display(description="Tên chương trình", ordering="name")
	def display_name(self, obj):
		return obj.name

	@admin.display(description="Loại giảm", ordering="discount_type")
	def display_discount_type(self, obj):
		return obj.get_discount_type_display() if hasattr(obj, "get_discount_type_display") else obj.discount_type

	@admin.display(description="Giá trị giảm", ordering="discount_value")
	def display_discount_value(self, obj):
		return obj.discount_value

	@admin.display(description="Loại áp dụng", ordering="apply_type")
	def display_apply_type(self, obj):
		return obj.get_apply_type_display() if hasattr(obj, "get_apply_type_display") else obj.apply_type

	@admin.display(description="Trạng thái", ordering="status")
	def display_status(self, obj):
		return "Đang hoạt động" if obj.status else "Ngừng hoạt động"

	@admin.display(description="Ngày bắt đầu", ordering="start_date")
	def display_start_date(self, obj):
		return format_vi_date(obj.start_date)

	@admin.display(description="Ngày kết thúc", ordering="end_date")
	def display_end_date(self, obj):
		return format_vi_date(obj.end_date)



@admin.register(Promotion)
class PromotionAdmin(VietnameseAdminMixin, admin.ModelAdmin):
	form = PromotionAdminForm
	inlines = [PromotionProductInline]
	fields = (
		"code",
		"discount_type",
		"discount_value",
		"max_discount",
		"min_order_value",
		"start_date",
		"end_date",
		"usage_limit",
		"usage_limit_per_user",
		"used_count",
		"status",
	)
	list_display = (
		"display_id",
		"display_code",
		"display_discount_type",
		"display_discount_value",
		"status",
		"display_start_date",
		"display_end_date",
	)
	list_editable = ("status",)
	search_fields = ("code",)
	list_filter = ("discount_type", "status")
	ordering = ("-id_promotions",)
	list_display_links = ("display_id",)
	field_labels = {
		"code": "Mã giảm giá",
		"discount_type": "Loại giảm",
		"discount_value": "Giá trị giảm",
		"max_discount": "Giảm tối đa",
		"min_order_value": "Giá trị đơn tối thiểu",
		"start_date": "Ngày bắt đầu",
		"end_date": "Ngày kết thúc",
		"usage_limit": "Giới hạn lượt dùng",
		"usage_limit_per_user": "Giới hạn mỗi tài khoản",
		"used_count": "Đã sử dụng",
		"status": "Trạng thái",
	}
	verbose_name = "Mã khuyến mãi"
	verbose_name_plural = "Mã khuyến mãi"

	@admin.display(description="ID", ordering="id_promotions")
	def display_id(self, obj):
		return obj.id_promotions

	@admin.display(description="Mã giảm giá", ordering="code")
	def display_code(self, obj):
		return obj.code

	@admin.display(description="Loại giảm", ordering="discount_type")
	def display_discount_type(self, obj):
		return obj.get_discount_type_display() if hasattr(obj, "get_discount_type_display") else obj.discount_type

	@admin.display(description="Giá trị giảm", ordering="discount_value")
	def display_discount_value(self, obj):
		return obj.discount_value

	@admin.display(description="Trạng thái", ordering="status")
	def display_status(self, obj):
		return "Đang hoạt động" if obj.status else "Ngừng hoạt động"

	@admin.display(description="Ngày bắt đầu", ordering="start_date")
	def display_start_date(self, obj):
		return format_vi_date(obj.start_date)

	@admin.display(description="Ngày kết thúc", ordering="end_date")
	def display_end_date(self, obj):
		return format_vi_date(obj.end_date)


class CartAdmin(VietnameseAdminMixin, admin.ModelAdmin):
	class CartItemInline(VietnameseInlineMixin, admin.TabularInline):
		model = CartItem
		extra = 0
		fields = ("id_products", "quantity_cart_items")
		field_labels = {
			"id_products": "Sản phẩm",
			"quantity_cart_items": "Số lượng",
		}

	inlines = [CartItemInline]
	list_display = ("display_id", "display_user", "cart_products", "total_quantity", "display_created_at")
	search_fields = ("id_users__name_users", "id_users__email")
	list_filter = ("created_at_carts",)
	list_select_related = ("id_users",)
	ordering = ("-id_carts",)
	field_labels = {
		"id_users": "Người dùng",
		"created_at_carts": "Ngày tạo giỏ",
	}

	def get_queryset(self, request):
		queryset = super().get_queryset(request)
		return queryset.prefetch_related("items__id_products")

	def cart_products(self, obj):
		items = list(obj.items.all())
		if not items:
			return "(Giỏ trống)"

		return format_html_join(
			mark_safe("<br>"),
			"{} x{}",
			(
				(
					item.id_products.name_products if item.id_products else "Sản phẩm không xác định",
					item.quantity_cart_items or 0,
				)
				for item in items
			),
		)

	cart_products.short_description = "Sản phẩm trong giỏ hàng"

	@admin.display(description="ID giỏ hàng", ordering="id_carts")
	def display_id(self, obj):
		return obj.id_carts

	@admin.display(description="Người dùng", ordering="id_users")
	def display_user(self, obj):
		return obj.id_users

	@admin.display(description="Ngày tạo giỏ", ordering="created_at_carts")
	def display_created_at(self, obj):
		return obj.created_at_carts

	def total_quantity(self, obj):
		quantity = obj.items.aggregate(total=Sum("quantity_cart_items"))["total"]
		return quantity or 0

	total_quantity.short_description = "Tổng số lượng"


@admin.register(Order)
class OrderAdmin(VietnameseAdminMixin, admin.ModelAdmin):
	class OrderItemInline(VietnameseInlineMixin, admin.TabularInline):
		model = OrderItem
		extra = 0
		fields = ("id_products", "serial_number_display", "quantity_order_items", "price_order_items", "line_total")
		readonly_fields = ("serial_number_display", "line_total")
		field_labels = {
			"id_products": "Sản phẩm",
			"quantity_order_items": "Số lượng",
			"price_order_items": "Đơn giá",
		}

		def serial_number_display(self, obj):
			if not obj:
				return "-"
			serials = []
			for mapping in getattr(obj, "order_item_serials", []).all() if hasattr(obj, "order_item_serials") else []:
				serial = getattr(mapping, "id_product_serials", None)
				if serial and getattr(serial, "serial_number", None):
					serials.append(serial.serial_number)
			return ", ".join(serials) if serials else "-"

		serial_number_display.short_description = "Serial"

		def line_total(self, obj):
			if not obj:
				return "0"
			return f"{(obj.quantity_order_items or 0) * (obj.price_order_items or 0):,.0f}"

		line_total.short_description = "Thành tiền"

	form = OrderAdminForm
	inlines = [OrderItemInline]
	list_display = (
		"display_order_id",
		"order_type_display",
		"buyer_name",
		"display_total_price",
		"status_orders",
		"created_display",
	)
	list_display_links = ("display_order_id",)
	list_editable = ("status_orders",)
	search_fields = (
		"id_users__name_users",
		"id_users__email",
		"guest_name",
		"guest_email",
		"guest_phone",
		"status_orders",
		"orderitem__id_products__name_products",
	)
	list_filter = ("status_orders", "created_at_orders")
	list_select_related = ("id_users",)
	ordering = ("-id_orders",)
	readonly_fields = ("created_at_orders", "buyer_display", "shipping_address_display")
	field_labels = {
		"id_users": "Người mua",
		"id_user_addresses": "Địa chỉ giao hàng",
		"total_price_orders": "Tổng tiền",
		"status_orders": "Trạng thái",
		"created_at_orders": "Ngày tạo đơn",
	}

	def formfield_for_foreignkey(self, db_field, request, **kwargs):
		if db_field.name == "id_user_addresses":
			queryset = UserAddress.objects.order_by("id_users_id", "address_name", "id_user_addresses")
			kwargs["queryset"] = queryset
			formfield = super().formfield_for_foreignkey(db_field, request, **kwargs)
			formfield.label_from_instance = lambda obj: obj.full_address or "Chưa có địa chỉ"
			return formfield
		return super().formfield_for_foreignkey(db_field, request, **kwargs)

	def get_fields(self, request, obj=None):
		if obj and obj.id_users:
			return [
				"buyer_display",
				"shipping_address_display",
				"product_summary",
				"total_price_orders",
				"status_orders",
				"created_at_orders",
			]
		return [
			"buyer_display",
			"guest_email",
			"guest_phone",
			"guest_name",
			"shipping_address",
			"product_summary",
			"total_price_orders",
			"status_orders",
			"created_at_orders",
		]

	def get_readonly_fields(self, request, obj=None):
		if obj and obj.id_users:
			return (
				"buyer_display",
				"shipping_address_display",
				"product_summary",
				"total_price_orders",
				"created_at_orders",
			)
		return (
			"buyer_display",
			"guest_email",
			"guest_phone",
			"guest_name",
			"shipping_address",
			"product_summary",
			"total_price_orders",
			"created_at_orders",
		)

	def has_add_permission(self, request):
		# Trang quản lý đơn hàng không cho tạo mới trực tiếp từ admin.
		return False

	def has_delete_permission(self, request, obj=None):
		# Không cho xoá đơn hàng trong admin, kể cả khi đã huỷ/hoàn thành.
		return False

	def get_actions(self, request):
		actions = super().get_actions(request)
		actions.pop("delete_selected", None)
		return actions

	def changeform_view(self, request, object_id=None, form_url="", extra_context=None):
		extra_context = extra_context or {}
		extra_context.update(
			{
				"show_save_and_add_another": False,
				"show_save_and_continue": False,
			}
		)
		return super().changeform_view(request, object_id, form_url, extra_context)

	def get_queryset(self, request):
		queryset = super().get_queryset(request)
		return queryset.prefetch_related("items__id_products")

	def buyer_name(self, obj):
		# Prefer linked user name, fallback to guest_name
		if obj.id_users:
			return obj.id_users.name_users
		if getattr(obj, 'guest_name', None):
			return obj.guest_name
		return "Không xác định"

	buyer_name.short_description = "Người mua"
	buyer_name.admin_order_field = "id_users__name_users"

	@admin.display(description="Mã đơn", ordering="id_orders")
	def display_order_id(self, obj):
		return obj.id_orders

	@admin.display(description="Loại đơn")
	def order_type_display(self, obj):
		return "Tài khoản" if obj.id_users else "Guest"

	@admin.display(description="Tổng tiền", ordering="total_price_orders")
	def display_total_price(self, obj):
		return obj.total_price_orders

	@admin.display(description="Trạng thái", ordering="status_orders")
	def display_status(self, obj):
		return STATUS_LABELS.get(obj.status_orders, obj.status_orders)

	def buyer_email(self, obj):
		# Prefer linked user email, fallback to guest_email
		if obj.id_users:
			return obj.id_users.email
		if getattr(obj, 'guest_email', None):
			return obj.guest_email
		return "Không xác định"

	def buyer_display(self, obj):
		if not obj:
			return "-"
		if obj.id_users:
			return f"{obj.id_users.name_users} ({obj.id_users.email})"
		# For guest orders, show provided guest contact info
		name = obj.guest_name or "(Không có tên)"
		email = obj.guest_email or "(Không có email)"
		return f"{name} ({email})"

	buyer_display.short_description = "Người mua"

	def shipping_address_display(self, obj):
		if not obj:
			return "-"
		# If order is linked to a saved user address, show that; otherwise show guest-provided shipping_address
		if getattr(obj, 'id_user_addresses', None):
			try:
				return obj.id_user_addresses.full_address or "Không xác định"
			except Exception:
				pass
		if getattr(obj, 'shipping_address', None):
			return obj.shipping_address
		return "Không xác định"

	shipping_address_display.short_description = "Địa chỉ giao hàng"

	buyer_email.short_description = "Email người mua"
	buyer_email.admin_order_field = "id_users__email"

	def product_summary(self, obj):
		items = list(obj.items.all())
		if not items:
			return "(Không có sản phẩm)"

		return format_html_join(
			mark_safe("<br>"),
			"{} x{}",
			(
				(
					item.id_products.name_products if item.id_products else "Sản phẩm không xác định",
					item.quantity_order_items or 0,
				)
				for item in items
			),
		)

	product_summary.short_description = "Sản phẩm đã mua"

	def total_quantity(self, obj):
		quantity = obj.items.aggregate(total=Sum("quantity_order_items"))["total"]
		return quantity or 0

	total_quantity.short_description = "Tổng số lượng"

	def created_display(self, obj):
		if not obj.created_at_orders:
			return ""
		return obj.created_at_orders.strftime("%d/%m/%Y %H:%M")

	created_display.short_description = "Ngày tạo đơn hàng"

	def save_model(self, request, obj, form, change):
		"""Override để validate status transition khi lưu từ trang chi tiết."""
		if change and "status_orders" in form.changed_data:
			# Reload object từ database để lấy status cũ
			original = Order.objects.get(pk=obj.pk)
			new_status = obj.status_orders
			old_status = original.status_orders
			
			# Check transition hợp lệ
			allowed = ALLOWED_STATUS_TRANSITIONS.get(old_status, {old_status})
			if new_status not in allowed:
				from django.contrib import messages
				messages.error(
					request,
					f"Không thể chuyển trạng thái từ '{STATUS_LABELS.get(old_status, old_status)}' "
					f"sang '{STATUS_LABELS.get(new_status, new_status)}'."
				)
				return
			
			# Nếu chuyển sang "cancelled" thì hoàn lại kho
			if new_status == "cancelled" and old_status != "cancelled":
				from django.db import transaction
				with transaction.atomic():
					order_items = OrderItem.objects.filter(id_orders_id=obj.id_orders)
					for item in order_items:
						product = item.id_products
						if product:
							product.stock = (product.stock or 0) + item.quantity_order_items
							product.save(update_fields=["stock"])
		
		super().save_model(request, obj, form, change)

		if change and "status_orders" in form.changed_data and obj.status_orders in {"confirmed", "completed"}:
			# If the order is moved to completed, set sold timestamp and warranty expiry; otherwise only assign serials
			set_sold = obj.status_orders == "completed"
			assign_serials_for_order(obj, set_sold_timestamp=set_sold)
		
		# Send email when status changes
		if change and "status_orders" in form.changed_data:
			status_to_template = {
				'pending': 'order_confirmation',
				'confirmed': 'order_confirmed',
				'shipping': 'order_shipping',
				'completed': 'order_completed',
				'cancelled': 'order_cancelled',
			}
			template = status_to_template.get(obj.status_orders)
			if template:
				try:
					send_order_email(obj, email_template=template)
				except Exception as e:
					print(f"Warning: Failed to send status email for order #{obj.id_orders}: {str(e)}")
@admin.register(UserBehavior)
class UserBehaviorAdmin(VietnameseAdminMixin, admin.ModelAdmin):
	list_display = ("display_id", "display_user", "display_product", "display_action", "display_created_at")
	search_fields = (
		"id_users__name_users",
		"id_users__email",
		"id_products__name_products",
		"action_type_user_behavior",
	)
	list_filter = ("action_type_user_behavior", "created_at_user_behavior")
	list_select_related = ("id_users", "id_products")
	ordering = ("-id_user_behavior",)
	list_display_links = ("display_id",)
	field_labels = {
		"id_users": "Người dùng",
		"id_products": "Sản phẩm",
		"action_type_user_behavior": "Hành động",
		"created_at_user_behavior": "Thời gian",
	}
	verbose_name = "Hành vi người dùng"
	verbose_name_plural = "Hành vi người dùng"

	@admin.display(description="ID", ordering="id_user_behavior")
	def display_id(self, obj):
		return obj.id_user_behavior

	@admin.display(description="Người dùng", ordering="id_users")
	def display_user(self, obj):
		return obj.id_users

	@admin.display(description="Sản phẩm", ordering="id_products")
	def display_product(self, obj):
		return obj.id_products

	@admin.display(description="Hành động", ordering="action_type_user_behavior")
	def display_action(self, obj):
		return obj.get_action_type_user_behavior_display() if hasattr(obj, "get_action_type_user_behavior_display") else obj.action_type_user_behavior

	@admin.display(description="Thời gian", ordering="created_at_user_behavior")
	def display_created_at(self, obj):
		return obj.created_at_user_behavior


@admin.register(SearchHistory)
class SearchHistoryAdmin(VietnameseAdminMixin, admin.ModelAdmin):
	list_display = ("display_id", "display_user", "display_keyword", "display_created_at")
	search_fields = ("id_users__name_users", "id_users__email", "keyword_search_history")
	list_filter = ("created_at_search_history",)
	list_select_related = ("id_users",)
	ordering = ("-id_search_history",)
	list_display_links = ("display_id",)
	field_labels = {
		"id_users": "Người dùng",
		"keyword_search_history": "Từ khóa tìm kiếm",
		"created_at_search_history": "Thời gian",
	}
	verbose_name = "Lịch sử tìm kiếm"
	verbose_name_plural = "Lịch sử tìm kiếm"

	@admin.display(description="ID", ordering="id_search_history")
	def display_id(self, obj):
		return obj.id_search_history

	@admin.display(description="Người dùng", ordering="id_users")
	def display_user(self, obj):
		return obj.id_users

	@admin.display(description="Từ khóa tìm kiếm", ordering="keyword_search_history")
	def display_keyword(self, obj):
		return obj.keyword_search_history

	@admin.display(description="Thời gian", ordering="created_at_search_history")
	def display_created_at(self, obj):
		return obj.created_at_search_history


@admin.register(Review)
class ReviewAdmin(VietnameseAdminMixin, admin.ModelAdmin):
	list_display = ("id_reviews", "id_users", "id_products", "rating", "status", "created_at_reviews")
	list_editable = ("status",)
	search_fields = ("id_users__name_users", "id_users__email", "id_products__name_products", "comment")
	list_filter = ("status", "rating", "created_at_reviews")
	list_select_related = ("id_users", "id_products")
	ordering = ("-created_at_reviews", "-id_reviews")
	fields = ("id_users", "id_products", "rating", "comment", "status", "created_at_reviews")
	readonly_fields = ("created_at_reviews",)


@admin.register(UserAddress)
class UserAddressAdmin(VietnameseAdminMixin, admin.ModelAdmin):
	list_display = ("display_id", "display_user", "display_name", "display_address", "display_phone", "display_default", "display_created_at")
	search_fields = ("id_users__name_users", "id_users__email", "full_address", "address_name")
	list_filter = ("is_default", "created_at_addresses")
	list_select_related = ("id_users",)
	ordering = ("-id_user_addresses",)
	list_display_links = ("display_id",)
	field_labels = {
		"id_users": "Người dùng",
		"address_name": "Tên địa chỉ",
		"full_address": "Địa chỉ đầy đủ",
		"phone_address": "Số điện thoại",
		"is_default": "Địa chỉ mặc định",
		"created_at_addresses": "Ngày tạo",
	}
	verbose_name = "Địa chỉ người dùng"
	verbose_name_plural = "Địa chỉ người dùng"

	@admin.display(description="ID", ordering="id_user_addresses")
	def display_id(self, obj):
		return obj.id_user_addresses

	@admin.display(description="Người dùng", ordering="id_users")
	def display_user(self, obj):
		return obj.id_users

	@admin.display(description="Tên địa chỉ", ordering="address_name")
	def display_name(self, obj):
		return obj.address_name or "Không có tên"

	@admin.display(description="Địa chỉ", ordering="full_address")
	def display_address(self, obj):
		return obj.full_address[:50] + "..." if len(obj.full_address) > 50 else obj.full_address

	@admin.display(description="Số điện thoại", ordering="phone_address")
	def display_phone(self, obj):
		return obj.phone_address or "Không có"

	@admin.display(description="Mặc định", ordering="is_default")
	def display_default(self, obj):
		return "✓" if obj.is_default else ""

	@admin.display(description="Ngày tạo", ordering="created_at_addresses")
	def display_created_at(self, obj):
		return obj.created_at_addresses.strftime("%d/%m/%Y %H:%M") if obj.created_at_addresses else ""

	# Disable delete for UserAddress in admin
	def has_delete_permission(self, request, obj=None):
		return False

	# Remove bulk delete action
	def get_actions(self, request):
		actions = super().get_actions(request) or {}
		if 'delete_selected' in actions:
			del actions['delete_selected']
		return actions

	# Hide delete button on change form
	def changeform_view(self, request, object_id=None, form_url='', extra_context=None):
		extra_context = extra_context or {}
		extra_context.update({'show_delete': False})
		return super().changeform_view(request, object_id, form_url, extra_context=extra_context)


@admin.register(WebsiteSettings)
class WebsiteSettingsAdmin(VietnameseAdminMixin, admin.ModelAdmin):
	form = WebsiteSettingsAdminForm
	list_display = ("display_website_name", "display_footer_phone", "display_footer_email", "display_updated_at")
	ordering = ("-id_settings",)
	list_display_links = ("display_website_name",)
	fields = (
		"website_name",
		"logo_file",
		"logo_url",
		"main_banner_urls",
		"main_banner_files",
		"preview_main_banners",
		"side_banner_urls",
		"side_banner_files",
		"preview_side_banners",
		"bottom_banner_urls",
		"bottom_banner_files",
		"preview_bottom_banners",
		"footer_about",
		"footer_phone",
		"footer_email",
		"footer_address",
		"updated_at",
	)
	readonly_fields = ("updated_at", "preview_main_banners", "preview_side_banners", "preview_bottom_banners")
	field_labels = {
		"id_settings": "ID",
		"logo_url": "Đường dẫn logo",
		"website_name": "Tên website",
		"footer_about": "Giới thiệu footer",
		"footer_phone": "Số điện thoại",
		"footer_email": "Email",
		"footer_address": "Địa chỉ",
		"updated_at": "Cập nhật lúc",
	}
	verbose_name = "Cài đặt website"
	verbose_name_plural = "Cài đặt website"

	def has_add_permission(self, request):
		"""Chỉ cho phép 1 record WebsiteSettings."""
		return not WebsiteSettings.objects.exists()

	def has_delete_permission(self, request, obj=None):
		"""Không cho phép xóa WebsiteSettings."""
		return False

	@admin.display(description="Tên website", ordering="website_name")
	def display_website_name(self, obj):
		return obj.website_name or "Chưa cài đặt"

	@admin.display(description="Số điện thoại", ordering="footer_phone")
	def display_footer_phone(self, obj):
		return obj.footer_phone or "Không có"

	@admin.display(description="Email", ordering="footer_email")
	def display_footer_email(self, obj):
		return obj.footer_email or "Không có"

	@admin.display(description="Cập nhật lúc", ordering="updated_at")
	def display_updated_at(self, obj):
		return obj.updated_at.strftime("%d/%m/%Y %H:%M") if obj.updated_at else ""

	@admin.display(description="Xem trước banner chính")
	def preview_main_banners(self, obj):
		layout = _parse_banner_layout(getattr(obj, "banner_url", "") if obj else "")
		return mark_safe(_build_banner_preview_html(layout["main"]))

	@admin.display(description="Xem trước banner phụ bên")
	def preview_side_banners(self, obj):
		layout = _parse_banner_layout(getattr(obj, "banner_url", "") if obj else "")
		return mark_safe(_build_banner_preview_html(layout["side"]))

	@admin.display(description="Xem trước banner phụ dưới")
	def preview_bottom_banners(self, obj):
		layout = _parse_banner_layout(getattr(obj, "banner_url", "") if obj else "")
		return mark_safe(_build_banner_preview_html(layout["bottom"]))

# ============================
# SERIAL AND WARRANTY ADMIN
# ============================

# ============================
# PRODUCT SERIALS ADMIN
# ============================
class ProductSerialAdmin(VietnameseAdminMixin, admin.ModelAdmin):
	change_list_template = "admin/store/product/change_list.html"
	list_display = ('serial_number_display', 'product_display', 'status_display', 'warranty_expired_display', 'created_date')
	list_filter = ('status_serial', 'id_products')
	search_fields = ('serial_number', 'id_products__name_products')
	readonly_fields = ('imported_at', 'sold_at', 'warranty_expired_date')
	field_labels = {
		"serial_number": "Mã serial",
		"id_products": "Sản phẩm",
		"status_serial": "Trạng thái",
		"imported_at": "Ngày nhập",
		"sold_at": "Ngày bán",
		"warranty_expired_date": "Ngày hết bảo hành",
	}

	fieldsets = (
		('Thông tin serial', {
			'fields': ('serial_number', 'id_products', 'status_serial')
		}),
		('Thời gian', {
			'fields': ('imported_at', 'sold_at', 'warranty_expired_date'),
			'classes': ('collapse',)
		}),
	)

	def serial_number_display(self, obj):
		return format_html('<strong>{}</strong>', obj.serial_number)

	serial_number_display.short_description = 'Mã serial'

	def product_display(self, obj):
		return obj.id_products.name_products

	product_display.short_description = 'Sản phẩm'

	def status_display(self, obj):
		colors = {
			'available': 'green',
			'sold': 'blue',
			'defective': 'red',
			'returned': 'orange'
		}
		color = colors.get(obj.status_serial, 'gray')
		return format_html(
			'<span style="color: {}; font-weight: bold;">{}</span>',
			color,
			dict(ProductSerial.STATUS_CHOICES).get(obj.status_serial, obj.status_serial)
		)

	status_display.short_description = 'Trạng thái'

	def created_date(self, obj):
		return obj.imported_at.strftime('%d/%m/%Y %H:%M') if obj.imported_at else 'Không có'

	created_date.short_description = 'Ngày tạo'

	def warranty_expired_display(self, obj):
		if not obj or not obj.warranty_expired_date:
			return '-'
		return obj.warranty_expired_date.strftime('%d/%m/%Y')

	warranty_expired_display.short_description = 'Ngày hết BH'

	def get_urls(self):
		urls = super().get_urls()
		custom_urls = [
			path(
				"import-excel/",
				self.admin_site.admin_view(self.import_excel_view),
				name="store_productserial_import_excel",
			),
		]
		return custom_urls + urls

	def changelist_view(self, request, extra_context=None):
		extra_context = extra_context or {}
		extra_context["import_excel_url"] = reverse("admin:store_productserial_import_excel")
		return super().changelist_view(request, extra_context=extra_context)

	def import_excel_view(self, request):
		if not self.has_change_permission(request):
			self.message_user(request, "Bạn không có quyền import serial sản phẩm.", level=messages.ERROR)
			return redirect(reverse("admin:store_productserial_changelist"))

		if request.method != "POST":
			return redirect(reverse("admin:store_productserial_changelist"))

		uploaded_file = request.FILES.get("excel_file")
		if not uploaded_file:
			self.message_user(request, "Vui lòng chọn file Excel để import.", level=messages.ERROR)
			return redirect(reverse("admin:store_productserial_changelist"))

		try:
			df = pd.read_excel(uploaded_file, engine="openpyxl")
			stats = import_product_serials_from_dataframe(df)
		except Exception as exc:
			self.message_user(request, f"Import thất bại: {exc}", level=messages.ERROR)
			return redirect(reverse("admin:store_productserial_changelist"))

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

		self.message_user(request, message, level=messages.SUCCESS if stats.get("errors", 0) == 0 else messages.WARNING)
		return redirect(reverse("admin:store_productserial_changelist"))


# ============================
# WARRANTIES ADMIN
# ============================
class WarrantyAdmin(VietnameseAdminMixin, admin.ModelAdmin):
	form = WarrantyAdminForm
	list_display = (
		'warranty_code',
		'user_display',
		'product_display',
		'serial_display',
		'purchase_date_display',
		'warranty_expired_display',
		'reason_short',
		'status_display',
		'created_date',
	)
	list_filter = ('status_warranty', 'created_at')
	search_fields = ('id_product_serials__serial_number', 'id_users__name_users', 'id_product_serials__id_products__name_products')
	readonly_fields = ('created_at',)
	field_labels = {
		"id_product_serials": "Serial sản phẩm",
		"id_order_items": "Sản phẩm trong đơn",
		"id_users": "Người dùng",
		"status_warranty": "Trạng thái bảo hành",
		"reason_warranty": "Lý do bảo hành",
		"created_at": "Ngày tạo",
	}

	def formfield_for_foreignkey(self, db_field, request, **kwargs):
		formfield = super().formfield_for_foreignkey(db_field, request, **kwargs)
		if db_field.name == 'id_order_items':
			formfield.label = 'Sản phẩm trong đơn'
			formfield.label_from_instance = lambda obj: (
				f"{obj.id_products.name_products if obj.id_products else 'Sản phẩm'}"
				f" - Đơn #{obj.id_orders_id}"
				f" - SL {obj.quantity_order_items}"
			)
		elif db_field.name == 'id_product_serials':
			formfield.label = 'Serial sản phẩm'
			formfield.label_from_instance = lambda obj: (
				f"{obj.id_products.name_products if obj.id_products else 'Serial'}"
				f" - {obj.serial_number}"
			)
		return formfield

	fieldsets = (
		('Thông tin bảo hành', {
			'fields': ('id_product_serials', 'id_order_items', 'id_users', 'status_warranty')
		}),
		('Chi tiết', {
			'fields': ('reason_warranty',)
		}),
		('Thời gian', {
			'fields': ('created_at',)
		}),
	)

	def serial_display(self, obj):
		return obj.id_product_serials.serial_number

	serial_display.short_description = 'Mã serial'

	def warranty_code(self, obj):
		return obj.id_warranties

	warranty_code.short_description = 'Mã bảo hành'

	def purchase_date_display(self, obj):
		try:
			order = obj.id_order_items.id_orders
			if order and order.created_at_orders:
				return order.created_at_orders.strftime('%d/%m/%Y')
		except Exception:
			return ''

	purchase_date_display.short_description = 'Ngày mua'

	def warranty_expired_display(self, obj):
		serial = getattr(obj, 'id_product_serials', None)
		if not serial or not getattr(serial, 'warranty_expired_date', None):
			return 'Không rõ'
		expired = serial.warranty_expired_date
		status = 'Còn hạn' if (expired and expired >= __import__('django.utils.timezone').timezone.localdate()) else 'Hết BH'
		return f"{expired.strftime('%d/%m/%Y')} ({status})"

	warranty_expired_display.short_description = 'Hết bảo hành'

	def reason_short(self, obj):
		if not obj or not obj.reason_warranty:
			return ''
		return (obj.reason_warranty[:80] + '...') if len(obj.reason_warranty) > 80 else obj.reason_warranty

	reason_short.short_description = 'Lý do'

	def product_display(self, obj):
		return obj.id_product_serials.id_products.name_products

	product_display.short_description = 'Sản phẩm'

	def user_display(self, obj):
		return obj.id_users.name_users

	user_display.short_description = 'Người dùng'

	def status_display(self, obj):
		colors = {
			'pending': 'orange',
			'in_progress': 'blue',
			'completed': 'green',
			'rejected': 'red'
		}
		color = colors.get(obj.status_warranty, 'gray')
		return format_html(
			'<span style="color: {}; font-weight: bold;">{}</span>',
			color,
			dict(Warranty.STATUS_CHOICES).get(obj.status_warranty, obj.status_warranty)
		)

	status_display.short_description = 'Trạng thái'

	def created_date(self, obj):
		return obj.created_at.strftime('%d/%m/%Y %H:%M') if obj.created_at else 'Không có'

	created_date.short_description = 'Ngày tạo'


# Register admin classes
admin.site.register(ProductSerial, ProductSerialAdmin)
admin.site.register(Warranty, WarrantyAdmin)
