from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
import re
from typing import Iterable

from django.conf import settings


NOISE_WORDS = {
    "upi",
    "imps",
    "neft",
    "rtgs",
    "debit",
    "credit",
    "txn",
    "ref",
    "transfer",
    "payment",
    "pay",
}


def _normalize_text(value: str) -> str:
    lowered = "".join(ch.lower() if ch.isalnum() or ch.isspace() else " " for ch in value)
    return " ".join(lowered.split())


def normalize_description(value: str) -> list[str]:
    normalized = _normalize_text(value)
    tokens = [t for t in normalized.split() if t and t not in NOISE_WORDS]
    expanded: list[str] = []
    seen: set[str] = set()
    for token in tokens:
        if token not in seen:
            expanded.append(token)
            seen.add(token)
        # Add alpha-only sub tokens from mixed alphanumeric strings (e.g., "meesho1onlin")
        for part in re.findall(r"[a-z]+", token):
            if part and part not in NOISE_WORDS and part not in seen:
                expanded.append(part)
                seen.add(part)
    return expanded


def normalize_merchant(value: str) -> str:
    normalized = _normalize_text(value).replace(" ", "")
    aliases = getattr(settings, "MERCHANT_ALIASES", {})
    return aliases.get(normalized, normalized)


def amount_to_cents(amount: Decimal | float | int | None) -> int | None:
    if amount is None:
        return None
    return int(Decimal(str(amount)) * 100)


@dataclass(frozen=True)
class Rule:
    rule_id: str
    keywords: tuple[str, ...]
    category: str
    priority: int = 100
    confidence: float = 0.7
    amount_exact: int | None = None
    amount_min: int | None = None
    amount_max: int | None = None


@dataclass(frozen=True)
class RuleMatch:
    category: str
    confidence: float
    matched_keywords: list[str]
    matched_amount: str | None
    reason: str
    rule_id: str


@dataclass
class RecurringPattern:
    merchant: str
    amount_cents: int
    cadence_days: int
    occurrences: int
    confidence_boost: float = 0.1


@dataclass
class RuleIndex:
    keyword_index: dict[str, list[Rule]] = field(default_factory=dict)
    exact_amount_index: dict[int, list[Rule]] = field(default_factory=dict)
    range_rules: list[Rule] = field(default_factory=list)
    no_keyword_rules: list[Rule] = field(default_factory=list)

    def add(self, rule: Rule) -> None:
        if rule.amount_exact is not None:
            self.exact_amount_index.setdefault(rule.amount_exact, []).append(rule)
        elif rule.amount_min is not None or rule.amount_max is not None:
            self.range_rules.append(rule)
        if rule.keywords:
            for keyword in rule.keywords:
                self.keyword_index.setdefault(keyword, []).append(rule)
        else:
            self.no_keyword_rules.append(rule)

    def candidates(self, tokens: list[str], amount_cents: int | None, merchant_norm: str | None = None) -> set[Rule]:
        candidates: set[Rule] = set()
        for token in tokens:
            for rule in self.keyword_index.get(token, []):
                candidates.add(rule)
        if merchant_norm:
            for keyword, rules in self.keyword_index.items():
                if keyword and keyword in merchant_norm:
                    for rule in rules:
                        candidates.add(rule)
        if amount_cents is not None:
            for rule in self.exact_amount_index.get(amount_cents, []):
                candidates.add(rule)
        for rule in self.range_rules:
            candidates.add(rule)
        for rule in self.no_keyword_rules:
            candidates.add(rule)
        return candidates


class RuleEngine:
    def __init__(self, rules: Iterable[Rule], threshold: float = 0.55):
        self.rules = sorted(rules, key=lambda r: r.priority)
        self.threshold = threshold
        self.index = RuleIndex()
        for rule in self.rules:
            self.index.add(rule)
        self.recurring: dict[tuple[str, int], RecurringPattern] = {}

    def detect_recurring(self, transactions: list[tuple[date, str, Decimal]]) -> None:
        bucket: dict[tuple[str, int], list[date]] = {}
        for txn_date, description, amount in transactions:
            merchant = normalize_merchant(description)
            amount_cents = amount_to_cents(amount)
            if amount_cents is None:
                continue
            bucket.setdefault((merchant, amount_cents), []).append(txn_date)

        for (merchant, amount_cents), dates in bucket.items():
            if len(dates) < 3:
                continue
            dates = sorted(dates)
            intervals = [(dates[i] - dates[i - 1]).days for i in range(1, len(dates))]
            avg = sum(intervals) / len(intervals)
            cadence = None
            for target in (7, 14, 30):
                if abs(avg - target) <= 2:
                    cadence = target
                    break
            if cadence:
                self.recurring[(merchant, amount_cents)] = RecurringPattern(
                    merchant=merchant,
                    amount_cents=amount_cents,
                    cadence_days=cadence,
                    occurrences=len(dates),
                    confidence_boost=0.12,
                )

    def _score_rule(
        self,
        rule: Rule,
        tokens: list[str],
        amount_cents: int | None,
        merchant_norm: str,
    ) -> RuleMatch | None:
        matched_keywords: list[str] = []
        keyword_score = 0.0
        if rule.keywords:
            for keyword in rule.keywords:
                if keyword in tokens or keyword in merchant_norm:
                    matched_keywords.append(keyword)
            # Treat keyword list as OR: any match is enough.
            keyword_score = 1.0 if matched_keywords else 0.0
        amount_score = 0.0
        matched_amount = None
        if amount_cents is not None:
            if rule.amount_exact is not None and amount_cents == rule.amount_exact:
                amount_score = 1.0
                matched_amount = "exact"
            elif rule.amount_min is not None or rule.amount_max is not None:
                lower_ok = rule.amount_min is None or amount_cents >= rule.amount_min
                upper_ok = rule.amount_max is None or amount_cents <= rule.amount_max
                if lower_ok and upper_ok:
                    amount_score = 0.8
                    matched_amount = "range"
        base = 0.0
        has_keyword_rule = bool(rule.keywords)
        has_amount_rule = rule.amount_exact is not None or rule.amount_min is not None or rule.amount_max is not None
        # AND logic: if both keyword and amount are defined, require both to match
        if has_keyword_rule and has_amount_rule:
            if keyword_score == 0.0 or amount_score == 0.0:
                return None
            base = 0.6 * keyword_score + 0.4 * amount_score
        elif has_keyword_rule:
            if keyword_score == 0.0:
                return None
            # Keyword-only rules should outrank amount-only fallbacks.
            base = 0.9 * keyword_score
        elif has_amount_rule:
            if amount_score == 0.0:
                return None
            # Amount-only rules are valid but slightly lower confidence than keyword rules.
            base = 0.7 * amount_score
        confidence = min(1.0, rule.confidence * base + 0.15)
        if not matched_keywords and amount_score == 0:
            return None
        reason = []
        if matched_keywords:
            reason.append(f"keywords: {', '.join(matched_keywords)}")
        if matched_amount:
            reason.append(f"amount: {matched_amount}")
        return RuleMatch(
            category=rule.category,
            confidence=confidence,
            matched_keywords=matched_keywords,
            matched_amount=matched_amount,
            reason="; ".join(reason) if reason else "partial match",
            rule_id=rule.rule_id,
        )

    def classify(self, txn_date: date, description: str, amount: Decimal) -> RuleMatch | None:
        tokens = normalize_description(description)
        merchant_norm = normalize_merchant(description)
        amount_cents = amount_to_cents(amount)

        candidates = self.index.candidates(tokens, amount_cents, merchant_norm)
        best_match: RuleMatch | None = None
        def sort_key(rule: Rule):
            has_keywords = 0 if rule.keywords else 1
            has_amount = 0 if (rule.amount_exact is not None or rule.amount_min is not None or rule.amount_max is not None) else 1
            return (rule.priority, has_keywords, has_amount)

        for rule in sorted(candidates, key=sort_key):
            match = self._score_rule(rule, tokens, amount_cents, merchant_norm)
            if not match:
                continue
            confidence = match.confidence
            recurring = self.recurring.get((merchant_norm, amount_cents or 0))
            if recurring:
                confidence = min(1.0, confidence + recurring.confidence_boost)
                match = RuleMatch(
                    category=match.category,
                    confidence=confidence,
                    matched_keywords=match.matched_keywords,
                    matched_amount=match.matched_amount,
                    reason=f"{match.reason}; recurring every ~{recurring.cadence_days} days",
                    rule_id=match.rule_id,
                )
            if best_match is None or match.confidence > best_match.confidence:
                best_match = match

        if best_match and best_match.confidence >= self.threshold:
            return best_match
        return None
