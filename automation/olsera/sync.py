"""Read the merchant-visible Olsera report into SQLite and optionally Google Sheets."""
import argparse
import logging
from logging.handlers import RotatingFileHandler
import os
import re
import sqlite3
import time
from pathlib import Path
from urllib.parse import urlsplit

URL = "https://dashboardv2.olsera.co.id/reports/sales?path=salesdetails"
STATE = Path.home() / ".loyalink-olsera"
HEADERS = ["key", "order_no", "type", "date", "payment_time", "customer_id", "amount_idr"]
FIELDS = ["No. Pesanan", "Tanggal", "Pembayaran", "ID Pelanggan", "Total Penjualan"]
TAB = "OlseraReportSync"


def record(store, cells, href):
    path = urlsplit(href).path
    match = re.fullmatch(r"/sales/(completeorder|returnorder)/(\d+)/?", path)
    if not match:
        raise ValueError("Unrecognized order link")
    number, date, payment, customer, amount = cells
    money = re.fullmatch(r"(?:IDR|Rp)\s*(-?(?:\d{1,3}(?:\.\d{3})+|\d+))", amount.strip())
    if not money or not number:
        raise ValueError("Unrecognized order number or IDR amount")
    kind, internal = match.groups()
    return (f"{store}/{kind}/{internal}", number, kind, date, payment, customer,
            int(money[1].replace(".", "")))


def collect(page, store):
    page.goto(URL, wait_until="domcontentloaded")
    page.get_by_role("heading", name="Rincian Penjualan", exact=True).wait_for(timeout=45000)
    # Guard the tenant and payment filter before reading any customer-linked fields.
    from playwright.sync_api import TimeoutError as BrowserTimeout
    # A collapsed sidebar can hide the selected store control. Match only
    # current control values, never dropdown options or arbitrary page text.
    for expected, label in [(store, "toko"), ("Telah Bayar", "filter pembayaran")]:
        try:
            page.wait_for_function("""expected => {
                const norm = text => text.trim().replace(/\\s+/g, ' ').toLowerCase();
                return [...document.querySelectorAll('input, select')].some(el =>
                    [el.value, el.selectedOptions?.[0]?.textContent].some(v =>
                        typeof v === 'string' && norm(v) === norm(expected)));
            }""", arg=expected, timeout=20000)
        except BrowserTimeout:
            raise RuntimeError(f"Pilih {label} '{expected}' di dashboard Olsera, lalu ulangi.") from None
    table = page.locator("table").filter(has=page.get_by_role("columnheader", name="No. Pesanan", exact=True))
    table.wait_for()
    labels = [x.strip() for x in table.locator("th").all_inner_texts()]
    indices = [labels.index(field) for field in FIELDS]
    results = {}
    while True:
        page.locator(".el-loading-mask:visible").first.wait_for(state="hidden")
        rows = table.locator("tbody tr").evaluate_all("""rows => rows.map(r => ({
          href:r.querySelector('a')?.getAttribute('href'),
          cells:Array.from(r.querySelectorAll('td'),c=>c.innerText.trim())
        }))""")
        for row in rows:
            if not row["href"]:
                if len(row["cells"]) <= 1:
                    continue
                raise ValueError("Unexpected report row without an order link")
            item = record(store, [row["cells"][i] for i in indices], row["href"])
            results[item[0]] = item
        nxt = page.locator("button.btn-next:visible")
        if nxt.count() != 1:
            nearby = table.locator("xpath=ancestor::*[.//button[contains(@class, 'btn-next')]][1]").locator("button.btn-next:visible")
            if nearby.count() == 1:
                nxt = nearby
        if nxt.count() != 1:
            raise RuntimeError("Cannot verify pagination")
        if nxt.is_disabled():
            return list(results.values())
        first = table.locator("tbody a").first.get_attribute("href")
        nxt.click()
        page.wait_for_function("""before => {
          const t=Array.from(document.querySelectorAll('table')).find(t=>Array.from(t.querySelectorAll('th')).some(h=>h.innerText.trim()==='No. Pesanan'));
          const a=t?.querySelector('tbody a'); return a && a.getAttribute('href')!==before
        }""", arg=first, timeout=20000)


def persist(db, records):
    with db:
        db.execute("CREATE TABLE IF NOT EXISTS orders (key TEXT PRIMARY KEY, order_no TEXT, type TEXT, date TEXT, payment_time TEXT, customer_id TEXT, amount_idr INTEGER)")
        db.executemany("INSERT INTO orders VALUES (?,?,?,?,?,?,?) ON CONFLICT(key) DO UPDATE SET order_no=excluded.order_no, date=excluded.date, payment_time=excluded.payment_time, customer_id=excluded.customer_id, amount_idr=excluded.amount_idr", records)


def publish(db, sheet_id):
    import gspread
    book = gspread.service_account(filename=os.environ["GOOGLE_APPLICATION_CREDENTIALS"]).open_by_key(sheet_id)
    try:
        tab = book.worksheet(TAB)
    except gspread.WorksheetNotFound:
        tab = book.add_worksheet(title=TAB, rows=1000, cols=len(HEADERS))
    current = tab.get_all_values()
    if current and current[0] != HEADERS:
        raise RuntimeError("Destination headers differ from connector schema")
    existing = {r[0]: i for i, r in enumerate(current[1:], 2) if r}
    if len(existing) != len(current[1:]):
        raise RuntimeError("Duplicate or empty destination keys")
    changes = [] if current else [{"range":"A1:G1", "values":[HEADERS]}]
    last = max(1, len(current))
    for row in db.execute("SELECT * FROM orders ORDER BY key"):
        pos = existing.get(row[0])
        if pos and current[pos-1] == [str(v) for v in row]:
            continue
        if pos is None:
            last += 1
            pos = last
        changes.append({"range":f"A{pos}:G{pos}", "values":[list(row)]})
    if last > tab.row_count:
        tab.add_rows(last - tab.row_count)
    for i in range(0, len(changes), 300):
        tab.batch_update(changes[i:i+300], value_input_option="RAW")


def main():
    from playwright.sync_api import sync_playwright
    p = argparse.ArgumentParser()
    p.add_argument("--login", action="store_true")
    p.add_argument("--once", action="store_true")
    p.add_argument("--interval", type=int, default=300)
    args = p.parse_args()
    if args.interval < 60:
        p.error("Minimum interval is 60 seconds")
    STATE.mkdir(exist_ok=True, mode=0o700)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s",
                        handlers=[logging.StreamHandler(), RotatingFileHandler(STATE / "sync.log", maxBytes=500000, backupCount=2)])
    with sync_playwright() as pw:
        browser = pw.chromium.launch_persistent_context(STATE / "browser", headless=not args.login,
                                                        viewport={"width": 1600, "height": 1000}, timezone_id="Asia/Jakarta", accept_downloads=False)
        page = browser.pages[0] if browser.pages else browser.new_page()
        if args.login:
            page.goto(URL)
            input("Login ke Olsera, pilih toko dan buka Rincian Penjualan, lalu tekan Enter di sini. ")
            browser.close()
            return
        store = os.environ.get("OLSERA_STORE_NAME", "Jners Millecrepe & Cakes")
        with sqlite3.connect(STATE / "orders.sqlite3") as db:
            while True:
                try:
                    stage = "laporan Olsera"
                    records = collect(page, store)
                    stage = "penyimpanan lokal"
                    persist(db, records)
                    if os.environ.get("LOYALINK_SHEET_ID"):
                        stage = "Google Sheets"
                        publish(db, os.environ["LOYALINK_SHEET_ID"])
                    logging.info("Sync completed: %d report rows", len(records))
                except Exception as exc:
                    detail = str(exc).splitlines()[0][:220] if isinstance(exc, (RuntimeError, ValueError, sqlite3.Error)) else type(exc).__name__
                    if stage == "Google Sheets" and isinstance(exc, PermissionError):
                        detail = "Akses ditolak. Pastikan service account memiliki akses Editor ke Sheet Jners."
                    logging.error("Gagal pada tahap %s: %s", stage, detail)
                    if args.once:
                        raise SystemExit(1)
                if args.once:
                    break
                time.sleep(args.interval)


if __name__ == "__main__":
    main()
