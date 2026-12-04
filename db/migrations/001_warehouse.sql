-- Warehouse for Ravi Distribution (Pvt) Ltd.
-- core:    business tables (master data, POs, GRNs, invoices)
-- staging: raw extraction output, before it is checked and loaded into core
-- trail:   documents, where each value came from, review queue, run log

CREATE SCHEMA core;
CREATE SCHEMA staging;
CREATE SCHEMA trail;

-- ---------- trail: documents first, core tables point at them ----------

CREATE TABLE trail.documents (
    document_id  serial PRIMARY KEY,
    sha256       text NOT NULL UNIQUE,          -- same file loaded twice = same row
    file_path    text NOT NULL,
    doc_type     text NOT NULL CHECK (doc_type IN ('invoice', 'po', 'grn')),
    layout       text,                          -- e.g. 'fbr_a', 'manual_b'
    is_scanned   boolean NOT NULL DEFAULT false,
    page_count   int,
    created_at   timestamptz NOT NULL DEFAULT now()
);

-- ---------- core: master data ----------

CREATE TABLE core.suppliers (
    supplier_id  serial PRIMARY KEY,
    name         text NOT NULL UNIQUE,          -- canonical name
    ntn          text,
    strn         text,                          -- NULL = not sales tax registered
    address      text,
    city         text
);

-- Spellings seen on documents ("ALNOOR TRADERS") mapped to the canonical supplier.
CREATE TABLE core.supplier_aliases (
    alias        text PRIMARY KEY,
    supplier_id  int NOT NULL REFERENCES core.suppliers
);

CREATE TABLE core.products (
    product_id   serial PRIMARY KEY,
    sku          text NOT NULL UNIQUE,
    description  text NOT NULL,
    hs_code      text,
    unit         text NOT NULL
);

-- ---------- core: purchase orders, goods receipts, invoices ----------
-- review_status: 'auto_approved' (passed all checks), 'in_review' (waiting for a
-- person), 'approved' (a person checked it). In-review rows are still loaded so
-- answers can say how much of a number rests on unchecked data.
-- Values read from a document are nullable: a real scan may have an unreadable
-- total, and that document must still load (in review) rather than fail.
-- *_text columns keep what was printed; *_id columns are filled by matching.

CREATE TABLE core.purchase_orders (
    po_id          serial PRIMARY KEY,
    po_number      text UNIQUE,
    supplier_name_text text,
    supplier_id    int REFERENCES core.suppliers,
    po_date        date,
    status         text NOT NULL DEFAULT 'open' CHECK (status IN ('open', 'closed', 'cancelled')),
    document_id    int REFERENCES trail.documents,
    review_status  text NOT NULL DEFAULT 'auto_approved'
                   CHECK (review_status IN ('auto_approved', 'in_review', 'approved'))
);

CREATE TABLE core.po_lines (
    po_line_id   serial PRIMARY KEY,
    po_id        int NOT NULL REFERENCES core.purchase_orders ON DELETE CASCADE,
    line_no      int NOT NULL,
    product_id   int REFERENCES core.products,
    description  text,
    unit         text,
    qty          numeric(14, 3),
    unit_price   numeric(14, 2),                -- excluding tax
    UNIQUE (po_id, line_no)
);

CREATE TABLE core.grns (
    grn_id         serial PRIMARY KEY,
    grn_number     text UNIQUE,
    po_number_text text,                        -- as written on the GRN
    po_id          int REFERENCES core.purchase_orders,
    supplier_name_text text,
    supplier_id    int REFERENCES core.suppliers,
    received_date  date,
    document_id    int REFERENCES trail.documents,
    review_status  text NOT NULL DEFAULT 'auto_approved'
                   CHECK (review_status IN ('auto_approved', 'in_review', 'approved'))
);

CREATE TABLE core.grn_lines (
    grn_line_id   serial PRIMARY KEY,
    grn_id        int NOT NULL REFERENCES core.grns ON DELETE CASCADE,
    line_no       int NOT NULL,
    product_id    int REFERENCES core.products,
    description   text,
    unit          text,
    qty_received  numeric(14, 3),
    UNIQUE (grn_id, line_no)
);

CREATE TABLE core.invoices (
    invoice_id          serial PRIMARY KEY,
    invoice_kind        text NOT NULL CHECK (invoice_kind IN ('fbr', 'manual')),
    invoice_number      text,                   -- supplier's own number / serial no.
    fbr_invoice_number  text,                   -- FBR e-invoices only
    invoice_date        date,
    supplier_name_text  text,                   -- as written on the invoice
    supplier_id         int REFERENCES core.suppliers,
    po_number_text      text,                   -- as written on the invoice
    po_id               int REFERENCES core.purchase_orders,
    seller_ntn          text,
    seller_strn         text,
    buyer_ntn           text,
    buyer_strn          text,
    value_excl_tax      numeric(14, 2),
    sales_tax           numeric(14, 2),
    further_tax         numeric(14, 2),
    extra_tax           numeric(14, 2),
    st_withheld         numeric(14, 2),
    fed                 numeric(14, 2),
    discount            numeric(14, 2),
    total               numeric(14, 2),
    document_id         int REFERENCES trail.documents,
    review_status       text NOT NULL DEFAULT 'auto_approved'
                        CHECK (review_status IN ('auto_approved', 'in_review', 'approved'))
);

CREATE TABLE core.invoice_lines (
    invoice_line_id  serial PRIMARY KEY,
    invoice_id       int NOT NULL REFERENCES core.invoices ON DELETE CASCADE,
    line_no          int NOT NULL,
    product_id       int REFERENCES core.products,
    description      text,
    hs_code          text,
    unit             text,
    qty              numeric(14, 3),
    unit_price       numeric(14, 2),
    value_excl_tax   numeric(14, 2),
    sales_tax_rate   numeric(5, 2),             -- percent, e.g. 18.00
    sales_tax        numeric(14, 2),
    UNIQUE (invoice_id, line_no)
);

-- ---------- staging: raw extraction output ----------

CREATE TABLE staging.extractions (
    extraction_id  serial PRIMARY KEY,
    document_id    int NOT NULL REFERENCES trail.documents,
    payload        jsonb NOT NULL,              -- the pydantic model, as JSON
    model          text NOT NULL,
    created_at     timestamptz NOT NULL DEFAULT now()
);

-- ---------- trail: paper trail, review queue, run log ----------

-- One row per extracted value: where on which page it came from, and where it went.
CREATE TABLE trail.field_provenance (
    field_id         bigserial PRIMARY KEY,
    document_id      int NOT NULL REFERENCES trail.documents,
    page             int,                       -- 1-based; NULL if the text was not found
    x0               numeric(8, 2),             -- box in PDF points, top-left origin
    y0               numeric(8, 2),
    x1               numeric(8, 2),
    y1               numeric(8, 2),
    source_text      text,
    extracted_value  text,
    confidence       numeric(4, 3) CHECK (confidence BETWEEN 0 AND 1),
    target_table     text NOT NULL,             -- e.g. 'core.invoices'
    target_row_id    bigint NOT NULL,
    target_column    text NOT NULL
);
CREATE INDEX ON trail.field_provenance (target_table, target_row_id);

CREATE TABLE trail.review_queue (
    review_id    serial PRIMARY KEY,
    document_id  int NOT NULL REFERENCES trail.documents,
    reason_code  text NOT NULL,                 -- e.g. 'low_confidence', 'tax_without_strn'
    detail       text,
    status       text NOT NULL DEFAULT 'open' CHECK (status IN ('open', 'resolved')),
    created_at   timestamptz NOT NULL DEFAULT now(),
    resolved_at  timestamptz
);

-- Every model call: what ran, what it cost, how long it took, what failed.
CREATE TABLE trail.runs (
    run_id         bigserial PRIMARY KEY,
    kind           text NOT NULL,               -- 'extraction', 'agent', ...
    document_id    int REFERENCES trail.documents,
    model          text,
    input_tokens   int,
    output_tokens  int,
    cost_usd       numeric(10, 6),
    latency_ms     int,
    error          text,
    started_at     timestamptz NOT NULL DEFAULT now()
);
