from django.db import models


class CategorizationRule(models.Model):
    MATCH_EXACT = "exact"
    MATCH_TOLERANCE = "tolerance"

    MATCH_TYPES = [
        (MATCH_EXACT, "Exact"),
        (MATCH_TOLERANCE, "Tolerance"),
    ]

    name = models.CharField(max_length=120, blank=True)
    vendor_keyword = models.CharField(max_length=200, blank=True, default="")
    category = models.CharField(max_length=80)
    amount = models.DecimalField(max_digits=12, decimal_places=2, null=True, blank=True)
    match_type = models.CharField(max_length=20, choices=MATCH_TYPES, default=MATCH_EXACT)
    tolerance = models.DecimalField(max_digits=12, decimal_places=2, null=True, blank=True)
    priority = models.PositiveIntegerField(default=100)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["priority", "id"]

    def __str__(self) -> str:
        return f"{self.vendor_keyword} -> {self.category}"


class CategorizationRuleRange(models.Model):
    rule = models.ForeignKey(
        CategorizationRule, on_delete=models.CASCADE, related_name="ranges"
    )
    min_amount = models.DecimalField(
        max_digits=12, decimal_places=2, null=True, blank=True
    )
    max_amount = models.DecimalField(
        max_digits=12, decimal_places=2, null=True, blank=True
    )

    class Meta:
        ordering = ["id"]

    def __str__(self) -> str:
        return f"{self.rule_id}: {self.min_amount}-{self.max_amount}"


class CategoryCorrection(models.Model):
    merchant = models.CharField(max_length=200)
    amount = models.DecimalField(max_digits=12, decimal_places=2, null=True, blank=True)
    suggested_category = models.CharField(max_length=80)
    count = models.PositiveIntegerField(default=1)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        unique_together = ("merchant", "amount", "suggested_category")

    def __str__(self) -> str:
        return f"{self.merchant} -> {self.suggested_category} ({self.count})"


class RecurringPattern(models.Model):
    merchant = models.CharField(max_length=200)
    amount = models.DecimalField(max_digits=12, decimal_places=2)
    cadence_days = models.PositiveIntegerField()
    occurrences = models.PositiveIntegerField(default=1)
    confidence_boost = models.DecimalField(max_digits=4, decimal_places=2, default=0.10)
    last_seen = models.DateField(null=True, blank=True)

    class Meta:
        unique_together = ("merchant", "amount", "cadence_days")

    def __str__(self) -> str:
        return f"{self.merchant} {self.amount} every {self.cadence_days} days"
