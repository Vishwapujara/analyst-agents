-- The return_lines view: one row per returned product line.
-- Used with sales_lines for net revenue: net = sales_lines.revenue - return_lines.returns_value.
--
-- A return is a line on a cancellation invoice (invoice starts with 'C')
-- for a real product. Quantities and amounts are made POSITIVE here, so
-- "returns" always means a positive number.
--
-- Excluded, and why:
--   non-products on C-invoices   'Manual', 'AMAZON FEE', postage refunds: not product returns
--   negative quantities on sale invoices   stock write-offs, not customer returns
--
-- invoice_date is the date of the return, not of the original sale (there is
-- no link between a cancellation and the order it cancels).
CREATE OR REPLACE VIEW return_lines AS
SELECT
    l.line_id,
    l.invoice,
    o.invoice_date,
    o.customer_id,
    o.country,
    l.stock_code,
    p.description,
    -l.quantity    AS returned_quantity,
    l.unit_price,
    -l.line_amount AS returns_value
FROM order_lines AS l
JOIN orders   AS o USING (invoice)
JOIN products AS p USING (stock_code)
WHERE o.invoice_type = 'cancellation'
  AND p.is_product;
