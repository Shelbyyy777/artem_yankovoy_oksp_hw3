"""Снимки живого приложения и локального просмотра Redis; без подмены ответов."""
import html
import json
import os
from pathlib import Path
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from playwright.sync_api import sync_playwright
from redis import Redis

dest = Path(sys.argv[1]).resolve()
redis = Redis.from_url(os.environ["SLOTS_REDIS_URL"], decode_responses=True)
base = os.environ.get("BASE_URL", "http://127.0.0.1:8800")

STYLE = """<meta charset=utf-8><style>body{background:#f4f6fb;padding:34px;
font:16px sans-serif;color:#14263f}article{padding:24px;background:white;border-radius:12px;
box-shadow:0 2px 14px #dde2eb} h1{font-size:24px;margin-top:0} pre{overflow-wrap:anywhere;white-space:pre-wrap;
font:15px/1.45 monospace;background:#0b1528;color:#e3edf8;padding:22px;border-radius:8px} small{color:#40587a}</style>"""


class Viewer(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path == "/redis":
            pattern = "artem_yankovoy:slots:*:sp=1:svc=1:from=2027-09-30*:n=6:*"
            keys = sorted(redis.scan_iter(match=pattern))
            if not keys:
                self.send_error(404)
                return
            key = keys[-1]
            raw = redis.get(key)
            payload = json.loads(raw)
            output = (f"GET {key}\nTTL: {redis.ttl(key)} с · Значение: {len(raw.encode())} байт\n\n"
                      + json.dumps(payload, ensure_ascii=False))
            title, subtitle = "Redis · Просмотр записи", "Живое чтение локального Redis: GET и TTL (учебный стенд)"
        elif self.path in ("/journal", "/plan-before", "/plan-after"):
            before = self.path != "/plan-after"
            record = (dest / ("sql-before.txt" if before else "sql-after.txt")).read_text()
            split = record.split("EXPLAIN (ANALYZE, BUFFERS)\n", 1)
            if self.path == "/journal":
                output = split[0]
                title, subtitle = "Журнал обращений к PostgreSQL", "Исходная версия: фактические вызовы GET /api/slots"
            else:
                output = "EXPLAIN (ANALYZE, BUFFERS)\n" + split[1]
                title, subtitle = "План выполнения PostgreSQL", "До изменения SQL" if before else "После изменения SQL"
        else:
            self.send_error(404)
            return
        text = STYLE + f"<article><h1>{title}</h1><small>{subtitle}</small><pre>{html.escape(output)}</pre></article>"
        body = text.encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.end_headers()
        self.wfile.write(body)


with ThreadingHTTPServer(("127.0.0.1", 8890), Viewer) as server:
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        with sync_playwright() as pw:
            browser = pw.chromium.launch(executable_path=os.getenv("CHROMIUM", "/usr/bin/chromium"),
                args=["--no-sandbox", "--disable-dev-shm-usage", "--disable-gpu", "--no-zygote", "--single-process"])
            page = browser.new_page(viewport={"width": 1440, "height": 970}, device_scale_factor=1, locale="ru-RU")
            page.goto(base)
            page.fill("#login-password", os.environ["DEMO_PASSWORD"])
            page.locator("#login-form button[type=submit]").click()
            page.wait_for_function("document.querySelector('#slot-specialist').options.length > 10")
            page.select_option("#service-select", "1")
            page.select_option("#slot-specialist", "1")
            page.fill("#slots-from", "2027-09-30")
            page.fill("#slots-to", "2027-10-01")
            with page.expect_response(lambda r: "/api/slots?" in r.url and "2027-09-30" in r.url) as r:
                page.locator("#slots-filter button[type=submit]").click()
            assert r.value.ok
            page.wait_for_function("document.querySelectorAll('#slots-list .slot-button').length === 3")
            page.locator("#slots-list .slot-button").first.click()
            page.fill("#client-name", "load3|ui|Снимок расписания")
            page.click("#book-button")
            page.wait_for_function("document.querySelectorAll('#slots-list .slot-button').length === 2")
            page.get_by_role("button", name="Отменить запись").wait_for()
            page.locator(".schedule-card").screenshot(path=str(dest / "app_booked.png"))
            page.get_by_role("button", name="Отменить запись").click()
            page.wait_for_function("document.querySelectorAll('#slots-list .slot-button').length === 3")
            page.locator(".schedule-card").screenshot(path=str(dest / "app_cancelled.png"))
            for url, name in (("redis", "redis"), ("journal", "sql_journal"), ("plan-before", "sql_plan_before"), ("plan-after", "sql_plan_after")):
                response = page.goto("http://127.0.0.1:8890/" + url)
                if response is None or response.status != 200:
                    raise RuntimeError(f"Unable to capture {url}")
                page.locator("article").screenshot(path=str(dest / (name + ".png")))
            browser.close()
    finally:
        server.shutdown()
