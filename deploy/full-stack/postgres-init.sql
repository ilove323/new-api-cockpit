-- Bootstrap a fresh Cockpit database only. Never replace an existing password.
\set ON_ERROR_STOP on
\getenv reader_password READER_DB_PASSWORD
\getenv monitor_password MONITOR_DB_PASSWORD
SELECT format('CREATE ROLE cockpit_reader LOGIN PASSWORD %L', :'reader_password')
 WHERE NOT EXISTS (SELECT FROM pg_roles WHERE rolname='cockpit_reader') \gexec
SELECT format('CREATE ROLE cockpit_monitor LOGIN PASSWORD %L', :'monitor_password')
 WHERE NOT EXISTS (SELECT FROM pg_roles WHERE rolname='cockpit_monitor') \gexec
SELECT 'CREATE DATABASE new_api_cockpit OWNER cockpit_monitor'
 WHERE NOT EXISTS (SELECT FROM pg_database WHERE datname='new_api_cockpit') \gexec
GRANT CONNECT ON DATABASE new_api TO cockpit_reader;
REVOKE CONNECT ON DATABASE new_api_cockpit FROM PUBLIC;
GRANT CONNECT ON DATABASE new_api_cockpit TO cockpit_monitor;
