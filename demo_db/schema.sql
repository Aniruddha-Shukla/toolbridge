-- Schema of the demo "customer system": a small wholesale distributor in Mysuru that
-- sells groceries to shops in nearby towns. Run by demo_db/seed.py (as the admin user,
-- connected to the customer_demo database) before it loads fake data.
--
-- Re-runnable: it drops and recreates every table, so each seed starts from empty.
-- Roles are cluster-wide and survive the drop; their passwords are set by seed.py
-- from .env, never written here.

DROP TABLE IF EXISTS invoices, order_items, orders, products, customers CASCADE;

-- Shops that buy from the distributor. Holds fake personal data (contact name, phone,
-- email, PAN, Aadhaar): this is what the gateway must mask in Phase 5.
CREATE TABLE customers (
    id             integer GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    business_name  text NOT NULL,
    contact_name   text NOT NULL,
    -- Indian mobile number in E.164 form: +91 then 10 digits starting 6-9.
    phone          text NOT NULL CHECK (phone ~ '^\+91[6-9][0-9]{9}$'),
    -- Only the reserved example.com domain, so no real address can be stored.
    email          text NOT NULL UNIQUE CHECK (email ~ '^[a-z0-9.]+@example\.com$'),
    -- PAN format: 5 letters, 4 digits, 1 letter (e.g. ABCPE1234F).
    pan            text NOT NULL UNIQUE CHECK (pan ~ '^[A-Z]{5}[0-9]{4}[A-Z]$'),
    -- Aadhaar format is 12 digits, but UIDAI never issues numbers starting with 0 or 1.
    -- Allowing only 0/1 here means this table can never hold a real Aadhaar (ADR 0003).
    aadhaar        text NOT NULL UNIQUE CHECK (aadhaar ~ '^[01][0-9]{11}$'),
    address_line   text NOT NULL,
    city           text NOT NULL,
    pin_code       text NOT NULL CHECK (pin_code ~ '^[1-9][0-9]{5}$'),
    customer_since date NOT NULL
);

-- What the distributor sells. Prices include GST, so the demo has no tax columns.
CREATE TABLE products (
    id         integer GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    sku        text NOT NULL UNIQUE,
    name       text NOT NULL,
    category   text NOT NULL,
    unit_price numeric(10, 2) NOT NULL CHECK (unit_price > 0),
    stock_qty  integer NOT NULL CHECK (stock_qty >= 0)
);

CREATE TABLE orders (
    id          integer GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    customer_id integer NOT NULL REFERENCES customers (id),
    order_date  date NOT NULL,
    status      text NOT NULL
        CHECK (status IN ('pending', 'confirmed', 'shipped', 'delivered', 'cancelled'))
);

-- One row per product in an order. unit_price is copied from products at order time,
-- so later price changes do not rewrite old orders.
CREATE TABLE order_items (
    id         integer GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    order_id   integer NOT NULL REFERENCES orders (id),
    product_id integer NOT NULL REFERENCES products (id),
    quantity   integer NOT NULL CHECK (quantity > 0),
    unit_price numeric(10, 2) NOT NULL CHECK (unit_price > 0),
    line_total numeric(12, 2) NOT NULL,
    UNIQUE (order_id, product_id),
    CHECK (line_total = quantity * unit_price)
);

-- At most one invoice per order (only delivered orders get one).
-- total_amount must equal the sum of the order's line totals; tests check this.
CREATE TABLE invoices (
    id             integer GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    invoice_number text NOT NULL UNIQUE,
    order_id       integer NOT NULL UNIQUE REFERENCES orders (id),
    invoice_date   date NOT NULL,
    due_date       date NOT NULL,
    total_amount   numeric(12, 2) NOT NULL CHECK (total_amount > 0),
    status         text NOT NULL CHECK (status IN ('unpaid', 'paid')),
    paid_on        date,
    CHECK (due_date >= invoice_date),
    -- paid_on is set exactly when the invoice is paid.
    CHECK ((status = 'paid') = (paid_on IS NOT NULL))
);

-- Indexes for the foreign keys the gateway will filter and join on.
CREATE INDEX orders_customer_id_idx ON orders (customer_id);
CREATE INDEX order_items_order_id_idx ON order_items (order_id);
CREATE INDEX order_items_product_id_idx ON order_items (product_id);

-- ---------------------------------------------------------------------------
-- Database roles for the gateway (ADR 0002). Both can log in; seed.py sets their
-- passwords from .env. Neither owns any table, so neither can drop or alter them.
-- ---------------------------------------------------------------------------
DO $$
BEGIN
    IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'tb_reader') THEN
        CREATE ROLE tb_reader LOGIN;
    END IF;
    IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'tb_writer') THEN
        CREATE ROLE tb_writer LOGIN;
    END IF;
END
$$;

-- docker init revoked CONNECT from PUBLIC; only our two roles may connect here.
GRANT CONNECT ON DATABASE customer_demo TO tb_reader, tb_writer;

-- Nobody but the owner may use the public schema unless granted below.
REVOKE ALL ON SCHEMA public FROM PUBLIC;
GRANT USAGE ON SCHEMA public TO tb_reader, tb_writer;

-- tb_reader: SELECT only, on every table. Used by all read tools.
GRANT SELECT ON ALL TABLES IN SCHEMA public TO tb_reader;

-- tb_writer: runs approved writes only (Phase 4). It reads everything, but may only
-- INSERT/UPDATE the tables that have write tools (generator/config.yaml write_tables:
-- customers, orders). No DELETE anywhere; products, order_items and invoices stay
-- read-only. (Identity columns need no extra sequence grant for INSERT.)
GRANT SELECT ON ALL TABLES IN SCHEMA public TO tb_writer;
GRANT INSERT, UPDATE ON customers, orders TO tb_writer;
