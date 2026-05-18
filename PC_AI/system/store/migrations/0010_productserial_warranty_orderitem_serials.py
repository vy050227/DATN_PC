from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):

    dependencies = [
        ('store', '0009_category_status_is_visible'),
    ]

    operations = [
        migrations.CreateModel(
            name='ProductSerial',
            fields=[
                ('id_product_serials', models.AutoField(primary_key=True, serialize=False)),
                ('serial_number', models.CharField(max_length=100, unique=True)),
                ('status_serial', models.CharField(choices=[('available', 'Còn trong kho'), ('sold', 'Đã bán'), ('warranty', 'Đang bảo hành'), ('returned', 'Trả hàng')], default='available', max_length=20)),
                ('imported_at', models.DateTimeField(auto_now_add=True)),
                ('sold_at', models.DateTimeField(blank=True, null=True)),
                ('warranty_expired_date', models.DateField(blank=True, null=True)),
                ('id_products', models.ForeignKey(db_column='id_products', on_delete=django.db.models.deletion.CASCADE, related_name='serials', to='store.product')),
            ],
            options={
                'db_table': 'product_serials',
                'managed': False,
                'verbose_name': 'Serial sản phẩm',
                'verbose_name_plural': 'Serial sản phẩm',
            },
        ),
        migrations.AddIndex(
            model_name='productserial',
            index=models.Index(fields=['id_products'], name='idx_serial_product'),
        ),
        migrations.AddIndex(
            model_name='productserial',
            index=models.Index(fields=['status_serial'], name='idx_serial_status'),
        ),
        migrations.AddField(
            model_name='orderitem',
            name='id_product_serials',
            field=models.ForeignKey(blank=True, db_column='id_product_serials', null=True, on_delete=django.db.models.deletion.DO_NOTHING, related_name='order_items', to='store.productserial'),
        ),
        migrations.CreateModel(
            name='Warranty',
            fields=[
                ('id_warranties', models.AutoField(primary_key=True, serialize=False)),
                ('reason_warranty', models.CharField(max_length=500)),
                ('status_warranty', models.CharField(choices=[('pending', 'Chờ tiếp nhận'), ('in_progress', 'Đang bảo hành'), ('completed', 'Hoàn thành'), ('rejected', 'Từ chối')], default='pending', max_length=20)),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('id_order_items', models.ForeignKey(db_column='id_order_items', on_delete=django.db.models.deletion.DO_NOTHING, related_name='warranties', to='store.orderitem')),
                ('id_product_serials', models.ForeignKey(db_column='id_product_serials', on_delete=django.db.models.deletion.DO_NOTHING, related_name='warranties', to='store.productserial')),
                ('id_users', models.ForeignKey(db_column='id_users', on_delete=django.db.models.deletion.DO_NOTHING, related_name='warranties', to='store.user')),
            ],
            options={
                'db_table': 'warranties',
                'managed': False,
                'verbose_name': 'Bảo hành',
                'verbose_name_plural': 'Bảo hành',
            },
        ),
        migrations.AddIndex(
            model_name='warranty',
            index=models.Index(fields=['id_users'], name='idx_warranty_user'),
        ),
        migrations.AddIndex(
            model_name='warranty',
            index=models.Index(fields=['status_warranty'], name='idx_warranty_status'),
        ),
    ]
