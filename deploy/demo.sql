-- Optional fictional data. Run after deploy/schema.sql.
BEGIN;

INSERT INTO public.core_condomarket (id, name)
VALUES (1, 'South Beach'), (2, 'South of Fifth');

INSERT INTO public.core_condobuilding (id, alt_name, address, year_built, market_id)
VALUES
    (1, 'Demo Harbor Point', '101 Demo Drive', 2004, 1),
    (2, 'Demo Palm View', '202 Demo Avenue', 2010, 1),
    (3, 'Demo Shore Court', '303 Demo Court', 2018, 2);

INSERT INTO public.core_condounit (id, building_id, unit_no, beds, full_baths, sf)
VALUES
    (1, 1, '101', 1, 1, 850),
    (2, 1, '205', 2, 2, 1250),
    (3, 1, '303', 2, 2, 1400),
    (4, 2, '110', 1, 1, 920),
    (5, 2, '410', 2, 2, 1380),
    (6, 3, '701', 3, 3, 2110),
    (7, 3, '702', 2, 2, 1730);

INSERT INTO public.core_condosale (id, condo_unit_id, closing_date, sale_price)
VALUES
    (1, 1, '2020-05-15', 425000),
    (2, 1, '2023-02-12', 560000),
    (3, 2, '2023-04-22', 785000),
    (4, 3, '2023-08-05', 820000),
    (5, 2, '2023-12-20', 815000),
    (6, 4, '2023-03-18', 595000),
    (7, 5, '2023-06-05', 945000),
    (8, 4, '2023-11-16', 630000),
    (9, 6, '2023-01-21', 1780000),
    (10, 7, '2023-09-23', 1420000),
    (11, 6, '2024-05-11', 1860000);

COMMIT;
