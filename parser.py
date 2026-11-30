import json
import re
from datetime import datetime, timedelta
from concurrent.futures import ThreadPoolExecutor, as_completed
from curl_cffi import requests
import pdfplumber

PAGE_URL = "https://narfu.ru" + "/ltk/obrazovatelnaya/raspisanie/"
GROUP = "184603"

session = requests.Session(impersonate="chrome")

def get_live_ru_proxies():
    sources = [
        "https://jsdelivr.net",
        "https://githubusercontent.com",
        "https://proxyscrape.com"
    ]
    proxies = set()
    for u in sources:
        try:
            r = session.get(u, timeout=12)
            if r.status_code == 200:
                for line in r.text.splitlines():
                    line = line.strip()
                    if line.startswith("http://") or line.startswith("https://"):
                        proxies.add(line)
                    elif re.match(r"^\d+\.\d+\.\d+\.\d+:\d+$", line):
                        proxies.add("http://" + line)
        except Exception:
            pass
    return list(proxies)

WORKING_PROXY = None

def try_single_proxy(url, proxy):
    try:
        px = {"http": proxy, "https": proxy} if proxy else None
        resp = requests.get(url, proxies=px, impersonate="chrome", timeout=10)
        if resp.status_code == 200 and len(resp.content) > 1000:
            return proxy, resp.content
    except Exception:
        pass
    return None, None

def fetch_ru(url):
    global WORKING_PROXY
    if WORKING_PROXY:
        px, data = try_single_proxy(url, WORKING_PROXY)
        if data:
            return data

    _, direct_data = try_single_proxy(url, None)
    if direct_data:
        WORKING_PROXY = None
        return direct_data

    ru_list = get_live_ru_proxies()
    with ThreadPoolExecutor(max_workers=15) as pool:
        futures = {pool.submit(try_single_proxy, url, p): p for p in ru_list}
        for future in as_completed(futures):
            px, data = future.result()
            if data:
                WORKING_PROXY = px
                pool.shutdown(wait=False, cancel_futures=True)
                return data

    raise RuntimeError(f"Не удалось открыть {url}")

def parse_single_pdf(pdf_bytes):
    with open("temp.pdf", "wb") as f:
        f.write(pdf_bytes)

    days = ["ПОНЕДЕЛЬНИК", "ВТОРНИК", "СРЕДА", "ЧЕТВЕРГ", "ПЯТНИЦА", "СУББОТА"]
    week_schedule = {d: [] for d in days}
    week_title = ""
    start_date = None

    with pdfplumber.open("temp.pdf") as pdf:
        for page in pdf.pages:
            text = page.extract_text() or ""
            if GROUP not in text:
                continue

            m_week = re.search(rf"РАСПИСАНИЕ\s+ГРУППЫ\s+{GROUP}\s+([^\n]+)", text)
            if m_week:
                week_title = m_week.group(1).strip()
                m_start = re.search(r"(\d{2}\.\d{2}\.\d{4})", week_title)
                if m_start:
                    start_date = datetime.strptime(m_start.group(1), "%d.%m.%Y")

            words = page.extract_words()
            grp_word = next((w for w in words if GROUP in w["text"]), None)
            if not grp_word:
                continue

            def get_top(tbl):
                _, top_y, _, _ = tbl.bbox
                return top_y

            tables = sorted(page.find_tables(), key=get_top)
            target_table = next((t for t in tables if get_top(t) > grp_word["top"] - 5), None)
            if not target_table:
                continue

            rows = target_table.extract()
            pair_counter = 0

            for row in rows:
                cells = [re.sub(r"\s+", " ", c).strip() if c else "" for c in row]
                row_joined = " ".join(cells)
                if "Понедельник" in row_joined or "Время" in row_joined:
                    continue

                if len(cells) >= 6:
                    first_cell = next(iter(cells))
                    pair_num = first_cell if first_cell.isdigit() else str(pair_counter + 1)
                    pair_counter += 1
                    day_cells = cells[-6:]

                    for d_name, cell_val in zip(days, day_cells):
                        if cell_val and "---" not in cell_val:
                            week_schedule[d_name].append(f"{pair_num}. {cell_val}")
            break

    by_dates = {}
    if start_date:
        for idx, d_name in enumerate(days):
            date_key = (start_date + timedelta(days=idx)).strftime("%Y-%m-%d")
            by_dates[date_key] = week_schedule[d_name]

    return week_title, week_schedule, by_dates

try:
    html = fetch_ru(PAGE_URL).decode("utf-8", errors="ignore")
except Exception as e:
    print("Пропускаем цикл обновления:", e)
    raise SystemExit(0)

links = re.findall(r'href="([^"]+\.pdf)"[^>]*>\s*неделя\s+с', html, re.IGNORECASE)
if not links:
    links = [l for l in re.findall(r'href="([^"]+\.pdf)"', html, re.IGNORECASE) if "upload" in l.lower()]

recent_links = links[-2:]
all_dates = {}
latest_schedule = {}
latest_week = ""
latest_pdf = ""

for raw_link in recent_links:
    full_url = raw_link if raw_link.startswith("http") else "https://narfu.ru" + ("" if raw_link.startswith("/") else "/") + raw_link
    try:
        pdf_bytes = fetch_ru(full_url)
        w_title, w_sched, w_dates = parse_single_pdf(pdf_bytes)
        all_dates.update(w_dates)
        latest_schedule = w_sched
        latest_week = w_title
        latest_pdf = full_url
    except Exception as e:
        print("Ошибка разбора PDF:", full_url, e)

output = {
    "group": GROUP,
    "week": latest_week,
    "pdf_url": latest_pdf,
    "dates": all_dates,
    "schedule": latest_schedule
}

with open("schedule.json", "w", encoding="utf-8") as f:
    json.dump(output, f, ensure_ascii=False, indent=2)

print("Обновлено дат:", len(all_dates))
