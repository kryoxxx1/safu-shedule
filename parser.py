import json
import re
import urllib.request
import ssl
import pdfplumber

PAGE_URL = "https://narfu.ru/ltk/obrazovatelnaya/raspisanie/"
GROUP = "184603"

ctx = ssl.create_default_context()
ctx.check_hostname = False
ctx.verify_mode = ssl.CERT_NONE

req = urllib.request.Request(PAGE_URL, headers={"User-Agent": "Mozilla/5.0"})
html = urllib.request.urlopen(req, context=ctx).read().decode("utf-8", errors="ignore")

# Ищем все ссылки на недели очной формы обучения
links = re.findall(r'href="([^"]+\.pdf)"[^>]*>\s*неделя\s+с', html, re.IGNORECASE)
if not links:
    links = [l for l in re.findall(r'href="([^"]+\.pdf)"', html, re.IGNORECASE) if "upload" in l.lower()]

pdf_url = links[-1]
if not pdf_url.startswith("http"):
    pdf_url = "https://narfu.ru" + ("" if pdf_url.startswith("/") else "/") + pdf_url

print("Downloading:", pdf_url)
pdf_req = urllib.request.Request(pdf_url, headers={"User-Agent": "Mozilla/5.0"})
with open("temp.pdf", "wb") as f:
    f.write(urllib.request.urlopen(pdf_req, context=ctx).read())

days = ["ПОНЕДЕЛЬНИК", "ВТОРНИК", "СРЕДА", "ЧЕТВЕРГ", "ПЯТНИЦА", "СУББОТА"]
schedule = {d: [] for d in days}
week_title = ""

with pdfplumber.open("temp.pdf") as pdf:
    found = False
    for page in pdf.pages:
        text = page.extract_text() or ""
        if GROUP not in text:
            continue

        # Вытаскиваем название недели из заголовка группы
        m_week = re.search(rf"РАСПИСАНИЕ\s+ГРУППЫ\s+{GROUP}\s+([^\n]+)", text)
        if m_week:
            week_title = m_week.group(1).strip()

        tables = page.extract_tables()
        for table in tables:
            in_group = False
            for row in table:
                row_clean = [cell.replace("\n", " ").strip() if cell else "" for cell in row]
                joined_row = " ".join(row_clean)

                if GROUP in joined_row:
                    in_group = True
                    continue
                if in_group and "РАСПИСАНИЕ ГРУППЫ" in joined_row:
                    in_group = False
                    break

                if in_group and len(row_clean) >= 8:
                    pair_num = row_clean[0]
                    if pair_num.isdigit():
                        for d_idx in range(6):
                            cell_val = row_clean[d_idx + 2]
                            if cell_val and "---" not in cell_val:
                                schedule[days[d_idx]].append(f"{pair_num}. {cell_val}")
                        found = True
        if found:
            break

output = {
    "group": GROUP,
    "week": week_title,
    "pdf_url": pdf_url,
    "schedule": schedule
}

with open("schedule.json", "w", encoding="utf-8") as f:
    json.dump(output, f, ensure_ascii=False, indent=2)

print("Saved schedule.json successfully!")

