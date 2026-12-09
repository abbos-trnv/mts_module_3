\set ON_ERROR_STOP on
\timing on
BEGIN;
SELECT current_user, current_database();
DO $$ BEGIN
 IF current_user <> {{EXPECTED_USER}} OR current_database() <> 'idp' THEN
   RAISE EXCEPTION 'Unexpected database identity';
 END IF;
END $$;

-- TEXT staging preserves the actual file order; casts happen during INSERT.
-- No reject limit: malformed records fail the load rather than disappearing.
CREATE EXTERNAL TABLE {{EXT}} ({{COLUMNS}})
LOCATION ({{URL}}) FORMAT 'CSV' (HEADER DELIMITER ',');
SELECT 'external_rows' AS check_name, count(*) FROM {{EXT}};
DO $$ BEGIN
 IF (SELECT count(*) FROM {{EXT}}) <> {{ROWS}} THEN
   RAISE EXCEPTION 'External count differs from parsed source CSV';
 END IF;
END $$;

CREATE TABLE {{TAXI}} (
 trip_id BIGINT NOT NULL,
 pickup_at TIMESTAMP,
 pickup_location_id INTEGER,
 trip_distance NUMERIC,
 total_amount NUMERIC
) DISTRIBUTED BY (trip_id);
INSERT INTO {{TAXI}}
SELECT row_number() OVER (),
 NULLIF({{PICKUP}}, '')::TIMESTAMP,
 NULLIF({{LOCATION}}, '')::INTEGER,
 NULLIF({{DISTANCE}}, '')::NUMERIC,
 NULLIF({{AMOUNT}}, '')::NUMERIC
FROM {{EXT}};
ANALYZE {{TAXI}};
SELECT 'internal_rows' AS check_name, count(*) FROM {{TAXI}};
SELECT gp_segment_id, count(*) AS rows_on_segment
FROM {{TAXI}} GROUP BY gp_segment_id ORDER BY gp_segment_id;
DO $$ DECLARE n BIGINT; lo BIGINT; hi BIGINT; segments INTEGER;
BEGIN
 SELECT count(*) INTO n FROM {{TAXI}};
 IF n <> {{ROWS}} THEN RAISE EXCEPTION 'Internal count mismatch'; END IF;
 SELECT count(*), min(c), max(c) INTO segments, lo, hi
 FROM (SELECT gp_segment_id, count(*) c FROM {{TAXI}}
       GROUP BY gp_segment_id) d;
 IF segments <> 2 OR lo = 0 OR hi::NUMERIC / lo > 2 THEN
   RAISE EXCEPTION 'Expected both segments with skew <= 2';
 END IF;
 IF EXISTS (SELECT 1 FROM {{TAXI}} WHERE gp_segment_id NOT IN (0, 1)) THEN
   RAISE EXCEPTION 'Unexpected segment IDs';
 END IF;
END $$;

-- Analytics 1: day-level metrics and data-quality visibility.
SELECT pickup_at::DATE AS trip_day, count(*) AS trips,
 sum(total_amount) AS revenue, avg(trip_distance) AS avg_distance,
 count(*) FILTER (WHERE total_amount IS NULL) AS missing_amount
FROM {{TAXI}} GROUP BY 1 ORDER BY 1;
-- Analytics 2: reference-table JOIN, including unknown pickup zones.
SELECT {{ZONE_NAME}} AS pickup_zone, count(*) AS trips,
 sum(t.total_amount) AS revenue
FROM {{TAXI}} t LEFT JOIN public.taxi_zones z
 ON t.pickup_location_id = {{ZONE_ID}}
GROUP BY 1 ORDER BY revenue DESC NULLS LAST LIMIT 20;
SELECT count(*) AS unmatched_zone_trips
FROM {{TAXI}} t LEFT JOIN public.taxi_zones z
 ON t.pickup_location_id = {{ZONE_ID}} WHERE {{ZONE_ID}} IS NULL;

CREATE TABLE {{DAILY}} AS
SELECT pickup_at::DATE AS trip_day, count(*) AS trips,
 sum(total_amount) AS revenue, avg(trip_distance) AS avg_distance
FROM {{TAXI}} GROUP BY 1
DISTRIBUTED BY (trip_day);
ANALYZE {{DAILY}};
SELECT * FROM {{DAILY}} ORDER BY trip_day;
DO $$ BEGIN
 IF (SELECT sum(trips) FROM {{DAILY}}) <> {{ROWS}} THEN
   RAISE EXCEPTION 'Daily aggregate row counts do not reconcile';
 END IF;
 IF pg_total_relation_size({{TAXI_REG}}::regclass) +
    pg_total_relation_size({{DAILY_REG}}::regclass) > 1073741824 THEN
   RAISE EXCEPTION 'Data size exceeds 1 GiB';
 END IF;
END $$;
SELECT {{TAXI_REG}} AS relation, pg_total_relation_size({{TAXI_REG}}::regclass) AS bytes
UNION ALL
SELECT {{DAILY_REG}}, pg_total_relation_size({{DAILY_REG}}::regclass);
DROP EXTERNAL TABLE {{EXT}};
COMMIT;
SELECT to_regclass({{TAXI_REG}}) AS retained_table;
