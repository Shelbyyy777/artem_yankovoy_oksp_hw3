"""Одна ступень k6, отдельная статистика и очистка только собственных записей."""
import json
import os
from pathlib import Path
import subprocess
import sys
import time
import psycopg

version, mode, rate, folder = sys.argv[1:]
run = f"{version}-{mode}-{rate}"
dest = Path(folder).resolve()
dest.mkdir(parents=True, exist_ok=True)
db = psycopg.connect(os.environ["DATABASE_URL"], autocommit=True)
db.execute("SET search_path=artem_yankovoy,public")
# Перед каждым запуском проверяем базовые количества.
def count():
    return db.execute("SELECT count(*) FROM appointments").fetchone()[0]
assert count() == 50000
db.execute("SELECT pg_stat_statements_reset()")
warm = int(os.getenv("WARM", "10"))
measure = int(os.getenv("SECONDS_MEASURE", "60"))

def process_table():
    records = {}
    for folder in Path("/proc").iterdir():
        if not folder.name.isdecimal():
            continue
        try:
            values = (folder / "stat").read_text().rsplit(")", 1)[1].split()
            records[int(folder.name)] = (int(values[1]), sum(map(int, values[11:13])),
                                          sum(map(int, values[13:15])))
        except (OSError, ValueError, IndexError):
            continue
    return records

def sample():
    records = process_table()
    def tree(pid):
        own = records.get(pid)
        if own is None:
            return 0
        return own[1] + own[2] + sum(tree(child) for child, v in records.items() if v[0] == pid)
    return {"POSTGRES_PID": tree(int(os.environ["POSTGRES_PID"])),
            "API_PID": records.get(int(os.environ["API_PID"]), (0,0,0))[1]}

def wait_until(process, target):
    while process.poll() is None and (left := target - time.monotonic()) > 0:
        time.sleep(min(left, .2))

with (dest / f"{run}.log").open("w") as log:
    issued = time.monotonic()
    process = subprocess.Popen(
        ["k6", "run", "--quiet", "--no-color", str(Path(__file__).with_name("load.js"))],
        stdout=log, stderr=subprocess.STDOUT,
        env={**os.environ, "RUN": run, "MODE": mode, "RATE": rate,
             "SUMMARY_PATH": str(dest / f"{run}.json")},
    )
    wait_until(process, issued + warm + 1)
    t0, a = time.monotonic(), sample()
    wait_until(process, issued + warm + measure + 1)
    t1, b = time.monotonic(), sample()
    rc = process.wait()

# После таймаута HTTP сервер ещё может завершать бронирование.
# Перед очисткой ждём завершения локального рабочего процесса API.
if os.getenv("STOP_API_AFTER_RUN") == "1":
    import signal
    pid = int(os.environ["API_PID"])
    os.kill(pid, signal.SIGTERM)
    end = time.monotonic() + 40
    while Path(f"/proc/{pid}/stat").exists():
        try:
            state = Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()[0]
        except FileNotFoundError:
            break
        if state == "Z":
            break
        if time.monotonic() > end:
            raise TimeoutError("API did not finish its requests before cleanup")
        time.sleep(.15)

sql = db.execute("""SELECT left(query,240), calls, round(total_exec_time::numeric,2)
                    FROM pg_stat_statements
                    WHERE query NOT LIKE '%pg_stat_statements%'
                    ORDER BY total_exec_time DESC LIMIT 10""").fetchall()
sql_total = db.execute("SELECT coalesce(sum(total_exec_time),0) FROM pg_stat_statements").fetchone()[0]
cleaned = db.execute("DELETE FROM appointments WHERE client_name LIKE %s", (f"load3|{run}|%",)).rowcount
# Восстанавливаем также счётчик ID перед следующей ступенью.
db.execute("SELECT setval(pg_get_serial_sequence('appointments','id'), 50000, true)")
assert count() == 50000
hz = os.sysconf('SC_CLK_TCK')
stats = {k: round((b[k] - a[k]) * 100 / hz / max(t1 - t0,.001), 2) for k in b}
(dst := dest / f"{run}.resources.json").write_text(json.dumps({
    "exit_code": rc, "seconds": round(t1 - t0, 3), "cpu_one_core_percent": stats,
    "sql": sql, "sql_exec_ms_total": round(sql_total,2), "cleaned": cleaned, "appointments_after": count(),
}, ensure_ascii=False, default=str, indent=2))
if rc or not (dest / f"{run}.json").exists():
    raise SystemExit(f"{run}: k6 failed; see {run}.log")
data = json.loads((dest / f"{run}.json").read_text())["metrics"]
print(run, {k: data.get(k, {}).get("values") for k in ("client_ms","target_requests","target_errors","dropped_iterations","slot_cache_hit")}, stats, flush=True)
