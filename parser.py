import io
import json
import os
import re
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

    # Проверяем предыдущий прокси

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
# ИЗВЛЕЧЕНИЕ РАСПИСАНИЯ ИЗ PDF
# ============================================================

def parse_single_pdf(pdf_bytes):

    week_schedule = {
        day: [] for day in DAYS
    }

    week_title = ""
    start_date = None

    with pdfplumber.open(io.BytesIO(pdf_bytes)) as pdf:

        print(f"Страниц в PDF: {len(pdf.pages)}")

        for page_number, page in enumerate(pdf.pages, start=1):

            text = page.extract_text() or ""

            if GROUP not in text:
                continue

            print(f"Найдена группа на странице {page_number}")

            m_week = re.search(
                rf"РАСПИСАНИЕ\s+ГРУППЫ\s+{GROUP}\s+([^\n]+)",
                text,
                re.IGNORECASE
            )

            if m_week:
                current_title = m_week.group(1).strip()

                if not week_title:
                    week_title = current_title

                m_start = re.search(
                    r"(\d{2}\.\d{2}\.\d{4})",
                    current_title
                )

                if m_start and not start_date:
                    start_date = datetime.strptime(
                        m_start.group(1),
                        "%d.%m.%Y"
                    )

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

    by_dates = {}

    if start_date:
        for index, day_name in enumerate(DAYS):

            date_key = (
                start_date + timedelta(days=index)
            ).strftime("%Y-%m-%d")

            by_dates[date_key] = week_schedule[day_name]

    return week_title, week_schedule, by_dates


# ============================================================
# ПОИСК PDF
# ============================================================

def extract_pdf_links(html):

    links = re.findall(
        r'href=["\']([^"\']+\.pdf(?:\?[^"\']*)?)["\']',
        html,
        re.IGNORECASE
    )

    unique_links = []

    for link in links:
        if link not in unique_links:
            unique_links.append(link)

    return unique_links


def make_full_url(raw_link):

    if raw_link.startswith(("http://", "https://")):
        return raw_link

    if raw_link.startswith("//"):
        return "https:" + raw_link

    if raw_link.startswith("/"):
        return "https://narfu.ru" + raw_link

    return "https://narfu.ru/" + raw_link


# ============================================================
# ДИАГНОСТИКА ВСЕХ PDF-ССЫЛОК
# ============================================================

def print_all_pdf_links(html):

    print("\n")
    print("=" * 60)
    print("ДИАГНОСТИКА: ВСЕ PDF НА СТРАНИЦЕ")
    print("=" * 60)

    pattern = re.compile(
        r'<a\b[^>]*href=["\']([^"\']+\.pdf(?:\?[^"\']*)?)["\'][^>]*>(.*?)</a>',
        re.IGNORECASE | re.DOTALL
    )

    matches = pattern.findall(html)

    if not matches:
        print("Не удалось извлечь PDF-ссылки вместе с текстом.")
        print("Показываем найденные ссылки без текста:")

        for index, link in enumerate(extract_pdf_links(html), start=1):
            print(f"{index}. {link}")

    else:
        for index, (link, anchor_text) in enumerate(matches, start=1):

            clean_text = re.sub(
                r"<[^>]+>",
                " ",
                anchor_text
            )

            clean_text = re.sub(
                r"\s+",
                " ",
                clean_text
            ).strip()

            print(f"\n{index}. {make_full_url(link)}")
            print(f"ТЕКСТ ССЫЛКИ: {clean_text or '[пусто]'}")
            print("-" * 45)

    print("\n")
    print("=" * 60)
    print("КОНЕЦ ДИАГНОСТИКИ PDF")
    print("=" * 60)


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
        html = fetch_ru(PAGE_URL).decode(
            "utf-8",
            errors="ignore"
        )

    except Exception as e:
        print(f"\nКРИТИЧЕСКАЯ ОШИБКА: {e}")
        raise SystemExit(1)

    # Ищем PDF

    links = extract_pdf_links(html)

    # ВЫВОДИМ ВСЕ PDF И ТЕКСТ ССЫЛОК

    print_all_pdf_links(html)

    if not links:
        raise RuntimeError(
            "На странице NARFU не найдено PDF-файлов."
        )

    print(f"\nНайдено PDF-ссылок: {len(links)}")

    # ВРЕМЕННО оставляем последние две ссылки.
    # После диагностики исправим автоматический выбор.

    recent_links = links[-2:]

    print(f"Будет проверено PDF: {len(recent_links)}")

    all_dates = {}

    latest_schedule = {}
    latest_week = ""
    latest_pdf = ""

    successful_pdfs = 0

    # Загружаем и разбираем PDF

    for raw_link in recent_links:

        full_url = make_full_url(raw_link)

        print("\n" + "-" * 45)
        print(f"Обрабатываем: {full_url}")

        try:
            pdf_bytes = fetch_ru(full_url)

            week_title, week_schedule, week_dates = parse_single_pdf(
                pdf_bytes
            )

            if not week_dates:
                print(
                    "PDF загружен, но даты расписания не извлечены."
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
            print(f"Ошибка обработки PDF: {e}")

    # Проверяем результат

    if successful_pdfs == 0 or not all_dates:
        raise RuntimeError(
            "Не удалось извлечь расписание ни из одного PDF. "
            "Старый schedule.json сохранён."
        )

    output = {
        "group": GROUP,
        "week": latest_week,
        "pdf_url": latest_pdf,
        "dates": all_dates,
        "schedule": latest_schedule
    }

    if not output["dates"]:
        raise RuntimeError("Расписание по датам пустое.")

    if not output["schedule"]:
        raise RuntimeError("Расписание пустое.")

    # Записываем во временный файл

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

    # Атомарно заменяем старый JSON

    os.replace(
        temp_path,
        final_path
    )

    print("\n" + "=" * 45)
    print("РАСПИСАНИЕ УСПЕШНО ОБНОВЛЕНО")
    print(f"Обработано PDF: {successful_pdfs}")
    print(f"Извлечено дат: {len(all_dates)}")
    print(f"Последняя неделя: {latest_week}")
    print("=" * 45)


# ============================================================
# ENTRY POINT
# ============================================================

if __name__ == "__main__":

    try:
        main()

    except Exception as error:

        print("\n" + "=" * 45)
        print("ОШИБКА ОБНОВЛЕНИЯ")
        print(error)
        print("=" * 45)

        raise SystemExit(1)
