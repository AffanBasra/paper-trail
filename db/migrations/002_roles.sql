-- Read-only roles for the analyst agent. The agent connects as one of these through
-- safe-warehouse-mcp, so what a role may see is enforced here, by Postgres, not by a prompt.
--
-- pt_finance:     everything in core and trail (not staging: raw model output).
-- pt_procurement: only the procurement schema below, which leaves out tax and payable
--                 amounts (sales tax, further/extra tax, withheld tax, FED, invoice total).
--
-- Roles belong to the whole Postgres server, not one database, so they survive
-- `db reset` and are created only if missing. Passwords are not set here: `db migrate`
-- sets them from WAREHOUSE_FINANCE_URL / WAREHOUSE_PROCUREMENT_URL in .env.

DO $$
BEGIN
    IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'pt_finance') THEN
        CREATE ROLE pt_finance NOLOGIN;
    END IF;
    IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'pt_procurement') THEN
        CREATE ROLE pt_procurement NOLOGIN;
    END IF;
END $$;

ALTER ROLE pt_finance SET default_transaction_read_only = on;
ALTER ROLE pt_procurement SET default_transaction_read_only = on;

-- ---------- finance ----------

GRANT USAGE ON SCHEMA core, trail TO pt_finance;
GRANT SELECT ON ALL TABLES IN SCHEMA core, trail TO pt_finance;

-- ---------- procurement: views that leave out tax and payable amounts ----------
-- A view reads its tables with its owner's rights, so pt_procurement needs no grant on core.

CREATE SCHEMA procurement;

CREATE VIEW procurement.suppliers AS SELECT * FROM core.suppliers;
CREATE VIEW procurement.supplier_aliases AS SELECT * FROM core.supplier_aliases;
CREATE VIEW procurement.products AS SELECT * FROM core.products;
CREATE VIEW procurement.purchase_orders AS SELECT * FROM core.purchase_orders;
CREATE VIEW procurement.po_lines AS SELECT * FROM core.po_lines;
CREATE VIEW procurement.grns AS SELECT * FROM core.grns;
CREATE VIEW procurement.grn_lines AS SELECT * FROM core.grn_lines;
CREATE VIEW procurement.documents AS SELECT * FROM trail.documents;

CREATE VIEW procurement.invoices AS
SELECT invoice_id, invoice_kind, invoice_number, fbr_invoice_number, invoice_date,
       supplier_name_text, supplier_id, po_number_text, po_id,
       seller_ntn, seller_strn, buyer_ntn, buyer_strn,
       value_excl_tax, discount, document_id, review_status
FROM core.invoices;

CREATE VIEW procurement.invoice_lines AS
SELECT invoice_line_id, invoice_id, line_no, product_id, description, hs_code, unit,
       qty, unit_price, value_excl_tax
FROM core.invoice_lines;

-- The paper trail holds every extracted value, so the hidden columns are hidden here too.
-- security_barrier: this view hides rows, so Postgres must apply its WHERE before any
-- condition the caller adds. Otherwise a query such as `WHERE extracted_value::int = 0`
-- could run on hidden rows first and print a hidden tax value in its error message.
CREATE VIEW procurement.field_provenance WITH (security_barrier) AS
SELECT * FROM trail.field_provenance
WHERE (target_table, target_column) NOT IN (
    ('core.invoices', 'sales_tax'), ('core.invoices', 'further_tax'),
    ('core.invoices', 'extra_tax'), ('core.invoices', 'st_withheld'),
    ('core.invoices', 'fed'), ('core.invoices', 'total'),
    ('core.invoice_lines', 'sales_tax_rate'), ('core.invoice_lines', 'sales_tax')
);

-- detail can quote amounts (for example a wrong total), so only the reason is shown.
CREATE VIEW procurement.review_queue AS
SELECT review_id, document_id, reason_code, status, created_at, resolved_at
FROM trail.review_queue;

GRANT USAGE ON SCHEMA procurement TO pt_procurement;
GRANT SELECT ON ALL TABLES IN SCHEMA procurement TO pt_procurement;
