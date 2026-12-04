import os
import sys
import time
import json
from pathlib import Path
import httpx

name, save = sys.argv[1:]
base = os.environ.get("BASE_URL", "http://127.0.0.1:8800")
query = dict(specialist_id=1, service_id=1, from_at="2027-09-30T00:00:00", to_at="2027-10-01T00:00:00")
rows = []
with httpx.Client(base_url=base, timeout=15, trust_env=False) as client:
    client.post("/api/login", json={"username": "artem_yankovoy", "password": os.environ["DEMO_PASSWORD"]}).raise_for_status()
    for _ in range(2 if name == "redis" else 1):
        start = time.perf_counter()
        response = client.get("/api/slots", params=query)
        ms = (time.perf_counter() - start) * 1000
        response.raise_for_status()
        rows.append(dict(mode=response.headers.get("X-Slots-Cache", "OFF"), elapsed_ms=round(ms, 3),
                         app_ms=float(response.headers["X-App-Time-Ms"]),
                         sql=int(response.headers["X-DB-Queries"]), body=response.json()))
if name == "redis":
    assert [r["mode"] for r in rows] == ["MISS", "HIT"]
    assert rows[0]["body"] == rows[1]["body"]
else:
    assert rows[0]["mode"] == "OFF"
Path(save).write_text(json.dumps(rows, ensure_ascii=False, indent=2))
