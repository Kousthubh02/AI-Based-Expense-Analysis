from __future__ import annotations

import json
import logging
import tempfile

from django.http import JsonResponse
from rest_framework import generics, status
from rest_framework.exceptions import ValidationError
from rest_framework.parsers import FormParser, MultiPartParser
from rest_framework.views import APIView

from .models import CategorizationRule
from .serializers import CategorizationRuleSerializer, RuleInputSerializer
from .services import RuleSpec, categorize_transactions, load_transactions, validate_statement_age

logger = logging.getLogger(__name__)


def _parse_rules_payload(payload) -> list[RuleSpec]:
    if not payload:
        return []
    if isinstance(payload, str):
        try:
            payload = json.loads(payload)
        except json.JSONDecodeError as exc:
            raise ValueError("rules must be valid JSON.") from exc
    if not isinstance(payload, list):
        raise ValueError("rules must be a list.")
    serializer = RuleInputSerializer(data=payload, many=True)
    serializer.is_valid(raise_exception=True)
    rules: list[RuleSpec] = []
    for item in serializer.validated_data:
        ranges = []
        for range_item in item.get("ranges") or []:
            ranges.append(
                (
                    range_item.get("min_amount"),
                    range_item.get("max_amount"),
                )
            )
        rules.append(
            RuleSpec(
                vendor_keyword=item["vendor_keyword"],
                category=item["category"],
                amount=item.get("amount"),
                match_type=item.get("match_type", "exact"),
                tolerance=item.get("tolerance"),
                ranges=ranges,
                priority=item.get("priority", 100),
                is_active=item.get("is_active", True),
            )
        )
    return rules


def _load_persisted_rules() -> list[RuleSpec]:
    rules: list[RuleSpec] = []
    for rule in (
        CategorizationRule.objects.filter(is_active=True)
        .prefetch_related("ranges")
        .order_by("priority", "id")
    ):
        ranges = []
        for range_item in rule.ranges.all():
            ranges.append((range_item.min_amount, range_item.max_amount))
        rules.append(
            RuleSpec(
                vendor_keyword=rule.vendor_keyword,
                category=rule.category,
                amount=rule.amount,
                match_type=rule.match_type,
                tolerance=rule.tolerance,
                ranges=ranges,
                priority=rule.priority,
                is_active=rule.is_active,
            )
        )
    return rules


class StatementUploadView(APIView):
    parser_classes = [MultiPartParser, FormParser]

    def post(self, request, *args, **kwargs):
        upload = request.FILES.get("file")
        if not upload:
            return JsonResponse(
                {"error": "file is required"}, status=status.HTTP_400_BAD_REQUEST
            )

        suffix = "." + upload.name.split(".")[-1].lower() if "." in upload.name else ""
        with tempfile.NamedTemporaryFile(delete=True, suffix=suffix) as tmp:
            for chunk in upload.chunks():
                tmp.write(chunk)
            tmp.flush()

            try:
                request_rules = _parse_rules_payload(request.data.get("rules"))
                persisted_rules = _load_persisted_rules()
                rules = request_rules + persisted_rules
                transactions = load_transactions(tmp.name)
                validate_statement_age(transactions)
                include_details = str(request.data.get("include_details", "")).lower() in {"1", "true", "yes"}
                summary = categorize_transactions(transactions, rules=rules, include_details=include_details)
                min_date = min(txn.txn_date for txn in transactions)
                max_date = max(txn.txn_date for txn in transactions)
            except (ValueError, ValidationError) as exc:
                logger.exception("Statement processing failed")
                return JsonResponse({"error": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
            except Exception:
                logger.exception("Unexpected error while processing statement")
                return JsonResponse(
                    {"error": "internal_error", "detail": "Statement processing failed."},
                    status=status.HTTP_500_INTERNAL_SERVER_ERROR,
                )

        return JsonResponse(
            {
                "statement_period": {
                    "start": min_date.isoformat(),
                    "end": max_date.isoformat(),
                },
                "categories": summary["totals"],
                "needs_total": summary["needs_total"],
                "wants_total": summary["wants_total"],
            },
            status=status.HTTP_200_OK,
        )


class RuleListCreateView(generics.ListCreateAPIView):
    queryset = CategorizationRule.objects.all().order_by("priority", "id")
    serializer_class = CategorizationRuleSerializer


class RuleDetailView(generics.RetrieveUpdateDestroyAPIView):
    queryset = CategorizationRule.objects.all()
    serializer_class = CategorizationRuleSerializer
