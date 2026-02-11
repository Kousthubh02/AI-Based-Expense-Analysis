from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Iterable

import pandas as pd
import pdfplumber
from dateutil import parser as date_parser
from dateutil.relativedelta import relativedelta
from django.conf import settings
from .models import CategoryCorrection, RecurringPattern as RecurringPatternModel
from .rule_engine import Rule, RuleEngine, RuleMatch, amount_to_cents, normalize_description, normalize_merchant

logger = logging.getLogger(__name__)

DATE_COLUMNS = ["date", "transaction date", "posted date", "value date"]
DESC_COLUMNS = ["description", "narration", "merchant", "details", "transaction details"]
AMOUNT_COLUMNS = ["amount", "amt", "debit", "withdrawal", "spent", "withdrawal (dr)"]
CREDIT_COLUMNS = ["credit", "deposit", "deposit (cr)"]


@dataclass(frozen=True)
class Transaction:
    txn_date: date
    description: str
    amount: Decimal


@dataclass(frozen=True)
class RuleSpec:
    vendor_keyword: str
    category: str
    amount: Decimal | None
    match_type: str
    tolerance: Decimal | None
    ranges: list[tuple[Decimal | None, Decimal | None]]
    priority: int = 100
    is_active: bool = True


def _normalize_column(name: str) -> str:
    return re.sub(r"\s+", " ", name.strip().lower())


def _find_column(columns: Iterable[str], candidates: Iterable[str]) -> str | None:
    normalized = {_normalize_column(col): col for col in columns}
    for candidate in candidates:
        candidate_norm = _normalize_column(candidate)
        for key, original in normalized.items():
            if key == candidate_norm or candidate_norm in key:
                return original
    return None


def _clean_amount(value: str | float | int | None) -> Decimal | None:
    if value is None:
        return None
    if isinstance(value, (int, float)):
        return Decimal(str(value))
    raw = str(value).strip()
    if not raw:
        return None
    negative = False
    if raw.startswith("(") and raw.endswith(")"):
        negative = True
        raw = raw[1:-1]
    raw = raw.replace(",", "")
    raw = re.sub(r"[^0-9.\-]", "", raw)
    if raw in {"", "-", "."}:
        return None
    amount = Decimal(raw)
    if negative:
        amount = -amount
    return amount


def _parse_date(value: str | None) -> date | None:
    if value is None:
        return None
    raw = str(value).strip()
    if not raw:
        return None
    try:
        parsed = date_parser.parse(raw, fuzzy=True, dayfirst=True)
        return parsed.date()
    except (ValueError, TypeError):
        return None


def _coerce_dataframe(df: pd.DataFrame) -> list[Transaction]:
    if df.empty:
        return []

    date_col = _find_column(df.columns, DATE_COLUMNS)
    desc_col = _find_column(df.columns, DESC_COLUMNS)
    amount_col = _find_column(df.columns, AMOUNT_COLUMNS)
    credit_col = _find_column(df.columns, CREDIT_COLUMNS)
    withdrawal_only = False
    if amount_col:
        amount_col_norm = _normalize_column(amount_col)
        withdrawal_only = "withdrawal" in amount_col_norm or "debit" in amount_col_norm

    if not date_col or not desc_col:
        raise ValueError("Could not identify date or description column in statement.")

    transactions: list[Transaction] = []
    for _, row in df.iterrows():
        txn_date = _parse_date(row.get(date_col))
        description = str(row.get(desc_col) or "").strip()

        amount = None
        if amount_col:
            amount = _clean_amount(row.get(amount_col))
        if amount is None and credit_col and not withdrawal_only:
            amount = _clean_amount(row.get(credit_col))
        if amount is None:
            continue

        if txn_date and description:
            transactions.append(Transaction(txn_date=txn_date, description=description, amount=amount))

    return transactions


def _read_csv(file_path: str) -> pd.DataFrame:
    df = pd.read_csv(file_path, dtype=str)
    df.columns = [str(col).strip() for col in df.columns]
    return df


def _extract_pdf_tables(file_path: str) -> pd.DataFrame:
    tables: list[pd.DataFrame] = []
    table_settings = {
        "vertical_strategy": "lines",
        "horizontal_strategy": "lines",
        "intersection_tolerance": 5,
        "snap_tolerance": 3,
        "join_tolerance": 3,
    }
    with pdfplumber.open(file_path) as pdf:
        for page_index, page in enumerate(pdf.pages, start=1):
            extracted_tables = page.extract_tables(table_settings=table_settings) or []
            if not extracted_tables:
                fallback = page.extract_table()
                if fallback:
                    extracted_tables = [fallback]
            for extracted in extracted_tables:
                if not extracted or len(extracted) < 2:
                    continue
                header, rows = _normalize_table_rows(extracted[0], extracted[1:])
                if not any(header):
                    continue
                df = pd.DataFrame(rows, columns=header)
                df = _align_table_to_schema(df)
                logger.info(
                    "PDF table extracted (page=%s) columns=%s rows=%s",
                    page_index,
                    list(df.columns),
                    len(df),
                )
                tables.append(df)

    if not tables:
        logger.info("No PDF tables detected; falling back to text parsing.")
        word_df = _extract_pdf_text_rows(file_path)
        return _normalize_statement_rows(word_df)

    combined = pd.concat(tables, ignore_index=True, axis=0)
    combined.columns = [str(col).strip() for col in combined.columns]
    logger.info("PDF tables combined count=%s", len(tables))
    normalized = _normalize_statement_rows(combined)
    word_df = _extract_pdf_text_rows(file_path)
    if len(word_df) > len(normalized):
        logger.info(
            "PDF word-level parse larger than tables (%s > %s); using word-level.",
            len(word_df),
            len(normalized),
        )
        return _normalize_statement_rows(word_df)
    if len(normalized) < 5:
        logger.info(
            "PDF tables too small (%s rows); using word-level fallback.",
            len(normalized),
        )
        return _normalize_statement_rows(word_df)
    return normalized


def _normalize_table_rows(
    header: list[str | None], rows: list[list[str | None]]
) -> tuple[list[str], list[list[str | None]]]:
    safe_header = _canonicalize_header(header)
    max_len = max([len(safe_header)] + [len(row) for row in rows])
    if len(safe_header) < max_len:
        for idx in range(len(safe_header), max_len):
            safe_header.append(f"col_{idx+1}")
    normalized_rows: list[list[str | None]] = []
    for row in rows:
        row_list = list(row)
        if len(row_list) < max_len:
            row_list.extend([None] * (max_len - len(row_list)))
        elif len(row_list) > max_len:
            row_list = row_list[:max_len]
        normalized_rows.append(row_list)
    return safe_header, normalized_rows


def _canonicalize_header(header: list[str | None]) -> list[str]:
    cleaned = []
    for idx, col in enumerate(header, start=1):
        value = str(col).strip() if col is not None else ""
        cleaned.append(value if value else f"col_{idx}")
    return _ensure_unique_headers(cleaned)


def _ensure_unique_headers(headers: list[str]) -> list[str]:
    counts: dict[str, int] = {}
    unique: list[str] = []
    for header in headers:
        key = header or "col"
        if key not in counts:
            counts[key] = 1
            unique.append(key)
        else:
            counts[key] += 1
            unique.append(f"{key}__{counts[key]}")
    return unique


def _align_table_to_schema(df: pd.DataFrame) -> pd.DataFrame:
    schema = [
        "DATE",
        "NARRATION",
        "CHQ.NO.",
        "WITHDRAWAL (DR)",
        "DEPOSIT (CR)",
        "BALANCE",
    ]
    df = df.copy()
    columns = list(df.columns)
    if len(columns) < len(schema):
        for idx in range(len(columns), len(schema)):
            df[f"_pad_{idx+1}"] = None
            columns.append(f"_pad_{idx+1}")
    if len(columns) > len(schema):
        columns = columns[: len(schema)]
    df = df[columns]
    df.columns = schema
    return df


def _extract_pdf_text_rows(file_path: str) -> pd.DataFrame:
    rows: list[list[str | None]] = []
    date_pattern = re.compile(r"^(\d{2}-\d{2}-\d{4})\s+(.*)$")
    amount_pattern = re.compile(r"((?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d{2})?)")

    with pdfplumber.open(file_path) as pdf:
        header_withdrawal_x = header_deposit_x = header_balance_x = None
        for page in pdf.pages:
            words = page.extract_words(x_tolerance=2, y_tolerance=2, keep_blank_chars=False) or []
            rows_by_y: dict[float, list[dict]] = {}
            for word in words:
                key = round(word.get("top", 0.0), 1)
                rows_by_y.setdefault(key, []).append(word)
            for row_words in (sorted(row, key=lambda w: w.get("x0", 0.0)) for _, row in sorted(rows_by_y.items())):
                texts = [w.get("text", "").upper() for w in row_words]
                if "WITHDRAWAL" in texts and "DEPOSIT" in texts and "BALANCE" in texts:
                    for w in row_words:
                        text = w.get("text", "").upper()
                        if text.startswith("WITHDRAWAL"):
                            header_withdrawal_x = w.get("x0")
                        if text.startswith("DEPOSIT"):
                            header_deposit_x = w.get("x0")
                        if text.startswith("BALANCE"):
                            header_balance_x = w.get("x0")
                    break
            if header_withdrawal_x is not None:
                break

        for page in pdf.pages:
            words = page.extract_words(x_tolerance=2, y_tolerance=2, keep_blank_chars=False) or []
            if not words:
                continue

            rows_by_y: dict[float, list[dict]] = {}
            for word in words:
                key = round(word.get("top", 0.0), 1)
                rows_by_y.setdefault(key, []).append(word)

            row_words_list = [
                sorted(row, key=lambda w: w.get("x0", 0.0))
                for _, row in sorted(rows_by_y.items(), key=lambda item: item[0])
            ]

            withdrawal_x = header_withdrawal_x
            deposit_x = header_deposit_x
            balance_x = header_balance_x
            if withdrawal_x is None:
                for row_words in row_words_list:
                    texts = [w.get("text", "").upper() for w in row_words]
                    if "WITHDRAWAL" in texts and "DEPOSIT" in texts and "BALANCE" in texts:
                        for w in row_words:
                            text = w.get("text", "").upper()
                            if text.startswith("WITHDRAWAL"):
                                withdrawal_x = w.get("x0")
                            if text.startswith("DEPOSIT"):
                                deposit_x = w.get("x0")
                            if text.startswith("BALANCE"):
                                balance_x = w.get("x0")
                        break

            pending_parts: list[str] = []
            for row_words in row_words_list:
                line_text = " ".join(w.get("text", "") for w in row_words).strip()
                if not line_text:
                    continue
                line_lower = line_text.lower()
                match = date_pattern.match(line_text)
                if match:
                    date_value = match.group(1)
                    date_word = next((w for w in row_words if w.get("text") == date_value), None)
                    date_x1 = date_word.get("x1") if date_word else None

                    narration_parts = pending_parts[:]
                    pending_parts = []
                    if withdrawal_x is not None:
                        for w in row_words:
                            x0 = w.get("x0")
                            if date_x1 is not None and x0 <= date_x1:
                                continue
                            if x0 < withdrawal_x:
                                narration_parts.append(w.get("text", ""))
                    narration = " ".join(narration_parts).strip()

                    withdrawal_or_deposit = None
                    deposit = None
                    balance = None
                    for w in row_words:
                        text = w.get("text", "")
                        if not amount_pattern.fullmatch(text):
                            continue
                        x0 = w.get("x0")
                        if balance_x is not None and x0 >= balance_x:
                            balance = text
                        elif deposit_x is not None and x0 >= deposit_x:
                            deposit = text
                        elif withdrawal_x is not None and x0 >= withdrawal_x:
                            withdrawal_or_deposit = text
                        elif withdrawal_x is None and deposit_x is None:
                            withdrawal_or_deposit = text

                    rows.append(
                        [date_value, narration, None, withdrawal_or_deposit, deposit, balance]
                    )
                    continue

                if "date narration" in line_lower:
                    continue
                if any(token in line_lower for token in ["upi/", "imps", "neft", "rtgs", "@"]):
                    pending_parts.append(line_text)
                elif pending_parts:
                    pending_parts.append(line_text)

    normalized_rows: list[list[str | None]] = []
    for row in rows:
        date_value, narration, chq, withdrawal_or_deposit, deposit, balance = row
        if not narration:
            continue
        if withdrawal_or_deposit or deposit or balance:
            normalized_rows.append(
                [date_value, narration, chq, withdrawal_or_deposit, deposit, balance]
            )
            continue
        amounts = amount_pattern.findall(narration)
        if amounts:
            balance = amounts[-1]
            withdrawal_or_deposit = amounts[-2] if len(amounts) >= 2 else None
            narration_clean = narration
            if withdrawal_or_deposit:
                narration_clean = narration_clean.replace(withdrawal_or_deposit, "")
            narration_clean = narration_clean.replace(balance, "")
            narration_clean = " ".join(narration_clean.split())
            normalized_rows.append(
                [date_value, narration_clean, chq, withdrawal_or_deposit, deposit, balance]
            )
        else:
            normalized_rows.append([date_value, narration, chq, None, deposit, None])

    df = pd.DataFrame(
        normalized_rows,
        columns=[
            "DATE",
            "NARRATION",
            "CHQ.NO.",
            "WITHDRAWAL (DR)",
            "DEPOSIT (CR)",
            "BALANCE",
        ],
    )
    return df


def _normalize_statement_rows(df: pd.DataFrame) -> pd.DataFrame:
    df = df.copy()
    df.columns = [str(col).strip() for col in df.columns]

    date_col = _find_column(df.columns, DATE_COLUMNS)
    desc_col = _find_column(df.columns, DESC_COLUMNS)

    if date_col:
        df[date_col] = df[date_col].astype(str).str.strip().replace({"None": "", "nan": ""})
    if desc_col:
        df[desc_col] = df[desc_col].astype(str).str.strip().replace({"None": "", "nan": ""})

    # Drop header rows repeated on each page.
    def _is_header_row(row: pd.Series) -> bool:
        text = " ".join(str(v) for v in row.values if v is not None)
        text_norm = text.lower()
        return "date" in text_norm and "narration" in text_norm

    df = df[~df.apply(_is_header_row, axis=1)].reset_index(drop=True)

    # Merge multi-line narration rows where date is blank.
    if date_col and desc_col:
        merged_rows = []
        buffer = None
        for _, row in df.iterrows():
            row_date = str(row.get(date_col) or "").strip()
            row_desc = str(row.get(desc_col) or "").strip()
            if row_date:
                if buffer is not None:
                    merged_rows.append(buffer)
                buffer = row.copy()
            else:
                if buffer is not None and row_desc:
                    buffer[desc_col] = f"{buffer.get(desc_col, '')} {row_desc}".strip()
        if buffer is not None:
            merged_rows.append(buffer)
        if merged_rows:
            df = pd.DataFrame(merged_rows)

    # Filter out non-transaction rows.
    if desc_col:
        df = df[~df[desc_col].str.lower().isin({"opening balance", "closing balance"})]

    return df.reset_index(drop=True)


def load_transactions(file_path: str) -> list[Transaction]:
    if file_path.lower().endswith(".csv"):
        df = _read_csv(file_path)
        return _coerce_dataframe(df)
    if file_path.lower().endswith(".pdf"):
        df = _extract_pdf_tables(file_path)
        return _coerce_dataframe(df)
    raise ValueError("Unsupported file format. Please upload a CSV or PDF statement.")


def validate_statement_age(transactions: list[Transaction]) -> None:
    if not transactions:
        raise ValueError("No transactions found in the statement.")
    latest = max(txn.txn_date for txn in transactions)
    cutoff = date.today() - relativedelta(months=6)
    if latest < cutoff:
        raise ValueError("Statement is older than 6 months and cannot be processed.")


def _candidate_description_tokens(description: str) -> list[str]:
    desc = description.lower()
    parts = [desc]
    note_match = re.search(r"(note|remarks?)\\s*[:\\-]\\s*(.+)$", desc)
    if note_match:
        parts.append(note_match.group(2).strip())
    parts.extend(re.split(r"[/.@\\s]+", desc))
    if "/" in desc:
        parts.append(desc.split("/")[-1].strip())
    if "@" in desc:
        vpa = desc.split("@")[0].split("/")[-1].strip()
        if vpa:
            parts.append(vpa)
    return list(dict.fromkeys([p for p in parts if p]))


def _normalize_vendor(text: str) -> str:
    return re.sub(r"[^a-z0-9]", "", text.lower())


def _match_rule(txn: Transaction, rule: RuleSpec, candidates: list[str]) -> bool:
    if not rule.is_active:
        return False
    vendor = rule.vendor_keyword.lower().strip()
    if not vendor:
        return False
    if vendor.startswith("re:"):
        pattern = vendor[3:].strip()
        try:
            if not re.search(pattern, txn.description, re.IGNORECASE):
                return False
        except re.error:
            return False
    else:
        vendor_norm = _normalize_vendor(vendor)
        if not vendor_norm:
            return False
        candidate_norms = [_normalize_vendor(candidate) for candidate in candidates]
        if not any(vendor_norm in candidate for candidate in candidate_norms):
            return False
    amount = txn.amount if txn.amount > 0 else -txn.amount
    if rule.ranges:
        for min_amount, max_amount in rule.ranges:
            if min_amount is not None and amount < min_amount:
                continue
            if max_amount is not None and amount > max_amount:
                continue
            return True
        return False
    if rule.amount is None:
        return True
    if rule.match_type == "tolerance":
        tolerance = rule.tolerance or Decimal("0")
        return abs(amount - rule.amount) <= tolerance
    return amount == rule.amount


def _normalize_rules(rules: list[RuleSpec] | None) -> list[RuleSpec]:
    if not rules:
        return []
    return sorted(
        rules,
        key=lambda rule: (rule.priority, 0 if rule.ranges else (0 if rule.amount is not None else 1)),
    )


def _collect_rule_categories(rules: list[RuleSpec]) -> set[str]:
    return {rule.category for rule in rules if rule.category}


def _build_rule_engine(rules: list[RuleSpec], transactions: list[Transaction]) -> RuleEngine:
    rule_defs: list[Rule] = []
    for rule in rules:
        keywords = tuple(normalize_description(rule.vendor_keyword))
        amount_exact = amount_to_cents(rule.amount) if rule.amount is not None else None
        if amount_exact is not None:
            rule_defs.append(
                Rule(
                    rule_id=rule.vendor_keyword,
                    keywords=keywords,
                    category=rule.category,
                    priority=rule.priority,
                    confidence=0.85,
                    amount_exact=amount_exact,
                    amount_min=None,
                    amount_max=None,
                )
            )
            continue
        if rule.ranges:
            for min_val, max_val in rule.ranges:
                rule_defs.append(
                    Rule(
                        rule_id=f"{rule.vendor_keyword}:{min_val}-{max_val}",
                        keywords=keywords,
                        category=rule.category,
                        priority=rule.priority,
                        confidence=0.8,
                        amount_exact=None,
                        amount_min=amount_to_cents(min_val) if min_val is not None else None,
                        amount_max=amount_to_cents(max_val) if max_val is not None else None,
                    )
                )
            continue
        rule_defs.append(
            Rule(
                rule_id=rule.vendor_keyword,
                keywords=keywords,
                category=rule.category,
                priority=rule.priority,
                confidence=0.7,
                amount_exact=None,
                amount_min=None,
                amount_max=None,
            )
        )
    engine = RuleEngine(rule_defs)
    engine.detect_recurring([(t.txn_date, t.description, t.amount) for t in transactions])
    return engine


def categorize_transactions(
    transactions: list[Transaction],
    rules: list[RuleSpec] | None = None,
    include_details: bool = False,
) -> dict:
    keywords = getattr(settings, "CATEGORY_KEYWORDS", {})
    needs_categories = set(getattr(settings, "NEEDS_CATEGORIES", set()))
    excluded_categories = set(getattr(settings, "EXCLUDED_CATEGORIES", set()))

    normalized_rules = _normalize_rules(rules)
    rule_categories = _collect_rule_categories(normalized_rules)
    engine = _build_rule_engine(normalized_rules, transactions)

    totals: dict[str, Decimal] = {category: Decimal("0") for category in keywords.keys()}
    for category in rule_categories:
        totals.setdefault(category, Decimal("0"))
    totals.setdefault("uncategorized", Decimal("0"))
    details: list[dict] = []

    for txn in transactions:
        amount = txn.amount
        if amount == 0:
            continue
        spent = amount if amount > 0 else -amount
        matched_category = None
        rule_match: RuleMatch | None = engine.classify(txn.txn_date, txn.description, amount)
        if rule_match:
            matched_category = rule_match.category
        if matched_category is None:
            for category, keys in keywords.items():
                candidates = _candidate_description_tokens(txn.description)
                if any(key.lower() in candidate for key in keys for candidate in candidates):
                    matched_category = category
                    break
        if matched_category is None:
            matched_category = "uncategorized"
        totals[matched_category] = totals.get(matched_category, Decimal("0")) + spent
        if include_details:
            details.append(
                {
                    "date": txn.txn_date.isoformat(),
                    "description": txn.description,
                    "amount": float(spent),
                    "category": matched_category,
                    "confidence": float(rule_match.confidence) if rule_match else 0.0,
                    "reason": rule_match.reason if rule_match else "keyword fallback",
                }
            )

    needs_total = sum(
        total
        for category, total in totals.items()
        if category in needs_categories and category not in excluded_categories
    )
    wants_total = sum(
        total
        for category, total in totals.items()
        if category not in needs_categories and category not in excluded_categories
    )

    response = {
        "totals": {category: float(amount) for category, amount in totals.items()},
        "needs_total": float(needs_total),
        "wants_total": float(wants_total),
    }
    if include_details:
        response["details"] = details
    return response
