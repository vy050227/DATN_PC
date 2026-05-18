"""Email notification service for order updates."""

from django.core.mail import send_mail
from django.template.loader import render_to_string
from django.conf import settings
from decimal import Decimal


def get_order_customer_email(order):
    """Get customer email from order - handles both guest and logged-in users."""
    if order.id_users_id:
        return order.id_users.email
    return order.guest_email


def get_order_customer_name(order):
    """Get customer name from order - handles both guest and logged-in users."""
    if order.id_users_id:
        return order.id_users.name_users
    return order.guest_name


def get_order_customer_phone(order):
    """Get customer phone from order - handles both guest and logged-in users."""
    if order.id_users_id:
        return order.id_users.phone_users
    return order.guest_phone


def get_order_shipping_address(order):
    """Get shipping address from order - handles both guest and logged-in users."""
    if order.shipping_address:
        return order.shipping_address
    if order.id_user_addresses_id:
        return order.id_user_addresses.full_address
    if order.id_users_id:
        return order.id_users.address_users
    return "Chưa có địa chỉ"


def build_order_email_context(order):
    """Build context dict for email template with all order details."""
    # Get order items with serial info
    order_items_data = []
    total_items = 0
    
    for item in order.items.all():
        item_data = {
            "product_name": item.id_products.name_products,
            "quantity": item.quantity_order_items,
            "unit_price": item.price_order_items,
            "total_price": Decimal(str(item.quantity_order_items)) * item.price_order_items,
            "serials": []
        }
        
        # Get all serials for this item
        for order_item_serial in item.order_item_serials.all():
            serial_data = {
                "serial_number": order_item_serial.id_product_serials.serial_number,
                "warranty_months": item.id_products.warranty_months or 0,
            }
            item_data["serials"].append(serial_data)
        
        order_items_data.append(item_data)
        total_items += item.quantity_order_items
    
    return {
        "order_id": order.id_orders,
        "customer_name": get_order_customer_name(order),
        "customer_email": get_order_customer_email(order),
        "customer_phone": get_order_customer_phone(order),
        "shipping_address": get_order_shipping_address(order),
        "order_items": order_items_data,
        "total_items": total_items,
        "total_price": order.total_price_orders,
        "status": order.get_status_orders_display() if hasattr(order, 'get_status_orders_display') else dict(order.STATUS_CHOICES).get(order.status_orders, order.status_orders),
        "status_code": order.status_orders,
        "created_at": order.created_at_orders,
        "website_name": settings.WEBSITE_NAME if hasattr(settings, 'WEBSITE_NAME') else 'LTC Computer',
    }


def send_order_email(order, email_template='order_confirmation'):
    """
    Send order status email to customer.
    
    Args:
        order: Order instance
        email_template: Template name (without .txt extension)
                       - 'order_confirmation': Initial order confirmation
                       - 'order_confirmed': Admin confirmed the order
                       - 'order_shipping': Order is being shipped
                       - 'order_completed': Order completed
                       - 'order_cancelled': Order cancelled
    """
    try:
        customer_email = get_order_customer_email(order)
        if not customer_email:
            print(f"Order #{order.id_orders}: No customer email found")
            return False
        
        # Build email context
        context = build_order_email_context(order)
        
        # Map status code to display text
        status_display_map = {
            'pending': 'Chờ xử lý',
            'confirmed': 'Đã xác nhận',
            'shipping': 'Đang giao hàng',
            'completed': 'Hoàn thành',
            'cancelled': 'Đã hủy',
        }
        status_text = status_display_map.get(order.status_orders, order.status_orders)
        
        # Try to render template
        try:
            email_body = render_to_string(
                f'store/emails/{email_template}.txt',
                context
            )
        except Exception:
            # Fallback to simple text if template not found
            items_text = '\n'.join([
                f"- {item['product_name']} x{item['quantity']} ({', '.join([s['serial_number'] for s in item['serials']])})"
                for item in context['order_items']
            ])
            email_body = f"""Xin chào {context['customer_name']},

Đơn hàng #{order.id_orders} của bạn - Trạng thái: {status_text}

Thông tin đơn hàng:
- Số lượng sản phẩm: {context['total_items']}
- Tổng tiền: {context['total_price']:,.0f} VND
- Địa chỉ giao hàng: {context['shipping_address']}

Chi tiết sản phẩm:
{items_text}

Xin cảm ơn đã mua hàng tại {context['website_name']}!
"""
        
        subject = f"Đơn hàng #{order.id_orders} - {status_text}"
        from_email = settings.DEFAULT_FROM_EMAIL if hasattr(settings, 'DEFAULT_FROM_EMAIL') else 'noreply@ltccomputer.com'
        
        send_mail(
            subject=subject,
            message=email_body,
            from_email=from_email,
            recipient_list=[customer_email],
            fail_silently=False,
        )
        
        print(f"Order #{order.id_orders}: Email sent to {customer_email}")
        return True
        
    except Exception as e:
        print(f"Order #{order.id_orders}: Error sending email - {str(e)}")
        return False
