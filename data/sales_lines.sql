-- Step 1.4: the sales_lines view.
-- One row per line that is a real sale of a real product. The Analyst uses
-- this for sales questions, so the data rules are applied once, here, and
-- can't be forgotten in generated code.
--
-- Excluded, and why:
--   invoice_type = 'cancellation'  C-invoices: cancelled orders and returns
--   invoice_type = 'adjustment'    A-invoices: bad-debt accounting entries
--   is_product = false             postage, fees, vouchers, manual, tests...
--   quantity <= 0                  stock write-offs (negative, price 0, no customer)
--   unit_price <= 0                free lines and notes ("check", "found", "?")
--
-- Kept: rows with no customer_id (they are real sales; customer-level
-- questions must exclude them and report how many), and exact duplicate
-- lines (the source records them as separate lines; flagged in order_lines).
CREATE OR REPLACE VIEW sales_lines AS
SELECT
    l.line_id,
    l.invoice,
    o.invoice_date,
    o.customer_id,
    o.country,
    l.stock_code,
    p.description,          -- the product's standard description
    l.quantity,
    l.unit_price,
    l.line_amount AS revenue
FROM order_lines AS l
JOIN orders   AS o USING (invoice)
JOIN products AS p USING (stock_code)
WHERE o.invoice_type = 'sale'
  AND p.is_product
  AND l.quantity > 0
  AND l.unit_price > 0;
