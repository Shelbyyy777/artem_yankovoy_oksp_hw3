"""Measure read-only availability requests through the same reverse proxy."""
import concurrent.futures
import json
import math
import os
import statistics
import sys
import threading
import time
from collections import Counter
from pathlib import Path

import httpx

URL = os.getenv("SCALE_URL", "http://127.0.0.1:18080")
QUERY = {"specialist_id": 1, "service_id": 1, "from_at": "2027-09-30T00:00:00",
         "to_at": "2027-10-01T00:00:00"}
CLIENTS = 8
SAMPLES = 80
WARMUP = 8


def main():
    replicas, label = int(sys.argv[1]), sys.argv[2]
    with httpx.Client(base_url=URL, trust_env=False) as setup:
        setup.post("/api/login", json={"username": os.environ["DEMO_USERNAME"],
                                       "password": os.environ["DEMO_PASSWORD"]}).raise_for_status()
        reference = setup.get("/api/slots", params=QUERY)
        reference.raise_for_status()
        body, cookies = reference.json(), dict(setup.cookies)
        assert body["total"] == 3, body

    start = 0.0

    def start_clock():
        nonlocal start
        start = time.perf_counter()

    barrier = threading.Barrier(CLIENTS + 1, action=start_clock)

    def worker():
        rows = []
        with httpx.Client(base_url=URL, cookies=cookies, trust_env=False, timeout=15) as client:
            for _ in range(WARMUP):
                client.get("/api/slots", params=QUERY).raise_for_status()
            barrier.wait(timeout=45)
            for _ in range(SAMPLES):
                started = time.perf_counter()
                try:
                    r = client.get("/api/slots", params=QUERY)
                    elapsed = (time.perf_counter() - started) * 1000
                    valid = r.status_code == 200 and r.json() == body
                    rows.append((elapsed, r.headers.get("X-Upstream", ""), valid))
                except (httpx.HTTPError, ValueError):
                    rows.append(((time.perf_counter() - started) * 1000, "", False))
        return rows

    with concurrent.futures.ThreadPoolExecutor(CLIENTS) as pool:
        jobs = [pool.submit(worker) for _ in range(CLIENTS)]
        barrier.wait(timeout=45)
        rows = [row for job in jobs for row in job.result()]
        seconds = time.perf_counter() - start
    times = sorted(row[0] for row in rows)
    backends = dict(Counter(row[1] for row in rows))
    errors = sum(not row[2] for row in rows)
    result = dict(label=label, replicas=replicas, clients=CLIENTS, requests=len(rows),
                  elapsed_s=round(seconds, 3), rps=round((len(rows)-errors)/seconds, 2),
                  p50_ms=round(statistics.median(times), 2),
                  p95_ms=round(times[math.ceil(.95*len(times))-1], 2),
                  errors=errors, upstream=backends)
    (Path(os.getenv("RESULT_DIR", ".")) / f"scale-{label}.json").write_text(json.dumps({"summary":result,"samples":rows}))
    print("SCALE_RESULT", json.dumps(result), flush=True)
    if errors or len(backends) != replicas or "" in backends:
        raise SystemExit("Incorrect responses or unexpected proxy distribution")


if __name__ == "__main__":
    main()
