from django.db import migrations


class Migration(migrations.Migration):

    dependencies = [
        ('store', '0011_create_warranties_table'),
    ]

    operations = [
        migrations.RunSQL(
            # idempotent SQL for SQL Server: add column if not exists and set default values
            sql="""
IF NOT EXISTS (
    SELECT * FROM sys.columns
    WHERE Name = N'warranty_months' AND Object_ID = Object_ID(N'dbo.products')
)
BEGIN
    ALTER TABLE products ADD warranty_months INT NULL;
END

-- Set default 12 for existing NULLs (safe to run multiple times)
UPDATE products SET warranty_months = 12 WHERE warranty_months IS NULL;
""",
            reverse_sql="""
-- Reverse: do not drop column automatically to avoid data loss
""",
        ),
    ]
