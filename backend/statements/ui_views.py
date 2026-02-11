from __future__ import annotations

import hashlib
import re
from decimal import Decimal
import tempfile
from urllib.parse import urlencode

from django.contrib import messages
from django.shortcuts import get_object_or_404, redirect, render
from django.conf import settings

from .forms import CategorizationRuleForm, StatementUploadForm
from .models import CategorizationRule, CategorizationRuleRange
from .services import RuleSpec, categorize_transactions, load_transactions, validate_statement_age


def _category_choices() -> list[tuple[str, str]]:
    keywords = getattr(settings, "CATEGORY_KEYWORDS", {})
    categories = set(keywords.keys())
    for rule in CategorizationRule.objects.all():
        categories.add(rule.category)
    return [(c, c) for c in sorted(categories)]


def _guess_merchant(description: str) -> str:
    normalized = description.lower()
    for token in ["swiggy", "zomato", "starbucks", "netflix", "amazon", "meesho"]:
        if token in normalized:
            return token
    words = re.findall(r"[a-z]{3,}", normalized)
    noise = {"upi", "pay", "okax", "okic", "ybl", "ibl", "cr", "dr"}
    for word in reversed(words):
        if word not in noise:
            return word
    return ""


def _suggest_category(description: str) -> str:
    text = description.lower()
    food_terms = {"swiggy", "zomato", "starbucks", "eatclub", "dominos", "mcdonald"}
    if any(term in text for term in food_terms):
        return "food"

    keywords = getattr(settings, "CATEGORY_KEYWORDS", {})
    for category, terms in keywords.items():
        if any(term.lower() in text for term in terms):
            return category
    return ""


def _extract_account(description: str) -> str:
    match = re.search(r"@([a-z0-9._-]+)", description.lower())
    return match.group(1) if match else ""


def _txn_id(date_str: str, description: str, amount: float) -> str:
    base = f"{date_str}|{description}|{amount:.2f}"
    return hashlib.md5(base.encode("utf-8")).hexdigest()[:10]


def _build_rule_prefill_url(
    description: str,
    amount: float,
    suggested_category: str,
    account: str,
    quick_category: bool = False,
) -> str:
    vendor = _guess_merchant(description)
    params = {
        "prefill_vendor": vendor,
        "prefill_amount": f"{amount:.2f}",
        "prefill_category": suggested_category,
        "prefill_desc": description,
        "prefill_account": account,
        "prefill_txn_type": "debit",
    }
    if quick_category:
        params["focus_category"] = "1"
    filtered = {key: value for key, value in params.items() if value}
    return f"/rules/?{urlencode(filtered)}"


def dashboard(request):
    upload_form = StatementUploadForm()
    results = None
    if request.method == "POST":
        upload_form = StatementUploadForm(request.POST, request.FILES)
        if upload_form.is_valid():
            uploaded = upload_form.cleaned_data["file"]
            try:
                suffix = "." + uploaded.name.split(".")[-1].lower() if "." in uploaded.name else ""
                with tempfile.NamedTemporaryFile(delete=True, suffix=suffix) as tmp:
                    for chunk in uploaded.chunks():
                        tmp.write(chunk)
                    tmp.flush()
                    transactions = load_transactions(tmp.name)
                validate_statement_age(transactions)
                rules = []
                for rule in (
                    CategorizationRule.objects.filter(is_active=True)
                    .prefetch_related("ranges")
                    .order_by("priority", "id")
                ):
                    ranges = [(r.min_amount, r.max_amount) for r in rule.ranges.all()]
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
                summary = categorize_transactions(transactions, rules=rules, include_details=True)
                min_date = min(txn.txn_date for txn in transactions)
                max_date = max(txn.txn_date for txn in transactions)
                uncategorized_transactions = []
                for detail in summary.get("details", []):
                    if detail.get("category") != "uncategorized":
                        continue
                    description = detail.get("description", "")
                    amount = float(detail.get("amount", 0.0))
                    date_str = detail.get("date", "")
                    suggested = _suggest_category(description)
                    account = _extract_account(description)
                    uncategorized_transactions.append(
                        {
                            "txn_id": _txn_id(date_str, description, amount),
                            "date": date_str,
                            "description": description,
                            "merchant": _guess_merchant(description),
                            "category": "uncategorized",
                            "amount": amount,
                            "account": account or "-",
                            "txn_type": "debit",
                            "suggested_category": suggested or "-",
                            "categorize_url": _build_rule_prefill_url(
                                description, amount, suggested, account, quick_category=True
                            ),
                            "make_rule_url": _build_rule_prefill_url(
                                description, amount, suggested, account, quick_category=False
                            ),
                        }
                    )
                results = {
                    "statement_period": {"start": min_date, "end": max_date},
                    "categories": summary["totals"],
                    "needs_total": summary["needs_total"],
                    "wants_total": summary["wants_total"],
                    "uncategorized_transactions": uncategorized_transactions,
                    "uncategorized_count": len(uncategorized_transactions),
                    "uncategorized_total": round(
                        sum(txn["amount"] for txn in uncategorized_transactions), 2
                    ),
                }
            except Exception as exc:
                messages.error(request, f"Failed to process statement: {exc}")
    return render(
        request,
        "dashboard.html",
        {"upload_form": upload_form, "results": results},
    )


def rule_list(request):
    category_choices = _category_choices()
    if request.method == "POST":
        form = CategorizationRuleForm(request.POST, category_choices=category_choices)
        if form.is_valid():
            category = form.cleaned_data["category"]
            amount = form.cleaned_data.get("amount")
            if amount is not None and amount < 0:
                amount = abs(amount)
            rule = CategorizationRule.objects.create(
                name="",
                vendor_keyword=form.cleaned_data["vendor_keyword"],
                category=category,
                amount=amount,
                match_type=CategorizationRule.MATCH_EXACT,
                tolerance=None,
                priority=100,
                is_active=form.cleaned_data.get("is_active", True),
            )
            min_amount = form.cleaned_data.get("min_amount")
            max_amount = form.cleaned_data.get("max_amount")
            if rule.amount is None and (min_amount is not None or max_amount is not None):
                CategorizationRuleRange.objects.create(
                    rule=rule, min_amount=min_amount, max_amount=max_amount
                )
            messages.success(request, "Rule created.")
            return redirect("ui-rules")
    else:
        initial = {}
        prefill_vendor = (request.GET.get("prefill_vendor") or "").strip()
        prefill_amount = (request.GET.get("prefill_amount") or "").strip()
        prefill_category = (request.GET.get("prefill_category") or "").strip()
        prefill_min = (request.GET.get("prefill_min") or "").strip()
        prefill_max = (request.GET.get("prefill_max") or "").strip()

        if prefill_vendor:
            initial["vendor_keyword"] = prefill_vendor
        if prefill_amount:
            initial["amount"] = prefill_amount
        if prefill_min:
            initial["min_amount"] = prefill_min
        if prefill_max:
            initial["max_amount"] = prefill_max
        if prefill_category:
            allowed_categories = {value for value, _ in category_choices}
            if prefill_category in allowed_categories:
                initial["category"] = prefill_category
            else:
                initial["category"] = "__new__"
                initial["new_category"] = prefill_category

        form = CategorizationRuleForm(initial=initial, category_choices=category_choices)

    rules = CategorizationRule.objects.all().order_by("priority", "id")
    return render(request, "rules.html", {"form": form, "rules": rules})


def rule_edit(request, pk: int):
    rule = get_object_or_404(CategorizationRule, pk=pk)
    if request.method == "POST":
        form = CategorizationRuleForm(request.POST, category_choices=_category_choices())
        if form.is_valid():
            rule.vendor_keyword = form.cleaned_data["vendor_keyword"]
            rule.category = form.cleaned_data["category"]
            rule.is_active = form.cleaned_data.get("is_active", True)
            rule.match_type = CategorizationRule.MATCH_EXACT
            rule.tolerance = None
            rule.priority = 100
            amount = form.cleaned_data.get("amount")
            if amount is not None and amount < 0:
                amount = abs(amount)
            rule.amount = amount
            rule.save()
            rule.ranges.all().delete()
            min_amount = form.cleaned_data.get("min_amount")
            max_amount = form.cleaned_data.get("max_amount")
            if rule.amount is None and (min_amount is not None or max_amount is not None):
                CategorizationRuleRange.objects.create(
                    rule=rule, min_amount=min_amount, max_amount=max_amount
                )
            messages.success(request, "Rule updated.")
            return redirect("ui-rules")
    else:
        range_obj = rule.ranges.first()
        initial = {
            "vendor_keyword": rule.vendor_keyword,
            "category": rule.category,
            "amount": rule.amount,
            "min_amount": range_obj.min_amount if range_obj else None,
            "max_amount": range_obj.max_amount if range_obj else None,
            "is_active": rule.is_active,
        }
        form = CategorizationRuleForm(
            initial=initial, category_choices=_category_choices()
        )
    return render(request, "rule_edit.html", {"form": form, "rule": rule})


def rule_delete(request, pk: int):
    rule = get_object_or_404(CategorizationRule, pk=pk)
    if request.method == "POST":
        rule.delete()
        messages.success(request, "Rule deleted.")
        return redirect("ui-rules")
    return render(request, "rule_delete.html", {"rule": rule})
