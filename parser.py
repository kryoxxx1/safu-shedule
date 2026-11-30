import json
import re
from curl_cffi import requests
import pdfplumber

PAGE_URL = "https://narfu.ru" + "/ltk/obrazovatelnaya/raspisanie/"
GROUP = "184603"

session = requests.Session(impersonate="chrome")

def get_live_ru_proxies():
    urls = [
        "https://jsdelivr.net",
        "https://githubusercontent.com"
    ]
    proxies = []
    for u in urls:
        try:
            r = session.get(u, timeout=15)
            if r.status_code == 200:
                for line in r.text.splitlines():
                    line = line.strip()
                    if line.startswith("http"):
                        proxies.append(line)
                    elif re.match(r"^\d+\.\d+\.\d+\.\d+:\d+$", line):
                        proxies.append("http://" + line)
                if proxies:
                    break
        except Exception:
            pass
    return proxies

WORKING_PROXY = None

def fetch_ru(url):
    global WORKING_PROXY
    ru_list = get_live_ru_proxies() if not WORKING_PROXY else []
    candidates = ([WORKING_PROXY] if WORKING_PROXY else []) + ru_list + [None]

    for proxy in candidates:
        try:
            px = {"http": proxy, "https": proxy} if proxy else None
            resp = session.get(url, proxies=px, timeout=12)
            if resp.status_code == 200 and len(resp.content) > 1000:
                WORKING_PROXY = proxy
                return resp.content
        except Exception:
            continue
    raise RuntimeError(f"Не удалось открыть {url}")

html = fetch_ru(PAGE_URL).decode("utf-8", errors="ignore")

links = re.findall(r'href="([^"]+\.pdf)"[^>]*>\s*неделя\s+с', html, re.IGNORECASE)
if not links:
    links = [l for l in re.findall(r'href="([^"]+\.pdf)"', html, re.IGNORECASE) if "upload" in l.lower()]

pdf_url = links.pop()
if not pdf_url.startswith("http"):
    pdf_url = "https://narfu.ru" + ("" if pdf_url.startswith("/") else "/") + pdf_url

with open("temp.pdf", "wb") as f:
    f.write(fetch_ru(pdf_url))

days = ["ПОНЕДЕЛЬНИК", "ВТОРНИК", "СРЕДА", "ЧЕТВЕРГ", "ПЯТНИЦА", "СУББОТА"]
schedule = {d: [] for d in days}
week_title = ""

with pdfplumber.open("temp.pdf") as pdf:
    for page in pdf.pages:
        text = page.extract_text() or ""
        if GROUP not in text:
            continue

        m_week = re.search(rf"РАСПИСАНИЕ\s+ГРУППЫ\s+{GROUP}\s+([^\n]+)", text)
        if m_week:
            week_title = m_week.group(1).strip()

        words = page.extract_words()
        grp_word = next((w for w in words if GROUP in w["text"]), None)
        if not grp_word:
            continue

        # Берем первую таблицу, которая идет сразу под заголовком группы 184603
        tables = sorted(page.find_tables(), key=lambda t: t.bbox)
        target_table = next((t for t in tables if t.bbox > grp_word["top"] - 5), None)
        if not target_table:
            continue

        rows = target_table.extract()
        pair_counter = 0

        for row in rows:
            cells = [re.sub(r"\s+", " ", c).strip() if c else "" for c in row]
            row_joined = " ".join(cells)
            if "Понедельник" in row_joined or "Время" in row_joined:
                continue

            # Последние 6 ячеек строки — это строго Пн, Вт, Ср, Чт, Пт, Сб
            if len(cells) >= 6:
                first_cell = next(iter(cells))
                pair_num = first_cell if first_cell.isdigit() else str(pair_counter + 1)
                pair_counter += 1
                day_cells = cells[-6:]

                for d_name, cell_val in zip(days, day_cells):
                    if cell_val and "---" not in cell_val:
                        schedule[d_name].append(f"{pair_num}. {cell_val}")
        break

output = {
    "group": GROUP,
    "week": week_title,
    "pdf_url": pdf_url,
    "schedule": schedule
}

with open("schedule.json", "w", encoding="utf-8") as f:
    json.dump(output, f, ensure_ascii=False, indent=2)

print("Готово!")
