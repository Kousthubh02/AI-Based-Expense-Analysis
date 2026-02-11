from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("statements", "0002_add_rule_ranges"),
    ]

    operations = [
        migrations.CreateModel(
            name="CategoryCorrection",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("merchant", models.CharField(max_length=200)),
                ("amount", models.DecimalField(blank=True, decimal_places=2, max_digits=12, null=True)),
                ("suggested_category", models.CharField(max_length=80)),
                ("count", models.PositiveIntegerField(default=1)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
            ],
            options={"unique_together": {("merchant", "amount", "suggested_category")}},
        ),
        migrations.CreateModel(
            name="RecurringPattern",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("merchant", models.CharField(max_length=200)),
                ("amount", models.DecimalField(decimal_places=2, max_digits=12)),
                ("cadence_days", models.PositiveIntegerField()),
                ("occurrences", models.PositiveIntegerField(default=1)),
                ("confidence_boost", models.DecimalField(decimal_places=2, default=0.1, max_digits=4)),
                ("last_seen", models.DateField(blank=True, null=True)),
            ],
            options={"unique_together": {("merchant", "amount", "cadence_days")}},
        ),
    ]
