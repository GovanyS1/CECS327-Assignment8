"""Print device identities and sensor keys without printing secrets or readings."""
import argparse
from database import PostgresStore
from engine import load_config
from psycopg import sql

p = argparse.ArgumentParser()
p.add_argument("--config", default="config.local.json")
p.add_argument("--house", choices=["A", "B"], required=True)
args = p.parse_args()
store = PostgresStore(load_config(args.config)["databases"][args.house])
with store.connect() as conn, conn.cursor() as cur:
    cur.execute(sql.SQL("""
        SELECT payload->>'parent_asset_uid', payload->>'board_name',
               array_agg(DISTINCT k ORDER BY k), COUNT(DISTINCT id)
        FROM {}.{} CROSS JOIN LATERAL json_object_keys(payload::json) AS keys(k)
        GROUP BY 1,2 ORDER BY 1,2
    """).format(sql.Identifier(store.schema), sql.Identifier(store.table)))
    for uid, board, keys, count in cur:
        print(uid, board, count, keys)
