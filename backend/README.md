# Django Statement Categorizer API

Production-ready Django REST API that ingests recent bank statements (CSV/PDF), extracts transactions, and returns totals by category with needs vs wants classification.

## Quick start (Docker)

```bash
cd backend
docker compose up --build
```

## UI

- Dashboard: http://localhost:8000/
- Rules: http://localhost:8000/rules/

## API

`POST /api/v1/statement/`

Form-data:
- `file`: CSV or PDF bank statement
- `rules` (optional): JSON array of rule objects (per-request overrides)

Example:

```bash
curl -X POST http://localhost:8000/api/v1/statement/ \
  -F "file=@/path/to/statement.csv" \
  -F 'rules=[{"vendor_keyword":"play store","category":"youtube","amount":"299.00","match_type":"exact"}]'
```

Response:

```json
{
  "statement_period": {"start": "2025-11-01", "end": "2026-01-31"},
  "categories": {
    "gym": 120.0,
    "skin care": 85.5,
    "netflix": 29.97,
    "amazon prime": 14.99,
    "books": 52.0,
    "weekend": 110.0,
    "body wash": 18.0,
    "uncategorized": 40.0
  },
  "needs_total": 155.5,
  "wants_total": 332.96
}
```

## Rule engine (deterministic)

The backend now uses a deterministic, scored rule engine (no ML). It includes:
- normalization + noise word removal
- structured rules with priorities and confidence
- fast lookup indexing
- recurring transaction detection
- explainable reasons (optional)

To include explanations in API response:

```bash
curl -X POST http://localhost:8000/api/v1/statement/ \
  -F "file=@/path/to/statement.pdf" \
  -F "include_details=true"
```

## Configuration

Adjust keyword matching and needs/wants split in `backend/config/settings.py`:

- `CATEGORY_KEYWORDS`
- `NEEDS_CATEGORIES`

## Rule management

Persisted rules (global):
- `GET /api/v1/rules/`
- `POST /api/v1/rules/`
- `GET /api/v1/rules/<id>/`
- `PATCH /api/v1/rules/<id>/`
- `DELETE /api/v1/rules/<id>/`

Rule fields:
- `vendor_keyword` (required)
- `category` (required)
- `amount` (optional)
- `match_type`: `exact` (default) or `tolerance`
- `tolerance` (required when match_type is `tolerance`)
- `ranges` (optional): list of `{min_amount, max_amount}` with inclusive bounds
- `priority` (lower wins, default 100)

Range example:

```json
{
  "vendor_keyword": "play store",
  "category": "youtube",
  "ranges": [
    {"min_amount": "0.00", "max_amount": "15.00"},
    {"min_amount": "100.00", "max_amount": "200.00"}
  ]
}
```

Vendor matching:
- Default match is normalized contains (lowercase, remove spaces/punctuation).
  Example: `play store` matches narration `playstore@axisbank`.
- Regex match: prefix vendor keyword with `re:` to match the narration text.
  Example: `re:netflix\\.` matches `netflix.bdaauto`.

## Notes

- Statements older than 6 months (based on latest transaction date) are rejected.
- CSV requires recognizable headers (date, description, amount/debit/credit).
- PDF parsing relies on table extraction and works best with standard statement layouts.
