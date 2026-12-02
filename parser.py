import io
import json
import os
import re
import html as html_module

from datetime import datetime, timedelta
from concurrent.futures import ThreadPoolExecutor, as_completed, TimeoutError

from curl_cffi import requests
import pdfplumber


# ============================================================
# НАСТРОЙКИ
# ============================================================

PAGE_URL = "https://narfu.ru/ltk/obrazovatelnaya/raspisanie/"
GROUP = "184603"

PROXY_SOURCES = [
    "https://raw.githubusercontent.com/monosans/proxy-list/main/proxies/http.txt",
    "https://raw.githubusercontent.com/TheSpeedX/PROXY-List/master/http.txt",
]

MAX_WORKERS = 40
MAX_PROXIES = 300
PROXY_TIMEOUT = 8
PROXY_SEARCH_TIMEOUT = 90

DAYS = [
    "ПОНЕДЕЛЬНИК",
    "ВТОРНИК",
    "СРЕДА",
    "ЧЕТВЕРГ",
    "ПЯТНИЦА",
    "СУББОТА",
]


# ============================================================
# СОСТОЯНИЕ
# ============================================================

WORKING_PROXY = None


# ============================================================
# ПОЛУЧЕНИЕ ПРОКСИ
# ============================================================

def get_live_ru_proxies():

    proxies = set()

    for source in PROXY_SOURCES:

        try:
            print(f"\nЗагружаем список прокси: {source}")

            response = requests.get(
                source,
                impersonate="chrome",
                timeout=15
            )

            if response.status_code != 200:
                print(f"HTTP {response.status_code}")
                continue

            for line in response.text.splitlines():

                line = line.strip()

                if not line or line.startswith("#"):
                    continue

                if re.match(
                    r"^https?://\d{1,3}(?:\.\d{1,3}){3}:\d+$",
                    line,
                    re.IGNORECASE
                ):
                    proxies.add(line)

                elif re.match(
                    r"^\d{1,3}(?:\.\d{1,3}){3}:\d+$",
                    line
                ):
                    proxies.add("http://" + line)

            print(f"Получено уникальных прокси: {len(proxies)}")

        except Exception as e:
            print(f"Ошибка источника прокси: {e}")

    result = list(proxies)[:MAX_PROXIES]

    print(f"\nВсего прокси для проверки: {len(result)}")

    return result


# ============================================================
# ПРОВЕРКА ПРОКСИ
# ============================================================

def try_single_proxy(url, proxy=None):

    try:

        proxies = None

        if proxy:
            proxies = {
                "http": proxy,
                "https": proxy
            }

        response = requests.get(
            url,
            proxies=proxies,
            impersonate="chrome",
            timeout=PROXY_TIMEOUT
        )

        if response.status_code == 200 and len(response.content) > 1000:
            return proxy, response.content

    except Exception:
        pass

    return None, None


# ============================================================
# ЗАГРУЗКА С NARFU
# ============================================================

def fetch_ru(url):

    global WORKING_PROXY

    print(f"\nЗагрузка: {url}")

    # Проверяем предыдущий рабочий прокси

    if WORKING_PROXY:

        print("Проверяем предыдущий рабочий прокси...")

        proxy, data = try_single_proxy(
            url,
            WORKING_PROXY
        )

        if data:
            print("Предыдущий прокси работает.")
            return data

        print("Предыдущий прокси больше не работает.")

        WORKING_PROXY = None

    # Прямое подключение

    print("Пробуем прямое подключение...")

    _, direct_data = try_single_proxy(url)

    if direct_data:
        print("Прямое подключение успешно.")
        return direct_data

    # Получаем прокси

    print("\nПрямое подключение не удалось.")
    print("Начинаем поиск рабочего прокси...")

    proxy_list = get_live_ru_proxies()

    if not proxy_list:
        raise RuntimeError(
            "Не удалось получить списки HTTP-прокси."
        )

    print(f"\nПроверяем до {len(proxy_list)} прокси...")

    executor = ThreadPoolExecutor(
        max_workers=MAX_WORKERS
    )

    futures = {
        executor.submit(try_single_proxy, url, proxy): proxy
        for proxy in proxy_list
    }

    try:

        for future in as_completed(
            futures,
            timeout=PROXY_SEARCH_TIMEOUT
        ):

            try:

                proxy, data = future.result()

                if data:

                    WORKING_PROXY = proxy

                    print("\n" + "=" * 45)
                    print("НАЙДЕН РАБОЧИЙ ПРОКСИ")
                    print(proxy)
                    print("=" * 45)

                    return data

            except Exception:
                continue

    except TimeoutError:
        print("Время поиска прокси закончилось.")

    finally:

        executor.shutdown(
            wait=False,
            cancel_futures=True
        )

    raise RuntimeError(
        f"Не удалось загрузить {url}. "
        f"Проверено прокси: {len(proxy_list)}"
    )


# ============================================================
# ДАТЫ НЕДЕЛЬ
# ============================================================

MONTHS = {
    "января": 1,
    "февраля": 2,
    "марта": 3,
    "апреля": 4,
    "мая": 5,
    "июня": 6,
    "июля": 7,
    "августа": 8,
    "сентября": 9,
    "октября": 10,
    "ноября": 11,
    "декабря": 12,
}


def extract_week_date(text):

    text = text.lower().replace("ё", "е")
    text = re.sub(r"\s+", " ", text)

    # Формат: неделя с 30 ноября по 05 декабря 2026 года

    match = re.search(
        r"с\s+(\d{1,2})\s+([а-я]+).*?(\d{4})",
        text
    )

    if match:

        day = int(match.group(1))
        month_name = match.group(2)
        year = int(match.group(3))

        month = MONTHS.get(month_name)

        if month:

            try:
                return datetime(year, month, day)
            except ValueError:
                pass

    # Формат: неделя с 09 по 14.11.2026
    # Также поддерживает опечатку "но" вместо "по".

    match = re.search(
        r"с\s+(\d{1,2})\s+(?:по|но)\s+\d{1,2}\.(\d{2})\.(\d{4})",
        text
    )

    if match:

        day = int(match.group(1))
        month = int(match.group(2))
        year = int(match.group(3))

        try:
            return datetime(year, month, day)
        except ValueError:
            pass

    # Формат даты в имени файла: gruppy-s-30.11.pdf

    match = re.search(
        r"gruppy-[^/]*?(\d{1,2})\.(\d{2})",
        text
    )

    if match:

        day = int(match.group(1))
        month = int(match.group(2))
        year = datetime.now().year

        try:
            return datetime(year, month, day)
        except ValueError:
            pass

    return None


# ============================================================
# ИЗВЛЕЧЕНИЕ ССЫЛОК НА НЕДЕЛЬНЫЕ PDF
# ============================================================

def extract_pdf_links(page_html):

    pattern = re.compile(
        r'<a\b[^>]*href=["\']([^"\']+\.pdf(?:\?[^"\']*)?)["\'][^>]*>(.*?)</a>',
        re.IGNORECASE | re.DOTALL
    )

    result = []

    for href, anchor_text in pattern.findall(page_html):

        clean_text = re.sub(
            r"<[^>]+>",
            " ",
            anchor_text
        )

        clean_text = html_module.unescape(clean_text)

        clean_text = re.sub(
            r"\s+",
            " ",
            clean_text
        ).strip()

        filename = href.split("/")[-1].split("?")[0].lower()

        # Оставляем только недельные расписания

        if not filename.startswith("gruppy-"):
            continue

        if "неделя" not in clean_text.lower():
            continue

        week_date = extract_week_date(clean_text)

        if not week_date:
            week_date = extract_week_date(filename)

        if not week_date:
            print(f"Не удалось определить дату: {clean_text}")
            continue

        result.append({
            "url": href,
            "text": clean_text,
            "date": week_date
        })

    # Удаляем дубликаты

    unique = {}

    for item in result:
        unique[item["url"]] = item

    result = list(unique.values())

    # Сортируем по дате

    result.sort(
        key=lambda item: item["date"]
    )

    return result


# ============================================================
# ПОЛНЫЙ URL
# ============================================================

def make_full_url(raw_link):

    if raw_link.startswith(("http://", "https://")):
        return raw_link

    if raw_link.startswith("//"):
        return "https:" + raw_link

    if raw_link.startswith("/"):
        return "https://narfu.ru" + raw_link

    return "https://narfu.ru/" + raw_link


# ============================================================
# ИЗВЛЕЧЕНИЕ РАСПИСАНИЯ ИЗ PDF
# ============================================================

def parse_single_pdf(pdf_bytes, fallback_date, fallback_title):

    week_schedule = {
        day: [] for day in DAYS
    }

    week_title = fallback_title
    start_date = fallback_date

    group_found = False

    with pdfplumber.open(io.BytesIO(pdf_bytes)) as pdf:

        print(f"Страниц в PDF: {len(pdf.pages)}")

        for page_number, page in enumerate(pdf.pages, start=1):

            text = page.extract_text() or ""

            if GROUP not in text:
                continue

            group_found = True

            print(
                f"Найдена группа {GROUP} на странице {page_number}"
            )

            # Пытаемся получить заголовок недели из PDF

            m_week = re.search(
                rf"РАСПИСАНИЕ\s+ГРУППЫ\s+{GROUP}\s+([^\n]+)",
                text,
                re.IGNORECASE
            )

            if m_week:

                current_title = m_week.group(1).strip()

                if current_title:
                    week_title = current_title

                pdf_date = extract_week_date(current_title)

                if pdf_date:
                    start_date = pdf_date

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

            target_table = next(
                (
                    table for table in tables
                    if table.bbox[1] > group_word["top"] - 5
                ),
                None
            )

            if not target_table:

                print(
                    f"Таблица не найдена на странице {page_number}"
                )

                continue

            rows = target_table.extract()

            pair_counter = 0

            for row in rows:

                cells = [
                    re.sub(r"\s+", " ", cell).strip()
                    if cell else ""
                    for cell in row
                ]

                row_joined = " ".join(cells)

                if (
                    "Понедельник" in row_joined
                    or "Время" in row_joined
                ):
                    continue

                if len(cells) < 6:
                    continue

                first_cell = cells[0]

                if first_cell.isdigit():

                    pair_num = first_cell
                    pair_counter = int(first_cell)

                else:

                    pair_counter += 1
                    pair_num = str(pair_counter)

                day_cells = cells[-6:]

                for day_name, cell_value in zip(
                    DAYS,
                    day_cells
                ):

                    if (
                        cell_value
                        and "---" not in cell_value
                    ):

                        lesson = f"{pair_num}. {cell_value}"

                        if lesson not in week_schedule[day_name]:
                            week_schedule[day_name].append(lesson)

    if not group_found:

        print(
            f"Группа {GROUP} в этом PDF не найдена."
        )

        return None, None, None

    # Создаём расписание по датам

    by_dates = {}

    if start_date:

        for index, day_name in enumerate(DAYS):

            date_key = (
                start_date + timedelta(days=index)
            ).strftime("%Y-%m-%d")

            by_dates[date_key] = week_schedule[day_name]

    return week_title, week_schedule, by_dates


# ============================================================
# ОСНОВНОЙ ЗАПУСК
# ============================================================

def main():

    print("=" * 45)
    print("SAFU SCHEDULE PARSER")
    print(f"Группа: {GROUP}")
    print("=" * 45)

    # Загружаем страницу расписания

    try:

        page_html = fetch_ru(PAGE_URL).decode(
            "utf-8",
            errors="ignore"
        )

    except Exception as e:

        print(f"\nКРИТИЧЕСКАЯ ОШИБКА: {e}")

        raise SystemExit(1)

    # Извлекаем недельные PDF

    links = extract_pdf_links(page_html)

    print("\n" + "=" * 55)
    print("НАЙДЕННЫЕ НЕДЕЛЬНЫЕ РАСПИСАНИЯ")
    print("=" * 55)

    for item in links:

        print(
            item["date"].strftime("%d.%m.%Y"),
            "|",
            item["text"],
            "|",
            make_full_url(item["url"])
        )

    print("=" * 55)

    if not links:

        raise RuntimeError(
            "Не найдено недельных расписаний."
        )

    print(f"\nНайдено недельных PDF: {len(links)}")

    # Выбираем две последние недели

    recent_links = links[-2:]

    print("\nВЫБРАНЫ ПОСЛЕДНИЕ ДВЕ НЕДЕЛИ:")

    for item in recent_links:

        print(item["text"])
        print(make_full_url(item["url"]))

    # Результаты

    all_dates = {}

    latest_schedule = {}
    latest_week = ""
    latest_pdf = ""

    successful_pdfs = 0

    # Обрабатываем PDF

    for item in recent_links:

        full_url = make_full_url(item["url"])

        fallback_date = item["date"]
        fallback_title = item["text"]

        print("\n" + "-" * 50)
        print(f"Обрабатываем: {full_url}")

        try:

            pdf_bytes = fetch_ru(full_url)

            week_title, week_schedule, week_dates = parse_single_pdf(
                pdf_bytes,
                fallback_date,
                fallback_title
            )

            if week_dates is None:

                print(
                    "PDF не содержит расписания нужной группы."
                )

                continue

            if not week_dates:

                print(
                    "Не удалось извлечь даты расписания."
                )

                continue

            all_dates.update(week_dates)

            latest_schedule = week_schedule
            latest_week = week_title
            latest_pdf = full_url

            successful_pdfs += 1

            print(
                f"Успешно извлечено дат: {len(week_dates)}"
            )

        except Exception as e:

            print(
                f"Ошибка обработки PDF: {e}"
            )

    # Проверка результата

    if successful_pdfs == 0 or not all_dates:

        raise RuntimeError(
            "Не удалось извлечь расписание группы "
            f"{GROUP} ни из одного PDF. "
            "Старый schedule.json сохранён."
        )

    if not latest_schedule:

        raise RuntimeError(
            "Расписание пустое. Старый JSON сохранён."
        )

    # Формируем JSON

    output = {
        "group": GROUP,
        "week": latest_week,
        "pdf_url": latest_pdf,
        "dates": all_dates,
        "schedule": latest_schedule
    }

    # Временная запись

    temp_path = "schedule.json.tmp"
    final_path = "schedule.json"

    with open(
        temp_path,
        "w",
        encoding="utf-8"
    ) as file:

        json.dump(
            output,
            file,
            ensure_ascii=False,
            indent=2
        )

    # Проверяем JSON

    with open(
        temp_path,
        "r",
        encoding="utf-8"
    ) as file:

        json.load(file)

    # Атомарно обновляем основной файл

    os.replace(
        temp_path,
        final_path
    )

    print("\n" + "=" * 50)
    print("РАСПИСАНИЕ УСПЕШНО ОБНОВЛЕНО")
    print(f"Группа: {GROUP}")
    print(f"Обработано PDF: {successful_pdfs}")
    print(f"Извлечено дат: {len(all_dates)}")
    print(f"Последняя неделя: {latest_week}")
    print("=" * 50)


# ============================================================
# ENTRY POINT
# ============================================================

if __name__ == "__main__":

    try:

        main()

    except Exception as error:

        print("\n" + "=" * 50)
        print("ОШИБКА ОБНОВЛЕНИЯ")
        print(error)
        print("=" * 50)

        raise SystemExit(1)
