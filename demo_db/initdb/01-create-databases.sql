-- Runs once, when the Postgres container starts with an empty data volume
-- (docker-compose.yml mounts this folder at /docker-entrypoint-initdb.d).
-- The container already created the "toolbridge" database from POSTGRES_DB.
-- Tables, roles and data are created later by `uv run python -m demo_db.seed`.

-- The fake "customer system" the gateway reads from.
CREATE DATABASE customer_demo;

-- Least privilege: by default every role may connect to every database.
-- Take that away; demo_db/schema.sql grants CONNECT back only where it is needed.
REVOKE CONNECT ON DATABASE customer_demo FROM PUBLIC;
REVOKE CONNECT ON DATABASE toolbridge FROM PUBLIC;
REVOKE CONNECT ON DATABASE postgres FROM PUBLIC;
