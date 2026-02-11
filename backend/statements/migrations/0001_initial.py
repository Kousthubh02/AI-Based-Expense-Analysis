from django.db import migrations, models


class Migration(migrations.Migration):

    initial = True

    dependencies = []

    operations = [
        migrations.CreateModel(
            name="CategorizationRule",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("name", models.CharField(blank=True, max_length=120)),
                ("vendor_keyword", models.CharField(max_length=200)),
                ("category", models.CharField(max_length=80)),
                ("amount", models.DecimalField(blank=True, decimal_places=2, max_digits=12, null=True)),
                ("match_type", models.CharField(choices=[("exact", "Exact"), ("tolerance", "Tolerance")], default="exact", max_length=20)),
                ("tolerance", models.DecimalField(blank=True, decimal_places=2, max_digits=12, null=True)),
                ("priority", models.PositiveIntegerField(default=100)),
                ("is_active", models.BooleanField(default=True)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
            ],
            options={"ordering": ["priority", "id"]},
        ),
    ]
