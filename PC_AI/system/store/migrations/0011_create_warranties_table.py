from django.db import migrations


class Migration(migrations.Migration):

    dependencies = [
        ('store', '0010_productserial_warranty_orderitem_serials'),
    ]

    operations = [
        migrations.RunSQL(
            sql="""
            IF OBJECT_ID(N'dbo.warranties', N'U') IS NULL
            BEGIN
                CREATE TABLE dbo.warranties (
                    id_warranties INT IDENTITY(1,1) PRIMARY KEY,
                    id_order_items INT NOT NULL,
                    id_product_serials INT NOT NULL,
                    id_users INT NOT NULL,
                    reason_warranty NVARCHAR(500) NOT NULL,
                    status_warranty NVARCHAR(20) NOT NULL CONSTRAINT DF_warranties_status DEFAULT N'pending',
                    created_at DATETIME2 NOT NULL CONSTRAINT DF_warranties_created_at DEFAULT GETDATE(),
                    CONSTRAINT CK_warranties_status CHECK (status_warranty IN (N'pending', N'in_progress', N'completed', N'rejected')),
                    CONSTRAINT FK_warranties_order_items FOREIGN KEY (id_order_items) REFERENCES dbo.order_items(id_order_items),
                    CONSTRAINT FK_warranties_product_serials FOREIGN KEY (id_product_serials) REFERENCES dbo.product_serials(id_product_serials),
                    CONSTRAINT FK_warranties_users FOREIGN KEY (id_users) REFERENCES dbo.users(id_users)
                );
            END;

            IF NOT EXISTS (
                SELECT 1
                FROM sys.indexes
                WHERE name = N'idx_warranty_user'
                  AND object_id = OBJECT_ID(N'dbo.warranties')
            )
            BEGIN
                CREATE INDEX idx_warranty_user ON dbo.warranties(id_users);
            END;

            IF NOT EXISTS (
                SELECT 1
                FROM sys.indexes
                WHERE name = N'idx_warranty_status'
                  AND object_id = OBJECT_ID(N'dbo.warranties')
            )
            BEGIN
                CREATE INDEX idx_warranty_status ON dbo.warranties(status_warranty);
            END;
            """,
            reverse_sql="""
            IF OBJECT_ID(N'dbo.warranties', N'U') IS NOT NULL
            BEGIN
                DROP TABLE dbo.warranties;
            END;
            """,
        ),
    ]
