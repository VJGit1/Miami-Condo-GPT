-- Run as the owner of the four core condo tables.
CREATE SCHEMA IF NOT EXISTS condo_public;
REVOKE ALL ON SCHEMA condo_public FROM PUBLIC;

CREATE OR REPLACE VIEW condo_public._eligible_sales AS
SELECT b.id AS building_id,
       COALESCE(NULLIF(b.alt_name, ''), b.address) AS building_name,
       b.address, m.id AS market_id, u.id AS unit_id, s.closing_date, s.sale_price
FROM public.core_condosale AS s
JOIN public.core_condounit AS u ON u.id = s.condo_unit_id
JOIN public.core_condobuilding AS b ON b.id = u.building_id
LEFT JOIN public.core_condomarket AS m ON m.id = b.market_id
WHERE b.approved AND NOT u.blacklist AND NOT s.blacklist
  AND m.name IS DISTINCT FROM 'Miami-Dade';

CREATE OR REPLACE VIEW condo_public.eligible_sales AS
SELECT building_id, building_name, address, closing_date, sale_price
FROM condo_public._eligible_sales;

CREATE OR REPLACE VIEW condo_public.coverage AS
SELECT COUNT(DISTINCT building_id) AS buildings,
       COUNT(DISTINCT unit_id) AS units,
       COUNT(DISTINCT market_id) AS markets,
       COUNT(*) AS sales,
       EXTRACT(YEAR FROM MIN(closing_date))::integer AS first_year,
       EXTRACT(YEAR FROM MAX(closing_date))::integer AS last_year
FROM condo_public._eligible_sales;
