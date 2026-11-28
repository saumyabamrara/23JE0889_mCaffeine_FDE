CREATE SCHEMA IF NOT EXISTS po_app;

CREATE TABLE IF NOT EXISTS po_app.users (
    username text PRIMARY KEY,
    password_hash text NOT NULL,
    can_create boolean NOT NULL,
    can_approve boolean NOT NULL
);

CREATE TABLE IF NOT EXISTS po_app.sessions (
    token_hash text PRIMARY KEY,
    username text NOT NULL REFERENCES po_app.users,
    expires_at timestamptz NOT NULL
);

CREATE TABLE IF NOT EXISTS po_app.orders (
    id uuid PRIMARY KEY,
    owner text NOT NULL REFERENCES po_app.users(username),
    number text UNIQUE,
    po_date date,
    vendor text NOT NULL DEFAULT '',
    document_total numeric(16,2),
    calculated_total numeric(16,2),
    status text NOT NULL DEFAULT 'DRAFT'
        CHECK (status IN ('DRAFT', 'SUBMITTED', 'REJECTED', 'APPROVED')),
    object_key text NOT NULL UNIQUE,
    filename text NOT NULL,
    extraction_method text NOT NULL DEFAULT 'manual',
    created_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS po_app.items (
    order_id uuid NOT NULL REFERENCES po_app.orders(id),
    position integer NOT NULL,
    sku text NOT NULL,
    description text NOT NULL,
    quantity numeric(12,3) NOT NULL,
    unit_price numeric(16,2) NOT NULL,
    line_total numeric(16,2) NOT NULL,
    PRIMARY KEY (order_id, position)
);

CREATE TABLE IF NOT EXISTS po_app.history (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    order_id uuid NOT NULL REFERENCES po_app.orders(id),
    actor text NOT NULL REFERENCES po_app.users(username),
    action text NOT NULL CHECK (action IN ('submitted', 'rejected', 'resubmitted', 'approved')),
    at timestamptz NOT NULL DEFAULT clock_timestamp(),
    remark text NOT NULL DEFAULT ''
);
