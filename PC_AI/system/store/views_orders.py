"""Order views."""

from decimal import Decimal

from django.contrib import messages
from django.db import transaction
from django.shortcuts import redirect, render
from django.views.decorators.http import require_http_methods

from .models import Order, OrderItem, Review, User, Warranty, OrderItemSerial
from django.utils import timezone
from .serial_warranty_services import _add_months_to_date, create_customer_warranty, get_customer_warranties
from .views_account import _enforce_active_user, _enforce_password_change
from .views_utils_shared import ORDER_CANCEL_REASONS, _common_page_context, _pick_primary_image


@require_http_methods(["GET", "POST"])
def order_list(request):
    """Danh sách đơn hàng của user."""
    user_id = request.session.get("logged_in_user_id")
    if not user_id:
        messages.error(request, "Vui lòng đăng nhập")
        return redirect("/?auth=login")

    locked_response = _enforce_active_user(request)
    if locked_response:
        return locked_response

    password_response = _enforce_password_change(request)
    if password_response:
        return password_response

    try:
        user = User.objects.get(id_users=user_id)
    except User.DoesNotExist:
        request.session.pop("logged_in_user_id", None)
        return redirect("/")

    selected_status = (request.GET.get("status") or "all").strip().lower()
    allowed_statuses = {"pending", "confirmed", "shipping", "completed", "cancelled"}
    if selected_status not in allowed_statuses and selected_status != "all":
        selected_status = "all"

    base_orders = Order.objects.filter(id_users_id=user_id)

    if selected_status == "all":
        orders = base_orders.order_by("-created_at_orders")
    else:
        orders = base_orders.filter(status_orders=selected_status).order_by("-created_at_orders")

    for order in orders:
        order.display_total = f"{order.total_price_orders:,.0f}"
        order.status_display = {
            "pending": "Chờ xử lý",
            "confirmed": "Đã xác nhận",
            "shipping": "Đang giao",
            "completed": "Hoàn thành",
            "cancelled": "Đã hủy",
        }.get(order.status_orders, order.status_orders)

    context = _common_page_context(request)
    status_tabs = [
        {"code": "all", "label": "Tất cả", "count": base_orders.count()},
        {"code": "pending", "label": "Chờ xử lý", "count": base_orders.filter(status_orders="pending").count()},
        {"code": "confirmed", "label": "Đã xác nhận", "count": base_orders.filter(status_orders="confirmed").count()},
        {"code": "shipping", "label": "Đang giao", "count": base_orders.filter(status_orders="shipping").count()},
        {"code": "completed", "label": "Hoàn thành", "count": base_orders.filter(status_orders="completed").count()},
        {"code": "cancelled", "label": "Đã hủy", "count": base_orders.filter(status_orders="cancelled").count()},
    ]

    context.update(
        {
            "user": user,
            "orders": orders,
            "selected_status": selected_status,
            "status_tabs": status_tabs,
            "logged_in_user_name": request.session.get("logged_in_user_name"),
        }
    )

    return render(request, "store/pages/order_list.html", context)


@require_http_methods(["GET", "POST"])
def order_detail(request, order_id):
    """Chi tiết đơn hàng - hỗ trợ cả guest và logged-in users."""
    user_id = request.session.get("logged_in_user_id")
    
    # Allow guests to view order without login
    if not user_id:
        try:
            order = Order.objects.get(id_orders=order_id, id_users__isnull=True)
        except Order.DoesNotExist:
            messages.error(request, "Đơn hàng không tồn tại hoặc bạn không có quyền xem.")
            return redirect("/")
    else:
        locked_response = _enforce_active_user(request)
        if locked_response:
            return locked_response

        password_response = _enforce_password_change(request)
        if password_response:
            return password_response

        try:
            order = Order.objects.get(id_orders=order_id, id_users_id=user_id)
        except Order.DoesNotExist:
            messages.error(request, "Đơn hàng không tồn tại")
            return redirect("order_list")

    if request.method == "POST":
        action = (request.POST.get("action") or "").strip().lower()

        if action == "request_warranty":
            if order.status_orders != "completed":
                messages.error(request, "Chỉ có thể gửi bảo hành khi đơn hàng đã hoàn thành.")
                return redirect("order_detail", order_id=order_id)

            try:
                order_item_serial_id = int(request.POST.get("order_item_serial_id") or 0)
            except (TypeError, ValueError):
                order_item_serial_id = 0

            reason = (request.POST.get("reason_warranty") or "").strip()
            if not order_item_serial_id or not reason:
                messages.error(request, "Vui lòng chọn serial sản phẩm và nhập lý do bảo hành.")
                return redirect("order_detail", order_id=order_id)

            order_item_serial = (
                OrderItemSerial.objects.select_related("id_order_items", "id_product_serials")
                .filter(
                    id_order_item_serials=order_item_serial_id,
                    id_order_items__id_orders_id=order_id,
                    id_order_items__id_orders__id_users_id=user_id,
                )
                .first()
            )
            if not order_item_serial:
                messages.error(request, "Serial bảo hành không hợp lệ.")
                return redirect("order_detail", order_id=order_id)

            warranty, warranty_message = create_customer_warranty(user=order.id_users, reason=reason, order_item_serial=order_item_serial)
            if warranty:
                messages.success(request, warranty_message)
            else:
                messages.error(request, warranty_message)
            return redirect("order_detail", order_id=order_id)

        if action != "cancel_order":
            messages.error(request, "Yêu cầu không hợp lệ.")
            return redirect("order_detail", order_id=order_id)

        if order.status_orders != "pending":
            messages.error(request, "Chỉ có thể hủy đơn khi trạng thái đang là Chờ xử lý.")
            return redirect("order_detail", order_id=order_id)

        cancel_reason = (request.POST.get("cancel_reason") or "").strip()
        cancel_reason_other = (request.POST.get("cancel_reason_other") or "").strip()

        if cancel_reason not in ORDER_CANCEL_REASONS:
            messages.error(request, "Vui lòng chọn lý do hủy đơn.")
            return redirect("order_detail", order_id=order_id)

        if cancel_reason == "Lý do khác":
            if not cancel_reason_other:
                messages.error(request, "Vui lòng nhập lý do hủy cụ thể.")
                return redirect("order_detail", order_id=order_id)
            selected_reason_text = cancel_reason_other
        else:
            selected_reason_text = cancel_reason

        with transaction.atomic():
            order.status_orders = "cancelled"
            order.save(update_fields=["status_orders"])

            order_items = OrderItem.objects.filter(id_orders_id=order_id)
            for item in order_items:
                product = item.id_products
                if product:
                    product.stock = (product.stock or 0) + item.quantity_order_items
                    product.save(update_fields=["stock"])

        cancel_reason_map = request.session.get("order_cancel_reason_map", {})
        cancel_reason_map[str(order_id)] = selected_reason_text
        request.session["order_cancel_reason_map"] = cancel_reason_map

        messages.success(request, f"Đã hủy đơn hàng #{order.id_orders}. Lý do: {selected_reason_text}")
        return redirect("order_detail", order_id=order_id)

    order_items = OrderItem.objects.filter(id_orders_id=order_id).select_related("id_products")

    warranties = Warranty.objects.filter(id_order_items__id_orders_id=order_id).select_related("id_product_serials")
    warranty_by_serial_id = {w.id_product_serials_id: w for w in warranties if w.id_product_serials_id}

    item_serials_qs = OrderItemSerial.objects.filter(id_order_items__id_orders_id=order_id).select_related("id_product_serials")
    serials_by_item_id = {}
    for mapping in item_serials_qs:
        serials_by_item_id.setdefault(mapping.id_order_items_id, []).append(mapping)

    for item in order_items:
        item.display_price = f"{item.price_order_items:,.0f}"
        item.subtotal = item.quantity_order_items * item.price_order_items
        item.display_subtotal = f"{item.subtotal:,.0f}"
        item.product_image_url = _pick_primary_image(item.id_products)
        item.warranty_months = int(item.id_products.warranty_months or 0) if item.id_products else 0
        item.serial_infos = []
        try:
            mappings = serials_by_item_id.get(item.id_order_items, [])
            for mapping in mappings:
                serial = mapping.id_product_serials
                if not serial:
                    continue

                warranty = warranty_by_serial_id.get(serial.id_product_serials)
                warranty_start_date = timezone.localtime(serial.sold_at).date() if getattr(serial, 'sold_at', None) else None
                if not warranty_start_date and order.status_orders == "completed":
                    warranty_start_date = timezone.localtime(order.created_at_orders).date()

                warranty_end_date = serial.warranty_expired_date
                if not warranty_end_date and warranty_start_date and item.warranty_months > 0:
                    warranty_end_date = _add_months_to_date(warranty_start_date, item.warranty_months)

                warranty_expired = bool(warranty_end_date and timezone.localdate() > warranty_end_date)
                can_request_warranty = (
                    order.status_orders == "completed"
                    and bool(warranty_start_date)
                    and bool(warranty_end_date)
                    and not warranty_expired
                    and not warranty
                )
                warranty_status_text = (
                    dict(Warranty.STATUS_CHOICES).get(warranty.status_warranty, warranty.status_warranty)
                    if warranty
                    else ("Đã hết bảo hành" if warranty_expired else ("Có thể yêu cầu bảo hành" if can_request_warranty else "Chưa đủ điều kiện bảo hành"))
                )

                item.serial_infos.append(
                    {
                        "order_item_serial_id": mapping.id_order_item_serials,
                        "serial_number": serial.serial_number,
                        "warranty": warranty,
                        "warranty_start_date": warranty_start_date,
                        "warranty_end_date": warranty_end_date,
                        "warranty_expired": warranty_expired,
                        "can_request_warranty": can_request_warranty,
                        "warranty_status_text": warranty_status_text,
                    }
                )
        except Exception:
            item.serial_infos = []

    subtotal_after_product_discount = sum((item.subtotal for item in order_items), Decimal("0"))
    promotion_discount_amount = max(Decimal("0"), subtotal_after_product_discount - Decimal(order.total_price_orders or 0))

    order.display_total = f"{order.total_price_orders:,.0f}"
    order.display_subtotal_after_product_discount = f"{subtotal_after_product_discount:,.0f}"
    order.display_promotion_discount = f"{promotion_discount_amount:,.0f}"
    order.status_display = {
        "pending": "Chờ xử lý",
        "confirmed": "Đã xác nhận",
        "shipping": "Đang giao",
        "completed": "Hoàn thành",
        "cancelled": "Đã hủy",
    }.get(order.status_orders, order.status_orders)

    try:
        user = User.objects.get(id_users=user_id)
    except User.DoesNotExist:
        user = None

    review_prompt_items = []
    if order.status_orders == "completed":
        order_product_ids = [item.id_products_id for item in order_items if item.id_products_id]
        reviewed_ids = set(
            Review.objects.filter(id_users_id=user_id, id_products_id__in=order_product_ids)
            .values_list("id_products_id", flat=True)
        )
        for item in order_items:
            if item.id_products_id in reviewed_ids:
                continue
            review_prompt_items.append(
                {
                    "product_id": item.id_products_id,
                    "product_name": item.id_products.name_products if item.id_products else f"Sản phẩm #{item.id_products_id}",
                }
            )

    context = _common_page_context(request)
    context.update(
        {
            "user": user,
            "order": order,
            "shipping_address": order.id_user_addresses,
            "order_items": order_items,
            "logged_in_user_name": request.session.get("logged_in_user_name"),
            "can_cancel_order": order.status_orders == "pending",
            "order_cancel_reasons": ORDER_CANCEL_REASONS,
            "order_cancel_reason_text": (request.session.get("order_cancel_reason_map", {}) or {}).get(str(order_id), ""),
            "review_prompt_items": review_prompt_items,
            "show_review_prompt": bool(review_prompt_items),
            "can_request_warranty": order.status_orders == "completed",
        }
    )

    return render(request, "store/pages/order_detail.html", context)


@require_http_methods(["GET"])
def warranty_history(request):
    """Danh sách yêu cầu bảo hành của khách hàng."""
    user_id = request.session.get("logged_in_user_id")
    if not user_id:
        messages.error(request, "Vui lòng đăng nhập")
        return redirect("/api/orders/?auth=login")

    locked_response = _enforce_active_user(request)
    if locked_response:
        return locked_response

    password_response = _enforce_password_change(request)
    if password_response:
        return password_response

    try:
        user = User.objects.get(id_users=user_id)
    except User.DoesNotExist:
        request.session.pop("logged_in_user_id", None)
        return redirect("/api/orders/")

    warranties = get_customer_warranties(user_id)
    for warranty in warranties:
        warranty.serial_number = warranty.id_product_serials.serial_number if warranty.id_product_serials else ""
        warranty.product_name = warranty.id_product_serials.id_products.name_products if warranty.id_product_serials and warranty.id_product_serials.id_products else ""
        warranty.order_id = warranty.id_order_items.id_orders_id if warranty.id_order_items_id else None

    context = _common_page_context(request)
    context.update(
        {
            "user": user,
            "warranties": warranties,
            "logged_in_user_name": request.session.get("logged_in_user_name"),
        }
    )
    return render(request, "store/pages/warranty_history.html", context)


__all__ = ["order_list", "order_detail", "warranty_history"]
