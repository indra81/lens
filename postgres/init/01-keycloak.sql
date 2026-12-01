-- Runs once, on first start of an empty data volume.
-- Gives Keycloak its own database and user next to the "lens" database.
-- (.sql rather than .sh: works even where the mounted file isn't executable.)
\getenv kc_password KEYCLOAK_DB_PASSWORD
CREATE USER keycloak WITH PASSWORD :'kc_password';
CREATE DATABASE keycloak OWNER keycloak;
