# analyst-agents

Ask a business question about the Online Retail II data; agents plan, write and
check the analysis, and return a report. Design: `docs/design.md`; plan:
`docs/build-plan.md`.

## Setup

```bash
brew install uv           # once
uv sync                   # creates .venv with the pinned dependencies
uv run python -m data.build   # download + build the Parquet tables (~30 s)
uv run pytest
```

## Data (Phase 1)

| File (`data/parquet/`) | One row per | Notes |
|---|---|---|
| `orders` | invoice | `invoice_type`: sale / cancellation (C) / adjustment (A) |
| `order_lines` | invoice line | `line_amount` = quantity × unit_price; `is_exact_duplicate` flag |
| `products` | stock code | `is_product` false for postage, fees, vouchers, manual, tests |
| `customers` | customer ID | main `country`, first/last invoice date |
| `sales_lines` | real sale of a real product | the view in `data/sales_lines.sql`; use it for sales questions |
