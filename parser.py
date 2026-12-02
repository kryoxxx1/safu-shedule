import io
import json
import re
import sys
import html as html_lib

from datetime import datetime, timedelta
from concurrent.futures import ThreadPoolExecutor, as_completed
from urllib.parse import urljoin

from curl_cffi import requests
import pdfplumber


PAGE_URL = "https://narfu.ru/ltk/obrazovatelnaya/raspisanie/"
GROUP = "184603"
OUTPUT_FILE = "schedule.json"

DAYS = [
    "ПОНЕДЕЛЬНИК",
    "ВТОРНИК",
    "СРЕДА",
    "ЧЕТВЕРГ",
    "ПЯТНИЦА",
    "СУББОТА"
]

session = requests.Session(impersonate="chrome")
WORKING_PROXY = None


# ==========================================
# ПРОКСИ — СОХРАНЁН СУЩЕСТВУЮЩИЙ МЕХАНИЗМ
# ==========================================

def get_live_ru_proxies():
    sources = [
        "https://jsdelivr.net",
        "https://githubusercontent.com",
        "https://proxyscrape.com"
    ]

    proxies = set()

    for url in sources:
        try:
            response = session.get(url, timeout=12)

            if response.status_code == 200:
                for line in response.text.splitlines():
                    line = line.strip()

                    if line.startswith(("http://", "https://")):
                        proxies.add(line)

                    elif re.match(r"^\d+\.\d+\.\d+\.\d+:\d+$", line):
                        proxies.add("http://" + line)

        except Exception as error:
            print(f"Ошибка источника прокси {url}: {error}")

    return list(proxies)


def try_single_proxy(url, proxy):
    try:
        proxies = {"http": proxy, "https": proxy} if proxy else None

        response = requests.get(
            url,
            proxies=proxies,
            impersonate="chrome",
            timeout=15
        )

        if response.status_code == 200 and len(response.content) > 1000:
            return proxy, response.content

    except Exception:
        pass

    return None, None


def fetch_ru(url):
    global WORKING_PROXY

    if WORKING_PROXY:
        proxy, data = try_single_proxy(url, WORKING_PROXY)

        if data:
            return data

    _, direct_data = try_single_proxy(url, None)

    if direct_data:
        WORKING_PROXY = None
        return direct_data

    proxies = get_live_ru_proxies()

    with ThreadPoolExecutor(max_workers=15) as pool:
        futures = [
            pool.submit(try_single_proxy, url, proxy)
            for proxy in proxies
        ]

        for future in as_completed(futures):
            proxy, data = future.result()

            if data:
                WORKING_PROXY = proxy
                pool.shutdown(wait=False, cancel_futures=True)
                return data

    raise RuntimeError(f"Не удалось загрузить: {url}")


# ==========================================
# ПОИСК PDF НА САЙТЕ
# ==========================================

def extract_pdf_links(page_html):
    links = []

    pattern = re.compile(
        r'<a\b[^>]*href\s*=\s*["\']([^"\']+\.pdf(?:\?[^"\']*)?)["\'][^>]*>(.*?)</a>',
        re.IGNORECASE | re.DOTALL
    )

    for match in pattern.finditer(page_html):
        raw_url = html_lib.unescape(match.group(1))
        anchor_text = re.sub(r"<[^>]+>", " ", match.group(2))
        anchor_text = html_lib.unescape(anchor_text)
        anchor_text = re.sub(r"\s+", " ", anchor_text).strip()

        full_url = urljoin(PAGE_URL, raw_url)

        if full_url not in links:
            links.append(full_url)

    if not links:
        pattern = re.compile(
            r'href\s*=\s*["\']([^"\']+\.pdf(?:\?[^"\']*)?)["\']',
            re.IGNORECASE
        )

        for match in pattern.finditer(page_html):
            full_url = urljoin(
                PAGE_URL,
                html_lib.unescape(match.group(1))
            )

            if full_url not in links:
                links.append(full_url)

    return links


# ==========================================
# ИЗВЛЕЧЕНИЕ ДАТЫ НЕДЕЛИ
# ==========================================

def extract_week_date(text):
    match = re.search(
        r"(\d{2}\.\d{2}\.\d{4})",
        text
    )

    if not match:
        return None

    try:
        return datetime.strptime(
            match.group(1),
            "%d.%m.%Y"
        )
    except ValueError:
        return None


# ==========================================
# ПАРСИНГ ОДНОГО PDF
# ==========================================

def parse_single_pdf(pdf_bytes):
    week_schedule = {day: [] for day in DAYS}

    week_title = ""
    start_date = None

    with pdfplumber.open(io.BytesIO(pdf_bytes)) as pdf:

        if not pdf.pages:
            raise ValueError("PDF не содержит страниц")

        for page_number, page in enumerate(pdf.pages, start=1):

            text = page.extract_text() or ""

            if GROUP not in text:
                continue

            # Ищем заголовок расписания
            title_match = re.search(
                rf"РАСПИСАНИЕ\s+ГРУППЫ\s+{GROUP}\s+([^\n]+)",
                text,
                re.IGNORECASE
            )

            if title_match and not week_title:
                week_title = title_match.group(1).strip()
                start_date = extract_week_date(week_title)

            words = page.extract_words()

            group_word = next(
                (
                    word for word in words
                    if GROUP in word["text"]
                ),
                None
            )

            if not group_word:
                continue

            tables = sorted(
                page.find_tables(),
                key=lambda table: table.bbox[1]
            )

            # Находим таблицу, расположенную после заголовка группы
            target_table = next(
                (
                    table for table in tables
                    if table.bbox[1] >= group_word["top"] - 5
                ),
                None
            )

            if target_table is None:
                print(
                    f"Страница {page_number}: "
                    "таблица группы не найдена"
                )
                continue

            rows = target_table.extract()

            if not rows:
                continue

            pair_counter = 0

            for row in rows:

                cells = [
                    re.sub(r"\s+", " ", cell).strip()
                    if cell else ""
                    for cell in row
                ]

                row_joined = " ".join(cells)

                if not any(cells):
                    continue

                if re.search(
                    r"понедельник|вторник|среда|четверг|пятница|суббота|время",
                    row_joined,
                    re.IGNORECASE
                ):
                    continue

                if len(cells) < 6:
                    continue

                first_cell = cells[0]

                if first_cell.isdigit():
                    pair_num = first_cell
                    pair_counter = max(pair_counter, int(first_cell))
                else:
                    pair_counter += 1
                    pair_num = str(pair_counter)

                day_cells = cells[-6:]

                for day_name, cell_value in zip(DAYS, day_cells):

                    if not cell_value:
                        continue

                    if "---" in cell_value:
                        continue

                    if cell_value.strip() in ("-", "—"):
                        continue

                    lesson = f"{pair_num}. {cell_value.strip()}"

                    if lesson not in week_schedule[day_name]:
                        week_schedule[day_name].append(lesson)

            print(
                f"Страница {page_number}: "
                f"обработана группа {GROUP}"
            )

    total_lessons = sum(
        len(lessons)
        for lessons in week_schedule.values()
    )

    if not total_lessons:
        raise ValueError(
            f"В PDF не удалось извлечь расписание группы {GROUP}"
        )

    if not start_date:
        raise ValueError(
            "Не удалось определить дату начала учебной недели"
        )

    by_dates = {}

    for index, day_name in enumerate(DAYS):
        date_key = (
            start_date + timedelta(days=index)
        ).strftime("%Y-%m-%d")

        by_dates[date_key] = week_schedule[day_name]

    return week_title, week_schedule, by_dates, start_date


# ==========================================
# ПРОВЕРКА РЕЗУЛЬТАТА
# ==========================================

def validate_schedule(dates, schedule):

    if not isinstance(dates, dict):
        return False

    if not isinstance(schedule, dict):
        return False

    if not dates:
        return False

    total = 0

    for date, lessons in dates.items():

        try:
            datetime.strptime(date, "%Y-%m-%d")
        except ValueError:
            return False

        if not isinstance(lessons, list):
            return False

        for lesson in lessons:
            if not isinstance(lesson, str) or not lesson.strip():
                return False

            total += 1

    return total > 0


# ==========================================
# БЕЗОПАСНОЕ СОХРАНЕНИЕ
# ==========================================

def save_schedule(output):

    if not validate_schedule(
        output.get("dates"),
        output.get("schedule")
    ):
        raise ValueError(
            "Проверка расписания не пройдена. "
            "Существующий JSON не будет перезаписан."
        )

    temporary_file = OUTPUT_FILE + ".tmp"

    with open(temporary_file, "w", encoding="utf-8") as file:
        json.dump(
            output,
            file,
            ensure_ascii=False,
            indent=2
        )

    # Атомарная замена файла
    import os
    os.replace(temporary_file, OUTPUT_FILE)


# ==========================================
# ОСНОВНОЙ ПРОЦЕСС
# ==========================================

def main():

    print("=" * 45)
    print("SAFU SCHEDULE PARSER")
    print(f"Группа: {GROUP}")
    print("=" * 45)

    # Получаем страницу расписания
    page_html = fetch_ru(PAGE_URL).decode(
        "utf-8",
        errors="ignore"
    )

    links = extract_pdf_links(page_html)

    if not links:
        raise RuntimeError(
            "На странице не найдены PDF-файлы"
        )

    print(f"Найдено PDF: {len(links)}")

    parsed_weeks = []

    # Проверяем все найденные документы
    for index, pdf_url in enumerate(links, start=1):

        print()
        print(f"[{index}/{len(links)}] {pdf_url}")

        try:
            pdf_bytes = fetch_ru(pdf_url)

            result = parse_single_pdf(pdf_bytes)

            week_title, week_schedule, week_dates, start_date = result

            parsed_weeks.append({
                "title": week_title,
                "schedule": week_schedule,
                "dates": week_dates,
                "start_date": start_date,
                "url": pdf_url
            })

            print(
                f"Успешно: {week_title}; "
                f"занятий: {sum(map(len, week_schedule.values()))}"
            )

        except Exception as error:
            print(f"Ошибка обработки PDF: {error}")

    if not parsed_weeks:
        raise RuntimeError(
            "Не удалось обработать ни одного PDF. "
            "Старый schedule.json сохранён."
        )

    # Убираем возможные дубликаты недель
    unique_weeks = {}

    for week in parsed_weeks:
        key = week["start_date"].strftime("%Y-%m-%d")

        if key not in unique_weeks:
            unique_weeks[key] = week

    parsed_weeks = sorted(
        unique_weeks.values(),
        key=lambda week: week["start_date"]
    )

    # Берём две самые новые учебные недели
    selected_weeks = parsed_weeks[-2:]

    all_dates = {}

    for week in selected_weeks:
        all_dates.update(week["dates"])

    latest_week = selected_weeks[-1]

    output = {
        "group": GROUP,
        "week": latest_week["title"],
        "pdf_url": latest_week["url"],
        "dates": all_dates,
        "schedule": latest_week["schedule"]
    }

    if not validate_schedule(
        output["dates"],
        output["schedule"]
    ):
        raise RuntimeError(
            "Итоговая проверка расписания не пройдена"
        )

    save_schedule(output)

    print()
    print("=" * 45)
    print("ОБНОВЛЕНИЕ УСПЕШНО")
    print(f"Обработано недель: {len(selected_weeks)}")
    print(f"Дат в JSON: {len(all_dates)}")
    print(
        "Всего занятий:",
        sum(len(x) for x in all_dates.values())
    )
    print(f"Актуальная неделя: {latest_week['title']}")
    print("=" * 45)


if __name__ == "__main__":
    try:
        main()
    except Exception as error:
        print()
        print("КРИТИЧЕСКАЯ ОШИБКА:", error)
        sys.exit(1)
