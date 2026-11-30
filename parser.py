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
    print(f"Найдено RU-прокси: {len(proxies)}")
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
                print("Успешно скачано через:", proxy or "напрямую")
                return resp.content
        except Exception:
            continue
    raise RuntimeError(f"Ни один RU-прокси не смог открыть {url}")

html = fetch_ru(PAGE_URL).decode("utf-8", errors="ignore")

links = re.findall(r'href="([^"]+\.pdf)"[^>]*>\s*неделя\s+с', html, re.IGNORECASE)
if not links:
    links = [l for l in re.findall(r'href="([^"]+\.pdf)"', html, re.IGNORECASE) if "upload" in l.lower()]

pdf_url = links.pop()
if not pdf_url.startswith("http"):
    pdf_url = "https://narfu.ru" + ("" if pdf_url.startswith("/") else "/") + pdf_url

print("Скачиваем PDF:", pdf_url)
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

        top_y = grp_word["top"] - 5
        next_headers = [w["top"] for w in words if "РАСПИСАНИЕ" in w["text"].upper() and w["top"] > top_y + 25]
        bot_y = min(next_headers) - 5 if next_headers else page.height

        block_words = [w for w in words if top_y <= w["top"] <= bot_y]

        day_cols = []
        for d in days:
            found_w = next((w for w in block_words if d in w["text"].upper()), None)
            if found_w:
                day_cols.append((found_w["x0"], d))
        day_cols.sort()

        times = ["08:30", "10:30", "12:50", "14:45", "16:35"]
        pair_rows = []
        for idx, t_str in enumerate(times):
            found_t = next((w for w in block_words if t_str in w["text"]), None)
            if found_t:
                pair_rows.append((found_t["top"], idx + 1))
        pair_rows.sort()

        for r_idx, (p_top, p_num) in enumerate(pair_rows):
            y_start = p_top - 12
            if r_idx + 1 < len(pair_rows):
                next_top, _ = pair_rows[r_idx + 1]
                y_end = next_top - 12
            else:
                y_end = bot_y

            for c_idx, (d_x, d_name) in enumerate(day_cols):
                x_start = d_x - 15
                if c_idx + 1 < len(day_cols):
                    next_x, _ = day_cols[c_idx + 1]
                    x_end = next_x - 15
                else:
                    x_end = page.width

                cell_words = [
                    w for w in block_words
                    if y_start <= w["top"] < y_end and x_start <= w["x0"] < x_end
                ]
                cell_words.sort(key=lambda w: (round(w["top"] / 4), w["x0"]))
                cell_text = " ".join(w["text"] for w in cell_words).strip()

                if cell_text and "---" not in cell_text:
                    schedule[d_name].append(f"{p_num}. {cell_text}")
        break

output = {
    "group": GROUP,
    "week": week_title,
    "pdf_url": pdf_url,
    "schedule": schedule
}

with open("schedule.json", "w", encoding="utf-8") as f:
    json.dump(output, f, ensure_ascii=False, indent=2)

print("Готово! Сохранено в schedule.json")
