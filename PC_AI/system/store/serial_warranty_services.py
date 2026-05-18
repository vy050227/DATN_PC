from django.db import transaction
from django.utils import timezone

from .models import OrderItem, ProductSerial, Warranty, OrderItemSerial
import calendar
from datetime import date


@transaction.atomic
def _add_months_to_date(orig_date, months):
    # add months to a date safely
    year = orig_date.year + (orig_date.month - 1 + months) // 12
    month = (orig_date.month - 1 + months) % 12 + 1
    day = min(orig_date.day, calendar.monthrange(year, month)[1])
    return date(year, month, day)


@transaction.atomic
def assign_next_serial_to_order_item(order_item, set_sold_timestamp=False):
    """Assign the first available serial to an order item."""
    if not order_item:
        return None

    # Do not early-return existing mapping — a single order_item may map to multiple serials

    serial = (
        ProductSerial.objects.select_for_update()
        .filter(id_products_id=order_item.id_products_id, status_serial="available")
        .order_by("id_product_serials")
        .first()
    )
    if not serial:
        return None

    # create mapping record instead of writing to OrderItem
    OrderItemSerial.objects.create(id_order_items=order_item, id_product_serials=serial)

    # mark as sold; optionally set sold_at and warranty_expired_date only when requested
    serial.status_serial = "sold"
    update_fields = ["status_serial"]
    if set_sold_timestamp:
        now = timezone.now()
        serial.sold_at = now
        update_fields.append("sold_at")
        # compute warranty expiry from product.warranty_months if available
        try:
            months = int(serial.id_products.warranty_months) if serial.id_products and serial.id_products.warranty_months is not None else None
        except (TypeError, ValueError):
            months = None

        if months and months > 0:
            serial.warranty_expired_date = _add_months_to_date(now.date(), months)
            update_fields.append("warranty_expired_date")

    serial.save(update_fields=update_fields)
    return serial


@transaction.atomic
@transaction.atomic
def assign_serials_for_order(order, set_sold_timestamp=False):
    """Assign serials for all items of an order.

    If set_sold_timestamp is True, set sold_at and warranty_expired_date when assigning.
    """
    assigned_serials = []
    order_items = (
        OrderItem.objects.select_for_update()
        .filter(id_orders_id=order.id_orders)
        .select_related("id_products")
    )
    for item in order_items:
        serial = assign_next_serial_to_order_item(item, set_sold_timestamp=set_sold_timestamp)
        if serial:
            assigned_serials.append(serial)
    return assigned_serials


@transaction.atomic
def create_customer_warranty(order_item=None, user=None, reason="", order_item_serial=None):
    """Create a warranty request for a sold item serial.

    Prefer passing `order_item_serial` so each unit can be warranted independently.
    Backward compatibility: if only `order_item` is provided, the first mapping is used.
    """
    if order_item_serial is not None:
        ois = (
            OrderItemSerial.objects.select_related("id_product_serials", "id_order_items")
            .filter(id_order_item_serials=getattr(order_item_serial, "id_order_item_serials", order_item_serial))
            .first()
        )
    else:
        # find serial assigned to this order item via OrderItemSerial
        ois = (
            OrderItemSerial.objects.select_related("id_product_serials")
            .filter(id_order_items=order_item)
            .first()
        )

    if not ois or not ois.id_product_serials_id or not ois.id_order_items_id:
        return None, "Sản phẩm này chưa có serial nên chưa thể tạo yêu cầu bảo hành."

    order_item = ois.id_order_items

    if order_item.id_orders.status_orders != "completed":
        return None, "Chỉ có thể gửi bảo hành khi đơn hàng đã hoàn thành."

    existing = Warranty.objects.filter(id_order_items=order_item, id_product_serials=ois.id_product_serials).first()
    if existing:
        return None, "Sản phẩm này đã có yêu cầu bảo hành."

    warranty = Warranty.objects.create(
        id_order_items=order_item,
        id_product_serials=ois.id_product_serials,
        id_users=user,
        reason_warranty=reason,
        status_warranty="pending",
    )

    serial = ois.id_product_serials
    # check warranty expiry
    today = timezone.localdate()
    if serial.warranty_expired_date and today > serial.warranty_expired_date:
        # remove created warranty record
        warranty.delete()
        return None, "Sản phẩm đã hết bảo hành."

    if serial.status_serial != "warranty":
        serial.status_serial = "warranty"
        serial.save(update_fields=["status_serial"])

    return warranty, "Đã gửi yêu cầu bảo hành thành công."


@transaction.atomic
def get_customer_warranties(user_id):
    return (
        Warranty.objects.filter(id_users_id=user_id)
        .select_related("id_product_serials", "id_product_serials__id_products", "id_order_items", "id_order_items__id_orders")
        .order_by("-created_at")
    )
