# Generated migration for adding guest fields to orders table

from django.db import migrations


class Migration(migrations.Migration):

    dependencies = [
        ('store', '0013_orderitemserial_review'),
    ]

    operations = [
        migrations.RunSQL(
            sql="""
            ALTER TABLE orders
            ADD guest_email NVARCHAR(100) NULL,
                guest_phone NVARCHAR(20) NULL,
                guest_name NVARCHAR(100) NULL,
                guest_full_address NVARCHAR(MAX) NULL;
            """,
            reverse_sql="""
            ALTER TABLE orders
            DROP COLUMN guest_email, guest_phone, guest_name, guest_full_address;
            """,
            state_operations=[]
        ),
    ]
