"""Журнал реальных SQL-вызовов и EXPLAIN (запускается на копии учебной БД)."""
from time import perf_counter
from fastapi.testclient import TestClient
import hashlib
import json
import os
from app.db import Database, connect
from app.main import create_app

work = []
real = Database._query

def observed(self, sql, params=None, mode="all"):
    start = perf_counter()
    result = real(self, sql, params, mode)
    work.append((sql, params, (perf_counter() - start) * 1000))
    return result

Database._query = observed
query = dict(specialist_id=1, service_id=1, from_at="2027-09-30T00:00:00", to_at="2027-10-01T00:00:00")
with TestClient(create_app()) as client:
    login = client.post("/api/login", json=dict(username="artem_yankovoy", password=os.environ["DEMO_PASSWORD"]))
    login.raise_for_status()
    work.clear()
    r = client.get("/api/slots", params=query)
    r.raise_for_status()
    body = r.json()
    canonical = json.dumps(body, sort_keys=True, ensure_ascii=False).encode()
    print("GET /api/slots", query)
    print("HTTP", r.status_code, "items", len(body["items"]), "total", body["total"],
          "slot ids", [v["id"] for v in body["items"]])
    print("sha256", hashlib.sha256(canonical).hexdigest())
    print("X-DB-Queries:", r.headers["X-DB-Queries"], "X-App-Time-Ms:", r.headers["X-App-Time-Ms"])
    print("\nЖУРНАЛ SQL")
    assert len(work) == int(r.headers["X-DB-Queries"])
    for i, (sql, params, elapsed) in enumerate(work, start=1):
        print(f"\n[{i}] {elapsed:.3f} ms  {' '.join(sql.split())}\nparams: {params}")
    sql, params, _ = max((x for x in work if "FROM slots t" in x[0]), key=lambda x: x[2])
    with connect() as connection:
        connection.execute("SET TRANSACTION READ ONLY")
        rows = connection.execute("EXPLAIN (ANALYZE, BUFFERS) " + sql, params).fetchall()
        print("\nEXPLAIN (ANALYZE, BUFFERS)")
        for row in rows:
            print(row["QUERY PLAN"])
