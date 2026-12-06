"""Read sensor values from each house's existing PostgreSQL database."""
import os
from engine import Reading


class PostgresStore:
    def __init__(self, settings):
        self.env = settings["dsn_env"]
        self.table = settings.get("table", "sensor_data_virtual")
        self.schema = settings.get("schema", "public")

    def connect(self):
        import psycopg
        dsn = os.environ.get(self.env)
        if not dsn:
            raise RuntimeError(f"Set {self.env} before starting the server")
        conn = psycopg.connect(dsn, connect_timeout=8, sslmode="require")
        conn.read_only = True
        return conn

    def fetch(self, device, metric, start, end):
        from psycopg import sql
        # DataNiz payload.timestamp is Unix time; normalize milliseconds if present.
        # The guarded cast ignores malformed or missing timestamps.
        # Regex braces are doubled because sql.SQL.format treats {} as placeholders.
        statement = sql.SQL("""
            WITH records AS (
                SELECT CASE
                    WHEN payload->>'timestamp' ~ '^[0-9]{{1,16}}([.][0-9]+)?$'
                    THEN CASE
                        WHEN (payload->>'timestamp')::double precision >= 100000000000
                        THEN (payload->>'timestamp')::double precision / 1000
                        ELSE (payload->>'timestamp')::double precision
                    END
                END AS event_time, payload->>%s AS value
                FROM {}.{}
                WHERE payload->>'parent_asset_uid' = %s
            )
            SELECT event_time, value FROM records
            WHERE event_time >= %s AND event_time < %s AND value IS NOT NULL
            ORDER BY event_time
        """).format(sql.Identifier(self.schema), sql.Identifier(self.table))
        with self.connect() as conn, conn.cursor() as cur:
            cur.execute("SET LOCAL statement_timeout = '20s'")
            cur.execute(statement, (device.sensors[metric]["key"], device.uid, start, end))
            readings = []
            for t, v in cur:
                try:
                    readings.append(Reading(float(t), float(v)))
                except (TypeError, ValueError):
                    continue
            return readings
