from __future__ import annotations

from decimal import Decimal

from rest_framework import serializers

from .models import CategorizationRule, CategorizationRuleRange


class CategorizationRuleRangeSerializer(serializers.ModelSerializer):
    class Meta:
        model = CategorizationRuleRange
        fields = ["id", "min_amount", "max_amount"]
        read_only_fields = ["id"]

    def validate(self, attrs):
        min_amount = attrs.get("min_amount")
        max_amount = attrs.get("max_amount")
        if min_amount is None and max_amount is None:
            raise serializers.ValidationError("min_amount or max_amount is required.")
        if min_amount is not None and Decimal(min_amount) < 0:
            raise serializers.ValidationError("min_amount must be non-negative.")
        if max_amount is not None and Decimal(max_amount) < 0:
            raise serializers.ValidationError("max_amount must be non-negative.")
        if min_amount is not None and max_amount is not None:
            if Decimal(min_amount) > Decimal(max_amount):
                raise serializers.ValidationError("min_amount must be <= max_amount.")
        return attrs


class CategorizationRuleSerializer(serializers.ModelSerializer):
    vendor_keyword = serializers.CharField(required=False, allow_blank=True)
    ranges = CategorizationRuleRangeSerializer(many=True, required=False)

    class Meta:
        model = CategorizationRule
        fields = [
            "id",
            "name",
            "vendor_keyword",
            "category",
            "amount",
            "match_type",
            "tolerance",
            "ranges",
            "priority",
            "is_active",
            "created_at",
            "updated_at",
        ]
        read_only_fields = ["id", "created_at", "updated_at"]

    def validate(self, attrs):
        vendor_keyword = attrs.get("vendor_keyword", getattr(self.instance, "vendor_keyword", ""))
        ranges = attrs.get("ranges", None)
        amount = attrs.get("amount", None)
        match_type = attrs.get("match_type", CategorizationRule.MATCH_EXACT)
        tolerance = attrs.get("tolerance", None)

        if not vendor_keyword:
            if not amount and not ranges:
                raise serializers.ValidationError("vendor_keyword is required unless amount or ranges are provided.")

        if amount is None:
            attrs["match_type"] = CategorizationRule.MATCH_EXACT
            attrs["tolerance"] = None
            return attrs

        if match_type == CategorizationRule.MATCH_TOLERANCE:
            if tolerance is None:
                raise serializers.ValidationError("tolerance is required when match_type is tolerance.")
            if Decimal(tolerance) < 0:
                raise serializers.ValidationError("tolerance must be non-negative.")
        else:
            if tolerance is not None:
                raise serializers.ValidationError("tolerance is not allowed when match_type is exact.")

        return attrs

    def create(self, validated_data):
        ranges_data = validated_data.pop("ranges", [])
        rule = super().create(validated_data)
        for item in ranges_data:
            CategorizationRuleRange.objects.create(rule=rule, **item)
        return rule

    def update(self, instance, validated_data):
        ranges_data = validated_data.pop("ranges", None)
        rule = super().update(instance, validated_data)
        if ranges_data is not None:
            instance.ranges.all().delete()
            for item in ranges_data:
                CategorizationRuleRange.objects.create(rule=rule, **item)
        return rule


class RuleInputSerializer(serializers.Serializer):
    name = serializers.CharField(required=False, allow_blank=True, max_length=120)
    vendor_keyword = serializers.CharField(required=False, allow_blank=True)
    category = serializers.CharField()
    amount = serializers.DecimalField(max_digits=12, decimal_places=2, required=False)
    match_type = serializers.ChoiceField(
        choices=[CategorizationRule.MATCH_EXACT, CategorizationRule.MATCH_TOLERANCE],
        required=False,
        default=CategorizationRule.MATCH_EXACT,
    )
    tolerance = serializers.DecimalField(max_digits=12, decimal_places=2, required=False)
    ranges = CategorizationRuleRangeSerializer(many=True, required=False)
    priority = serializers.IntegerField(required=False, default=0)
    is_active = serializers.BooleanField(required=False, default=True)

    def validate(self, attrs):
        vendor_keyword = attrs.get("vendor_keyword", "")
        amount = attrs.get("amount", None)
        match_type = attrs.get("match_type", CategorizationRule.MATCH_EXACT)
        tolerance = attrs.get("tolerance", None)

        ranges = attrs.get("ranges")
        if not vendor_keyword:
            if not amount and not ranges:
                raise serializers.ValidationError("vendor_keyword is required unless amount or ranges are provided.")

        ranges = attrs.get("ranges")
        if ranges:
            return attrs

        if amount is None:
            attrs["match_type"] = CategorizationRule.MATCH_EXACT
            attrs["tolerance"] = None
            return attrs

        if match_type == CategorizationRule.MATCH_TOLERANCE:
            if tolerance is None:
                raise serializers.ValidationError("tolerance is required when match_type is tolerance.")
            if Decimal(tolerance) < 0:
                raise serializers.ValidationError("tolerance must be non-negative.")
        else:
            if tolerance is not None:
                raise serializers.ValidationError("tolerance is not allowed when match_type is exact.")

        return attrs
