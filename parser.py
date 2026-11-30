import json
import re
import time
import socket
import urllib.request
import ssl
import pdfplumber

# Принудительно используем только IPv4 (narfu.ru часто рвет IPv6 от GitHub)
old_getaddrinfo = socket.getaddrinfo
def new_getaddrinfo(*args, **kwargs):
    responses = old_getaddrinfo(*args, **kwargs)
    return [r for r in responses if r[0] == socket.AF_INET]
socket.getaddrinfo = new_getaddrinfo

PAGE_URL = "https://narfu.ru"
GROUP = "184603"

ctx = ssl.create_default_context()
ctx.check_hostname = False
ctx.verify_mode = ssl.CERT_NONE

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,application/pdf,*/*;q=0.8",
    "Accept-Language": "ru-RU,ru;q=0.9,en-US;q=0.8,en;q=0.7",
    "Referer": "https://narfu.ru",
    "Connection": "keep-alive"
}

def fetch_bytes(url):
    for attempt in range(4):
        try:
            req = urllib.request.Request(url, headers=HEADERS)
            with urllib.request.urlopen(req, context=ctx, timeout=25) as resp:
                return resp.read()
        except Exception as e:
            print(f"Attempt {attempt + 1} failed: {e}")
            time.sleep(3)
    raise RuntimeError(f"Failed to fetch {url}")

html = fetch_bytes(PAGE_URL).decode("utf-8", errors="ignore")

links = re.findall(r'href="([^"]+\.pdf)"[^>]*>\s*неделя\s+с', html, re.IGNORECASE)
if not links:
    links = [l for l in re.findall(r'href="([^"]+\.pdf)"', html, re.IGNORECASE) if "upload" in l.lower()]

pdf_url = links[-1]
if not pdf_url.startswith("http"):
    pdf_url = "https://narfu.ru" + ("" if pdf_url.startswith("/") else "/") + pdf_url

with open("temp.pdf", "wb") as f:
    f.write(fetch_bytes(pdf_url))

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
