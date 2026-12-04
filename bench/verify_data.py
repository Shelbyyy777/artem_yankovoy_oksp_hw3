"""Проверка предметных данных по контрольным суммам исходного набора."""
import json
import os
from pathlib import Path
import sys
import psycopg
from psycopg import sql

seed = json.loads(Path(sys.argv[1]).read_text())
actual = {}
with psycopg.connect(os.environ["DATABASE_URL"]) as connection:
    connection.execute("SET TRANSACTION READ ONLY")
    connection.execute(sql.SQL("SET LOCAL search_path TO {}, public").format(sql.Identifier(seed["schema"])))
    for table, expected in seed["table_checksums_md5"].items():
        query = sql.SQL("""SELECT count(*), md5(coalesce(string_agg(row_to_json(t)::text,
                             E'\\n' ORDER BY id),'')) FROM {} t""").format(sql.Identifier(table))
        count, digest = connection.execute(query).fetchone()
        assert count == seed["counts"][table] and digest == expected, (table, count, digest, expected)
        actual[table] = {"count": count, "md5": digest}
print(json.dumps(actual, ensure_ascii=False, indent=2))
