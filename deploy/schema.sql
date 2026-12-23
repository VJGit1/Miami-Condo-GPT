-- Run as the owner of a fresh hosted database, then apply public-analytics.sql.
BEGIN;

CREATE TABLE public.core_condomarket (
    id bigint PRIMARY KEY,
    name text NOT NULL
);

CREATE TABLE public.core_condobuilding (
    id bigint PRIMARY KEY,
    alt_name text,
    address text NOT NULL,
    year_built integer,
    approved boolean NOT NULL DEFAULT true,
    market_id bigint REFERENCES public.core_condomarket (id)
);

CREATE TABLE public.core_condounit (
    id bigint PRIMARY KEY,
    building_id bigint REFERENCES public.core_condobuilding (id),
    unit_no text,
    beds integer,
    full_baths integer,
    sf integer,
    blacklist boolean NOT NULL DEFAULT false
);

CREATE TABLE public.core_condosale (
    id text PRIMARY KEY,
    condo_unit_id bigint NOT NULL REFERENCES public.core_condounit (id),
    closing_date date,
    sale_price numeric,
    blacklist boolean NOT NULL DEFAULT false
);

REVOKE CREATE ON SCHEMA public FROM PUBLIC;

COMMIT;
