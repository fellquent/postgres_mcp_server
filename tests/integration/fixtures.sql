-- Schema fixtures for the integration tests.
--
-- Loaded once per session into a freshly created database by the `schema`
-- fixture in conftest.py, which then applies the grants. Every relation here
-- exists to exercise a specific repository behaviour; the comment above each
-- one names it. Keep them in dependency order: tables before the things that
-- reference them.

CREATE SCHEMA sales;


-- ---------------------------------------------------------------------------
-- Ordinary tables with a single-column foreign key.
-- ---------------------------------------------------------------------------

CREATE TABLE public.authors (
    id      serial PRIMARY KEY,
    name    text NOT NULL,
    country text
);

CREATE TABLE public.books (
    id        serial PRIMARY KEY,
    title     text NOT NULL,
    author_id integer REFERENCES public.authors (id),
    year      integer
);

INSERT INTO public.authors (name, country) VALUES
    ('Lesya Ukrainka', 'Ukraine'),
    ('Ursula K. Le Guin', 'USA');

INSERT INTO public.books (title, author_id, year) VALUES
    ('Forest Song', 1, 1911),
    ('A Wizard of Earthsea', 2, 1968);


-- ---------------------------------------------------------------------------
-- Composite primary key and composite foreign key.
-- get_primary_key must return the columns in key order; get_foreign_keys must
-- pair them positionally, not produce a cartesian product.
-- ---------------------------------------------------------------------------

CREATE TABLE public.orders (
    region   text,
    order_no integer,
    PRIMARY KEY (region, order_no)
);

CREATE TABLE public.order_lines (
    id       serial PRIMARY KEY,
    region   text,
    order_no integer,
    FOREIGN KEY (region, order_no) REFERENCES public.orders (region, order_no)
);


-- ---------------------------------------------------------------------------
-- Same name as `orders` differing only in case. Catches identifier folding:
-- a ::regclass cast would resolve "Orders" to orders and answer about the
-- wrong table.
-- ---------------------------------------------------------------------------

CREATE TABLE public."Orders" (
    id integer PRIMARY KEY
);


-- ---------------------------------------------------------------------------
-- Column types with modifiers, a default, and a COMMENT.
-- describe_table must keep the (50) and (10,2) and surface the comment.
-- ---------------------------------------------------------------------------

CREATE TABLE public.products (
    id    serial PRIMARY KEY,
    sku   varchar(50) NOT NULL,
    price numeric(10, 2) DEFAULT 0.00,
    note  text
);

COMMENT ON COLUMN public.products.sku IS 'Stock keeping unit, uppercase';

INSERT INTO public.products (sku, price, note) VALUES ('ABC-1', 19.99, 'test');


-- ---------------------------------------------------------------------------
-- Self-referencing foreign key.
-- ---------------------------------------------------------------------------

CREATE TABLE public.employees (
    id         serial PRIMARY KEY,
    manager_id integer REFERENCES public.employees (id),
    name       text
);


-- ---------------------------------------------------------------------------
-- Two foreign keys on one table: must come back as two entries.
-- ---------------------------------------------------------------------------

CREATE TABLE public.reviews (
    id        serial PRIMARY KEY,
    book_id   integer REFERENCES public.books (id),
    author_id integer REFERENCES public.authors (id)
);


-- ---------------------------------------------------------------------------
-- No primary key: get_primary_key must return an empty list, not raise.
-- ---------------------------------------------------------------------------

CREATE TABLE public.no_pk (
    a integer,
    b integer
);


-- ---------------------------------------------------------------------------
-- A dropped column. Postgres keeps a tombstone in pg_attribute named
-- ........pg.dropped.N........; describe_table must not show it.
-- ---------------------------------------------------------------------------

CREATE TABLE public.with_dropped (
    id   serial PRIMARY KEY,
    keep text,
    gone text
);

ALTER TABLE public.with_dropped DROP COLUMN gone;


-- ---------------------------------------------------------------------------
-- An embedded double quote in the name. The privilege check in list_tables
-- must quote it correctly (the format() I-specifier doubles the quote) or
-- the whole statement fails.
-- Note: no literal percent signs anywhere in this file -- psycopg scans the
-- whole text for placeholders when it is executed as a single statement.
-- ---------------------------------------------------------------------------

CREATE TABLE public."weird ""name" (
    id integer PRIMARY KEY
);


-- ---------------------------------------------------------------------------
-- SELECT is revoked from the test role by conftest. list_tables must hide it,
-- because Inspector does no privilege filtering of its own.
-- ---------------------------------------------------------------------------

CREATE TABLE public.secret_table (
    x integer
);


-- ---------------------------------------------------------------------------
-- A view and a materialized view. information_schema.tables omits the
-- materialized view entirely; list_tables must still report it.
-- ---------------------------------------------------------------------------

CREATE VIEW public.recent_books AS
    SELECT * FROM public.books WHERE year > 1900;

CREATE MATERIALIZED VIEW public.book_stats AS
    SELECT year, count(*) AS count FROM public.books GROUP BY year;


-- ---------------------------------------------------------------------------
-- A second schema. list_schemas must show it; list_tables('public') must not
-- mix its tables in; and a cross-schema FK must report the target's schema
-- (Inspector returns referred_schema=None when the target is on search_path).
-- ---------------------------------------------------------------------------

CREATE TABLE sales.customers (
    id   serial PRIMARY KEY,
    name text
);

CREATE TABLE sales.orders_x (
    id      serial PRIMARY KEY,
    book_id integer REFERENCES public.books (id)
);
