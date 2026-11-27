# worker_core.py — ядро сверки с ФСЭМ
# ============================================================
# Никакого Flask, никаких сессий, никаких пользователей.
# Только: входные данные → функция → результат.
#
# Используется worker_server.py.
# Может быть импортирован и протестирован отдельно:
#     python -c "from worker_core import run_search"
# ============================================================

import os
import re
import time
import gzip
import json
import hashlib
import traceback
from pathlib import Path
from datetime import datetime
from collections import OrderedDict

# ============================================================
# ОПЦИОНАЛЬНЫЕ БИБЛИОТЕКИ
# ============================================================
try:
    import openpyxl
    XLSX_SUPPORT = True
except ImportError:
    XLSX_SUPPORT = False
    print("[CORE] openpyxl не установлен — XLSX не поддерживается")

try:
    import xlrd
    XLS_SUPPORT = True
except ImportError:
    XLS_SUPPORT = False
    print("[CORE] xlrd не установлен — XLS не поддерживается")

try:
    import PyPDF2
    PDF_SUPPORT = True
except ImportError:
    PDF_SUPPORT = False
    print("[CORE] PyPDF2 не установлен — PDF не поддерживается")


# ============================================================
# ЛОГИРОВАНИЕ (простое, в stdout — worker_server сам пишет в файл)
# ============================================================
def log_info(msg):
    if os.environ.get('CORE_VERBOSE') == '1':
        print(f"[{datetime.now().strftime('%H:%M:%S')}] [CORE] {msg}", flush=True)


def log_error(msg):
    print(f"[{datetime.now().strftime('%H:%M:%S')}] [CORE][ERR] {msg}",
          flush=True)


# ============================================================
# РЕГУЛЯРКИ И КОНСТАНТЫ
# ============================================================
RE_CLEAN = re.compile(r'[.,;:!?()"\'|–—]')
RE_SPACES = re.compile(r'\s+')
RE_BRACKETS = re.compile(r'\([^)]*\)|\[[^\]]*\]')
RE_QUOTES = re.compile(r'["«»""\'\']')
RE_NUMBER = re.compile(r'^\d+$')
RE_START_SYMBOLS = re.compile(r'^[\d•\-*]\s*')
RE_GARBAGE = re.compile(r'^[\d\s\-_]+$')
_RE_NEEDS_CLEAN = re.compile(r'["«»""\'\'()\[\].,;:!?|]')

SUFFIXES = {
    'а', 'я', 'е', 'и', 'о', 'у', 'ы', 'ь', 'ъ',
    'ам', 'ям', 'ах', 'ях', 'ом', 'ем', 'им',
    'ой', 'ей', 'ый', 'ий', 'ое', 'ее', 'ые', 'ие',
    'ого', 'его', 'ому', 'ему', 'ым', 'им',
    'ую', 'юю', 'ая', 'яя',
    'ан', 'ян', 'ов', 'ев',
}

TITLE_KEYWORDS = ['название', 'наименование', 'назв', 'title', 'заголовок', 'имя']
AUTHOR_KEYWORDS = ['автор', 'author', 'авт', 'составитель']
YEAR_KEYWORDS = ['год', 'year', 'дата издания', 'г.изд', 'г изд']
ISBN_KEYWORDS = ['isbn', 'isbn13', 'isbn-13', 'isbn 13']

# Служебные значения из выгрузок результатов: это не книги. Если такую
# таблицу (Название | ISBN | Статус) снова загрузить, статус не должен
# разбавлять название и портить процент совпадения.
_SERVICE_CELLS = {'не проверено', 'проверено', 'совпадение', 'совпадения',
                  'без совпадений', 'нет совпадений', 'нет данных', ''}

# Названия материалов ФСЭМ почти всегда в кавычках. Нужны, чтобы отличать
# настоящее название от случайного совпадения слов в адресе или решении суда.
RE_QUOTED = re.compile(r'[«"]([^»"]{3,}?)[»"]')

# Английская раскладка → ЙЦУКЕН: «kbxyjcn vecekmvfybyf» — это
# «личность мусульманина», набранное с включённой английской раскладкой.
_LAYOUT_EN2RU = str.maketrans(
    'qwertyuiop[]asdfghjkl;\'zxcvbnm,.`',
    'йцукенгшщзхъфывапролджэячсмитьбюё')

# ============================================================
# КЕШИ (модульные, живут всё время работы воркера)
# ============================================================
_stem_cache = {}
_words_cache = {}
_clean_cache = {}
_file_info_cache = {}
_registry_cache = {}   # path → {'words': [...], 'mtime': ts, 'data': ...}

_CACHE_MAX = 200_000


def _trim_cache(cache, max_size=_CACHE_MAX):
    if len(cache) > max_size:
        cache.clear()


def clear_caches():
    """Сбросить все кеши. Вызывается, когда ФСЭМ обновился."""
    global _stem_cache, _words_cache, _clean_cache, _file_info_cache, _registry_cache
    _stem_cache = {}
    _words_cache = {}
    _clean_cache = {}
    _file_info_cache = {}
    _registry_cache = {}
    log_info("Все кеши очищены")


# ============================================================
# НОРМАЛИЗАЦИЯ И СТЕММИНГ
# ============================================================
def stem_word(w):
    # Регистр не должен влиять: «Личность мусульманина» и «личность мусульманина»
    # из разных выгрузок дают одинаковые стемы. Раньше стемы были
    # регистрозависимыми, и список в нижнем регистре давал 0 совпадений.
    w = w.lower()
    if w in _stem_cache:
        return _stem_cache[w]
    if len(w) <= 3:
        _stem_cache[w] = w
        return w
    for s in ['ский', 'ской', 'цкий', 'цкой', 'овый', 'евый', 'ический', 'еский']:
        if w.endswith(s) and len(w) - len(s) >= 3:
            st = w[:-len(s)]
            if len(st) >= 3:
                _stem_cache[w] = st
                return st
    for s in SUFFIXES:
        if w.endswith(s) and len(w) - len(s) >= 3:
            st = w[:-len(s)]
            if len(st) >= 3:
                _stem_cache[w] = st
                return st
    _stem_cache[w] = w
    return w


def words_match(w1, w2):
    if not w1 or not w2:
        return False
    a = w1.lower()
    b = w2.lower()
    if a == b:
        return True
    # Русское название, набранное в английской раскладке: «kbxyjcn» = «личность».
    if a.isascii() != b.isascii():
        if a.isascii():
            a = _layout_ru(a)
        else:
            b = _layout_ru(b)
        if a == b:
            return True
    sa = stem_word(a)
    sb = stem_word(b)
    if sa == sb and len(sa) >= 2:
        return True
    if len(sa) >= 7 and len(sb) >= 7 and _one_edit_apart(sa, sb):
        return True
    if len(a) >= 4 and len(b) >= 4 and (a in b or b in a):
        return True
    return False


def _fkey(st):
    """Ключ для поиска с одной опечаткой: начало + конец длинного слова."""
    return st[:4] + st[-3:]


def _one_edit_apart(a, b):
    """Опечатка в длинном слове: «мусульанина» вместо «мусульманина»."""
    if a == b:
        return True
    # Дешёвый отсев до посимвольного сравнения: опечатка не меняет начало.
    if a[:2] != b[:2]:
        return False
    if abs(len(a) - len(b)) > 1:
        return False
    if len(a) == len(b):
        return sum(x != y for x, y in zip(a, b)) == 1
    if len(a) > len(b):
        a, b = b, a
    i = j = 0
    missed = 0
    while i < len(a) and j < len(b):
        if a[i] == b[j]:
            i += 1
            j += 1
        else:
            missed += 1
            j += 1
            if missed > 1:
                return False
    return True


def _layout_ru(w):
    """Английские буквы → русские по раскладке ЙЦУКЕН (для сравнения)."""
    if not w or not w.isascii():
        return w
    return w.translate(_LAYOUT_EN2RU)



def clean_text(t, clean_mode=False):
    cache_key = (t, bool(clean_mode))
    if cache_key in _clean_cache:
        return _clean_cache[cache_key]
    # Быстрый путь: если "плохих" символов нет — просто схлопнуть пробелы
    if not _RE_NEEDS_CLEAN.search(t):
        t2 = ' '.join(t.split())
    else:
        t = RE_QUOTES.sub(' ', t)
        t = RE_BRACKETS.sub('', t)
        t = RE_CLEAN.sub(' ', t)
        t2 = ' '.join(t.split())
    if clean_mode:
        t2 = t2.replace('ср едние', 'средние века').replace('П ророка', 'Пророка')
        t2 = t2.replace('да привествует', 'да приветствует')
        t2 = t2.replace('средние века время', 'средние века')
        t2 = ' '.join(t2.split())
    _clean_cache[cache_key] = t2
    _trim_cache(_clean_cache)
    return t2


def normalize_isbn(s):
    """Убрать дефисы и пробелы из ISBN."""
    if not s:
        return ''
    return re.sub(r'[^0-9Xx]', '', str(s)).upper()


# ============================================================
# ОПРЕДЕЛЕНИЕ КОЛОНОК EXCEL
# ============================================================
def _normalize_header(s):
    if s is None:
        return ''
    return re.sub(r'\s+', ' ', str(s).strip().lower())


def _matches_keywords(header, keywords):
    h = _normalize_header(header)
    if not h:
        return False
    for kw in keywords:
        if kw in h:
            return True
        try:
            if kw in h.encode('cp1251').decode('utf-8').lower():
                return True
        except (UnicodeEncodeError, UnicodeDecodeError):
            pass
    return False


def _looks_like_header(row):
    if not row:
        return False
    return any(_matches_keywords(cell, TITLE_KEYWORDS + AUTHOR_KEYWORDS +
                                 YEAR_KEYWORDS + ISBN_KEYWORDS)
               for cell in row if cell is not None)


def _cell_text(value, field=None):
    if value is None:
        return ''
    if isinstance(value, bool):
        return str(value)
    if isinstance(value, (int, float)):
        if isinstance(value, float) and not value.is_integer():
            return format(value, '.15g')
        return str(int(value))
    return ' '.join(str(value).replace('\u00a0', ' ').split())


def _infer_excel_extra_columns(rows):
    """Infer optional year and ISBN columns in a headerless spreadsheet."""
    if not rows:
        return None, None
    width = max((len(row) for row in rows), default=0)
    year_col = isbn_col = None
    for ci in range(2, width):
        values = [row[ci] for row in rows if ci < len(row) and row[ci] not in (None, '')]
        if not values:
            continue
        year_hits = isbn_hits = 0
        for value in values:
            value_text = str(value).strip()
            digits = re.sub(r'\D', '', value_text)
            if re.fullmatch(r'(1[4-9]\d{2}|20\d{2}|21\d{2})(?:\.0+)?', value_text):
                year_hits += 1
            if len(digits) in (10, 13) and len(digits) / max(len(value_text), 1) >= 0.7:
                isbn_hits += 1
        threshold = max(1, (len(values) + 1) // 2)
        if year_col is None and year_hits >= threshold:
            year_col = ci + 1
        elif isbn_col is None and isbn_hits >= threshold:
            isbn_col = ci + 1
    return year_col, isbn_col


def detect_excel_columns(fp):
    """
    Определить колонки автоматически по заголовкам.
    Возвращает: (title_col, author_col, year_col, isbn_col,
                 found_title, found_author, found_year, found_isbn)
    Все колонки — 1-based. None, если не найдено.
    """
    default = (1, 2, None, None, False, False, False, False)
    if not fp or not os.path.exists(fp):
        return default
    ext = Path(fp).suffix.lower()
    try:
        if ext == '.xlsx':
            if not XLSX_SUPPORT:
                return default
            wb = openpyxl.load_workbook(fp, data_only=True, read_only=True)
            sh = wb[wb.sheetnames[0]]
            sample = []
            for row in sh.iter_rows(values_only=True):
                if any(v is not None and str(v).strip() for v in row):
                    sample.append(row)
                if len(sample) >= 12:
                    break
            first = sample[0] if sample else None
            wb.close()
            if not first:
                return default
            tc = ac = yc = ic = None
            for i, cell in enumerate(first):
                if tc is None and _matches_keywords(cell, TITLE_KEYWORDS):
                    tc = i + 1
                if ac is None and i + 1 != tc and _matches_keywords(cell, AUTHOR_KEYWORDS):
                    ac = i + 1
                if yc is None and _matches_keywords(cell, YEAR_KEYWORDS):
                    yc = i + 1
                if ic is None and _matches_keywords(cell, ISBN_KEYWORDS):
                    ic = i + 1
            if tc or ac or yc or ic:
                return (tc or 1, ac or 2, yc, ic,
                        bool(tc), bool(ac), bool(yc), bool(ic))
            inferred_year, inferred_isbn = _infer_excel_extra_columns(sample)
            return (1, 2, inferred_year, inferred_isbn,
                    False, False, bool(inferred_year), bool(inferred_isbn))

        elif ext == '.xls':
            if not XLS_SUPPORT:
                return default
            wb = xlrd.open_workbook(fp)
            sh = wb.sheet_by_index(0)
            if sh.nrows == 0:
                return default
            sample = [[sh.cell_value(ri, ci) for ci in range(sh.ncols)]
                      for ri in range(min(sh.nrows, 12))]
            tc = ac = yc = ic = None
            for i in range(sh.ncols):
                cell = sh.cell_value(0, i)
                if tc is None and _matches_keywords(cell, TITLE_KEYWORDS):
                    tc = i + 1
                if ac is None and i + 1 != tc and _matches_keywords(cell, AUTHOR_KEYWORDS):
                    ac = i + 1
                if yc is None and _matches_keywords(cell, YEAR_KEYWORDS):
                    yc = i + 1
                if ic is None and _matches_keywords(cell, ISBN_KEYWORDS):
                    ic = i + 1
            if tc or ac or yc or ic:
                return (tc or 1, ac or 2, yc, ic,
                        bool(tc), bool(ac), bool(yc), bool(ic))
            inferred_year, inferred_isbn = _infer_excel_extra_columns(sample)
            return (1, 2, inferred_year, inferred_isbn,
                    False, False, bool(inferred_year), bool(inferred_isbn))
    except Exception as e:
        log_error(f"detect_excel_columns: {e}")
    return default


def detect_file_type_fast(fp, use_cache=True):
    if use_cache and fp in _file_info_cache:
        return _file_info_cache[fp]
    if not os.path.exists(fp):
        return None
    ext = Path(fp).suffix.lower()

    if ext == '.xlsx':
        if not XLSX_SUPPORT:
            return {"type": "unknown", "error": "Нет openpyxl"}
        try:
            wb = openpyxl.load_workbook(fp, data_only=True, read_only=True)
            sh = wb[wb.sheetnames[0]]
            rc = 0
            cc = 0
            for row in sh.iter_rows(values_only=True):
                if any(c is not None and str(c).strip() for c in row):
                    rc += 1
                    if cc == 0:
                        cc = len(row)
            r = {"type": "excel", "rows": rc, "cols": cc, "has_headers": rc > 0}
            wb.close()
            if use_cache:
                _file_info_cache[fp] = r
            return r
        except Exception:
            return {"type": "unknown", "error": "Ошибка"}

    elif ext == '.xls':
        if not XLS_SUPPORT:
            return {"type": "unknown", "error": "Нет xlrd"}
        try:
            wb = xlrd.open_workbook(fp)
            sh = wb.sheet_by_index(0)
            rc = 0
            cc = sh.ncols
            for ri in range(sh.nrows):
                row = [sh.cell_value(ri, ci) for ci in range(sh.ncols)]
                if any(str(c).strip() for c in row):
                    rc += 1
            return {"type": "excel", "rows": rc, "cols": cc, "has_headers": rc > 0}
        except Exception:
            return {"type": "unknown", "error": "Ошибка"}

    elif ext in ['.txt', '.docx', '.pdf']:
        try:
            if ext == '.txt':
                with open(fp, 'r', encoding='utf-8') as f:
                    lines = sum(1 for _ in f)
            else:
                t = read_file(fp)
                lines = len([l for l in t.split('\n') if l.strip()]) if t else 0
            return {"type": "text", "rows": lines}
        except Exception:
            return {"type": "text", "rows": 0}
    return {"type": "unknown", "error": "Формат не поддерживается"}


# ============================================================
# ЧТЕНИЕ ФАЙЛОВ
# ============================================================
def read_xlsx_with_columns(fp, tc=1, ac=2, yc=None, ic=None):
    """
    Читает XLSX. Возвращает список словарей:
    {'title': str, 'author': str, 'year': str, 'isbn': str, 'full': str}
    """
    if not XLSX_SUPPORT:
        return []
    try:
        recs = []
        wb = openpyxl.load_workbook(fp, data_only=True, read_only=True)
        ti = (tc - 1) if tc and tc > 0 else 0
        ai = (ac - 1) if ac and ac > 0 else 1
        yi = (yc - 1) if yc and yc > 0 else None
        ii = (ic - 1) if ic and ic > 0 else None

        def _get(row, idx, field=None):
            if idx is None or idx < 0:
                return ''
            if idx >= len(row):
                return ''
            v = row[idx]
            if v is None:
                return ''
            # Год — может быть числом
            if isinstance(v, (int, float)) and field == 'year':
                try:
                    return str(int(v))
                except Exception:
                    return str(v)
            return _cell_text(v, field)

        for sn in wb.sheetnames:
            sh = wb[sn]
            first_row = True
            for row in sh.iter_rows(values_only=True):
                try:
                    if not row or not any(v is not None and str(v).strip() for v in row):
                        continue
                    if first_row:
                        first_row = False
                        if _looks_like_header(row):
                            continue
                    t = _get(row, ti, 'title')
                    a = _get(row, ai, 'author')
                    y = _get(row, yi, 'year') if yi is not None else ''
                    i = _get(row, ii, 'isbn') if ii is not None else ''
                    if not t and not a:
                        continue
                    full = ' '.join(x for x in [t, a, y, i] if x)
                    if len(full) < 3:
                        continue
                    recs.append({
                        'title': t, 'author': a, 'year': y,
                        'isbn': i, 'full': full,
                    })
                except Exception:
                    pass
        wb.close()
        # Уникальность по full
        seen = set()
        out = []
        for r in recs:
            key = ' '.join(r['full'].casefold().split())
            if key in seen:
                continue
            seen.add(key)
            out.append(r)
        return out
    except Exception as e:
        log_error(f"read_xlsx_with_columns: {e}")
        return []


def read_xls_with_columns(fp, tc=1, ac=2, yc=None, ic=None):
    if not XLS_SUPPORT:
        return []
    try:
        recs = []
        wb = xlrd.open_workbook(fp)
        ti = (tc - 1) if tc and tc > 0 else 0
        ai = (ac - 1) if ac and ac > 0 else 1
        yi = (yc - 1) if yc and yc > 0 else None
        ii = (ic - 1) if ic and ic > 0 else None

        def _get(row, idx):
            if idx is None or idx < 0 or idx >= len(row):
                return ''
            v = row[idx]
            if v is None or v == '':
                return ''
            return _cell_text(v)

        for si in range(wb.nsheets):
            sh = wb.sheet_by_index(si)
            for ri in range(sh.nrows):
                try:
                    row = [sh.cell_value(ri, ci) for ci in range(sh.ncols)]
                    if ri == 0 and _looks_like_header(row):
                        continue
                    t = _get(row, ti)
                    a = _get(row, ai)
                    y = _get(row, yi) if yi is not None else ''
                    i = _get(row, ii) if ii is not None else ''
                    if not t and not a:
                        continue
                    full = ' '.join(x for x in [t, a, y, i] if x)
                    if len(full) < 3:
                        continue
                    recs.append({
                        'title': t, 'author': a, 'year': y,
                        'isbn': i, 'full': full,
                    })
                except Exception:
                    continue
        seen = set()
        out = []
        for r in recs:
            key = ' '.join(r['full'].casefold().split())
            if key in seen:
                continue
            seen.add(key)
            out.append(r)
        return out
    except Exception as e:
        log_error(f"read_xls_with_columns: {e}")
        return []


def read_docx(fp):
    """
    Читает DOCX так, чтобы каждая ЗАПИСЬ ФСЭМ была отдельной строкой.
    - Таблицы: одна строка таблицы = одна запись (ячейки склеиваем через ' | ').
    - Параграфы: если таблиц нет — берём параграфы.
    """
    try:
        import docx
        doc = docx.Document(fp)
        records = []

        # 1) Таблицы — основная часть ФСЭМ
        for tbl in doc.tables:
            for row in tbl.rows:
                cells = []
                for c in row.cells:
                    txt = (c.text or '').strip()
                    if not txt:
                        continue
                    # Первая колонка ФСЭМ — собственный номер записи («1.»).
                    # Нумерацию ведём мы, иначе в интерфейсе их две.
                    if not cells and re.fullmatch(r'\d{1,5}\.?', txt):
                        continue
                    cells.append(txt)
                # Пропускаем пустые строки
                if not cells:
                    continue
                # Склеиваем ячейки через ' | ' — так видно, где границы колонок
                line = ' | '.join(cells)
                line = line.strip()
                # Отсекаем мусор: слишком короткие или только цифры
                if len(line) < 5:
                    continue
                if re.fullmatch(r'[\d\s\.\-\/:|]+', line):
                    continue
                records.append(line)

        # 2) Параграфы — если таблиц нет или их мало
        if len(records) < 5:
            for p in doc.paragraphs:
                t = (p.text or '').strip()
                if not t:
                    continue
                if len(t) < 15:
                    continue
                if re.fullmatch(r'[\d\s\.\-\/:]+', t):
                    continue
                if len(t.split()) < 3:
                    continue
                records.append(t)

        return '\n'.join(records)
    except Exception as e:
        log_error(f"read_docx: {e}")
        return ""


def read_pdf(fp):
    if not PDF_SUPPORT:
        return ""
    try:
        txt = ""
        with open(fp, 'rb') as f:
            r = PyPDF2.PdfReader(f)
            for page in r.pages:
                try:
                    t = page.extract_text()
                    if t:
                        txt += t + '\n'
                except Exception:
                    pass
        return txt
    except Exception as e:
        log_error(f"read_pdf: {e}")
        return ""


def read_file(fp, tc=None, ac=None, yc=None, ic=None):
    """Универсальное чтение. Для Excel возвращает список словарей."""
    if not os.path.exists(fp):
        return []
    ext = Path(fp).suffix.lower()

    try:
        if ext == '.xlsx':
            if tc is None or ac is None:
                auto_tc, auto_ac, auto_yc, auto_ic, _, _, _, _ = detect_excel_columns(fp)
                tc = tc or auto_tc
                ac = ac or auto_ac
                if yc is None:
                    yc = auto_yc
                if ic is None:
                    ic = auto_ic
            return read_xlsx_with_columns(fp, tc, ac, yc, ic)

        if ext == '.xls':
            if tc is None or ac is None:
                auto_tc, auto_ac, auto_yc, auto_ic, _, _, _, _ = detect_excel_columns(fp)
                tc = tc or auto_tc
                ac = ac or auto_ac
                if yc is None:
                    yc = auto_yc
                if ic is None:
                    ic = auto_ic
            return read_xls_with_columns(fp, tc, ac, yc, ic)

        # Для текстовых — тоже возвращаем список словарей (title=строка)
        if ext == '.txt':
            try:
                with open(fp, 'r', encoding='utf-8') as f:
                    txt = f.read()
            except UnicodeDecodeError:
                with open(fp, 'r', encoding='cp1251') as f:
                    txt = f.read()
        elif ext == '.docx':
            txt = read_docx(fp)
        elif ext == '.pdf':
            txt = read_pdf(fp)
        else:
            return []

        if not txt:
            return []

        # Разбиваем на строки → каждая строка = одна книга.
        # Заголовок таблицы Word/текста и служебные колонки («Статус» из выгрузки
        # результатов) — не книги: иначе одна и та же таблица в .xlsx и .docx
        # даёт разное число строк и разный процент совпадения.
        out = []
        header_checked = False
        for line in txt.split('\n'):
            line = line.strip()
            if not line:
                continue
            cells = [c.strip() for c in re.split(r'[|\t]', line)]
            cells = [c for c in cells if c and c.lower() not in _SERVICE_CELLS]
            if not header_checked:
                header_checked = True
                if _looks_like_header(cells):
                    continue
            line = ' '.join(cells)
            if len(line) < 3 or len(line) > 4000:
                continue
            out.append({'title': line, 'author': '', 'year': '',
                        'isbn': '', 'full': line})
        # Уникальность
        seen = set()
        uniq = []
        for r in out:
            key = ' '.join(r['full'].casefold().split())
            if key in seen:
                continue
            seen.add(key)
            uniq.append(r)
        return uniq

    except Exception as e:
        log_error(f"read_file({fp}): {e}")
        return []


def extract_names(records, clean_mode=False):
    """
    Принимает список словарей (из read_file) — возвращает список строк full.
    Отсеивает мусор: слишком короткие, только цифры/даты, служебные записи
    типа "2980. | Исключен;".
    """
    if not records:
        return []
    names = []
    for r in records:
        if isinstance(r, dict):
            full = r.get('full', '')
        else:
            full = str(r)
        full = full.strip()
        if not full or len(full) > 300 or len(full) < 3:
            continue
        full = RE_START_SYMBOLS.sub('', full)
        full = clean_text(full, clean_mode)
        if full.startswith(('[', ']', '{', '}', 'extr', 'list')):
            continue

        # --- Фильтр мусора ---
        s = full.strip()
        # 1) слишком короткие
        if len(s) < 15:
            continue
        # 2) только цифры/точки/дефисы/слэши/палки
        if re.fullmatch(r'[\d\s\.\-\/:|]+', s):
            continue
        # 3) служебные записи Минюста: "2980. | Исключен;", "Исключен | 14 07 2017",
        #    "62 | Материал исключен из списка"
        # ВАЖНО: не отсекаем реальные записи, где "исключение/исключая" —
        # часть описания, например:
        #   "... за исключением содержащихся в нем цитат из Корана ..."
        # Такие записи содержат "за исключением" и после — осмысленный текст.
        clean = re.sub(r'^\d+\.?\s*\|?\s*', '', s).strip()
        clean = re.sub(r'[;\s]+$', '', clean)
        low_clean = clean.lower()

        # Служебная фраза целиком — только эти формулировки:
        is_service = False
        # Проверяем, что запись начинается со служебного слова
        for prefix in ('исключен', 'исключена', 'исключено',
                       'утратил силу', 'утратило силу', 'не действует',
                       'признан недействующим', 'признано недействующим',
                       'отменен', 'отменено', 'запись исключена'):
            if low_clean.startswith(prefix):
                # Смотрим, что осталось после префикса
                tail = low_clean[len(prefix):].strip(' |;.,')
                # Разрешено: пусто, дата типа "14 07 2017", "из списка"
                if not tail:
                    is_service = True
                    break
                # "14 07 2017" — дата
                if re.fullmatch(r'[\d\s\.\-]+', tail):
                    is_service = True
                    break
                # "из списка", "из перечня"
                if tail in ('из списка', 'из перечня', 'из федерального списка',
                            'в части', 'в части полностью'):
                    is_service = True
                    break
        if is_service:
            continue

        # Явный мусор: короткие строки без смысла
        if len(clean) < 10:
            continue
        if re.fullmatch(r'[\d\s\.\-|/:;]+', clean):
            continue
        # 4) слишком мало слов (после очистки)
        if len(clean.split()) < 2:
            continue

        names.append(full)
    return list(dict.fromkeys(names))


_HAS_DIGIT = re.compile(r'\d')


def _is_mixed_word(w):
    """Слово с цифрами и буквами сразу: «й234м», ISBN. Не слово названия."""
    return bool(_HAS_DIGIT.search(w))


def get_meaningful_words(text):
    if text in _words_cache:
        return _words_cache[text]
    text = clean_text(text)
    m = []
    for w in text.split():
        if len(w) >= 2 and not RE_NUMBER.match(w) and not RE_GARBAGE.match(w):
            # ISBN и прочие «й234м» — не слова названия: они только разбавляют
            # процент совпадения.
            if _is_mixed_word(w):
                continue
            st = stem_word(w)
            if w.isascii():
                # Тот же корень, но по русскому написанию — иначе книга из
                # файла с английской раскладкой не попадает в кандидаты.
                st_ru = stem_word(_layout_ru(w))
                if st_ru != st:
                    st = st_ru
            m.append({'original': w, 'low': w.lower(), 'stem': st, 'len': len(w)})
    _words_cache[text] = m
    _trim_cache(_words_cache)
    return m


# ============================================================
# ПОИСК СОВПАДЕНИЙ
# ============================================================

def _title_in_quotes(bw, btw, rd_item):
    """Название книги найдено внутри кавычек в записи ФСЭМ."""
    qw = rd_item.get('quoted') or []
    if not qw:
        return False
    found = find_continuous_matches(bw, qw)
    # Одно «лишнее» слово в строке — ISBN, статус, номер — не мешает:
    # «женщина в исламе | Не проверено» тоже должно находиться.
    need = max(2, btw - 1)
    return bool(found) and sum(mm['length'] for mm in found) >= need


def _wm(a, b):
    """Сравнение двух подготовленных слов: (lower, stem)."""
    la, sa = a
    lb, sb = b
    if la == lb or sa == sb:
        return True
    # Опечатка в длинном слове — только если совпадает начало.
    if len(sa) >= 7 and sa[:2] == sb[:2]:
        return _one_edit_apart(sa, sb)
    if len(la) >= 4 and len(lb) >= 4:
        return la in lb or lb in la
    return False


def find_continuous_matches(bw, iw):
    matches = []
    i = 0
    bl = len(bw)
    il = len(iw)
    if bl < 2 or il < 2:
        return matches
    # Готовим ключи один раз: раньше на каждую пару слов шли lower() и стемминг.
    bk = [(w['low'], w['stem']) for w in bw]
    ik = [(w['low'], w['stem']) for w in iw]
    io = [w['original'] for w in iw]
    while i < bl:
        ml = 0
        mo = []
        mc = 0
        for j in range(il):
            k = 0
            cs = 0
            while i + k < bl and j + k < il and _wm(bk[i + k], ik[j + k]):
                cs += len(io[j + k])
                k += 1
            if k >= 2 and cs >= 4 and k > ml:
                ml = k
                mo = io[j:j + k]
                mc = cs
        if ml >= 2:
            matches.append({'phrase': ' '.join(mo), 'length': ml, 'chars': mc})
            i += ml
        else:
            i += 1
    return matches


def calculate_percent_from_min(bc, rc, bw, rw, mc, mw, fm):
    mchars = min(bc, rc)
    mwords = min(bw, rw)
    if mchars == 0 or mwords == 0:
        return 0
    pc = (mc / mchars) * 100
    pw = (mw / mwords) * 100
    base = pc * 0.6 + pw * 0.4
    if mwords <= 3:
        pen = 0.5
    elif mwords <= 5:
        pen = 0.7
    elif mwords <= 8:
        pen = 0.85
    else:
        pen = 1.0
    final = base * pen
    bonus = 0
    if fm:
        sc = len(fm)
        if sc >= 5 and mwords >= 6:
            bonus += 20
        elif sc >= 4 and mwords >= 5:
            bonus += 15
        elif sc >= 3 and mwords >= 4:
            bonus += 10
        elif sc >= 2 and mwords >= 3:
            bonus += 5
        ml = max(mm['length'] for mm in fm)
        if ml >= 6 and mwords >= 6:
            bonus += 10
        elif ml >= 5 and mwords >= 5:
            bonus += 8
        elif ml >= 4 and mwords >= 4:
            bonus += 5
        elif ml >= 3 and mwords >= 3:
            bonus += 3
        cov = set()
        for mm in fm:
            for w in mm['phrase'].split():
                cov.add(w.lower())
        cv = len(cov) / mwords if mwords > 0 else 0
        if cv >= 0.8 and mwords >= 5:
            bonus += 12
        elif cv >= 0.6 and mwords >= 4:
            bonus += 8
        elif cv >= 0.4 and mwords >= 3:
            bonus += 4
        sr = sc / mwords if mwords > 0 else 0
        if sr >= 0.5 and mwords >= 4:
            bonus += 5
        elif sr >= 0.3 and mwords >= 3:
            bonus += 3
    final += bonus
    # 100% — только когда совпало много слов. Раньше здесь стояло
    # `pc>=85 and pw>=85` без оговорок, и название из 3 слов («Королевство
    # Саудовская Аравия»), случайно встретившееся в адресе издательства,
    # получало 100% и выглядело как точное совпадение.
    if pc >= 95 and pw >= 95 and mwords >= 5:
        return 100.0
    return min(max(0, final), 100.0)


# ============================================================
# ПУБЛИЧНЫЙ API: одиночная сверка (для вкладки «Одиночная проверка»)
# ============================================================
def find_matches_for_book(book_record, registry_records, min_score=50):
    """
    Сверка одной книги против реестра.
    book_record: dict {'title', 'author', 'year', 'isbn', 'full'}
    registry_records: список dict
    Возвращает список совпадений (dict), отсортированный по score.
    """
    if isinstance(book_record, str):
        book_record = {'title': book_record, 'author': '',
                       'year': '', 'isbn': '', 'full': book_record}

    book_full = book_record.get('full') or \
        ' '.join(x for x in [book_record.get('title', ''),
                             book_record.get('author', ''),
                             book_record.get('year', ''),
                             book_record.get('isbn', '')] if x)
    book_isbn = normalize_isbn(book_record.get('isbn', ''))
    book_year = (book_record.get('year', '') or '').strip()

    bw = get_meaningful_words(book_full)
    if len(bw) < 2:
        return []
    bss = set(w['stem'] for w in bw)
    btc = sum(w['len'] for w in bw)
    btw = len(bw)
    bcl = clean_text(book_full).lower()

    matches = []
    for r in registry_records:
        r_full = r.get('full', '') if isinstance(r, dict) else str(r)
        r_isbn = normalize_isbn(r.get('isbn', '') if isinstance(r, dict) else '')
        r_year = (r.get('year', '') if isinstance(r, dict) else '').strip() or ''
        rw = get_meaningful_words(r_full)
        if len(rw) < 2:
            continue
        rwc = len(rw)
        rc = sum(w['len'] for w in rw)

        # 1) ISBN — жёсткое правило
        if book_isbn and r_isbn and book_isbn == r_isbn:
            matches.append({
                'book': book_full, 'item': r_full,
                'score': 100.0,
                'matched_phrases': ['ISBN: ' + book_isbn],
                'matched_words': rwc,
                'book_total_words': btw,
                'registry_total_words': rwc,
                'isbn_match': True,
                'year_match': bool(book_year and book_year == r_year),
                'source': 'isbn',
                'user_verdict': '',
            })
            continue

        rcl = clean_text(r_full).lower()

        # 2) Точное вхождение подстроки
        if len(bcl) > 3 and bcl in rcl:
            matches.append({
                'book': book_full, 'item': r_full, 'score': 100.0,
                'matched_phrases': [book_full],
                'matched_words': btw,
                'book_total_words': btw,
                'registry_total_words': rwc,
                'isbn_match': False,
                'year_match': bool(book_year and book_year == r_year),
                'source': 'exact',
                'user_verdict': '',
            })
            continue
        if len(rcl) > 3 and rcl in bcl:
            matches.append({
                'book': book_full, 'item': r_full, 'score': 100.0,
                'matched_phrases': [r_full],
                'matched_words': rwc,
                'book_total_words': btw,
                'registry_total_words': rwc,
                'isbn_match': False,
                'year_match': bool(book_year and book_year == r_year),
                'source': 'exact',
                'user_verdict': '',
            })
            continue

        # 3) Пересечение стемов
        r_stems = set(w['stem'] for w in rw)
        if len(bss & r_stems) < 2:
            continue

        found = find_continuous_matches(bw, rw)
        if not found:
            continue
        mc = sum(mm['chars'] for mm in found)
        mw = sum(mm['length'] for mm in found)
        pct = calculate_percent_from_min(btc, rc, btw, rwc, mc, mw, found)
        if book_full.lower() == r_full.lower():
            pct = 100.0

        # Бонус за год
        year_match = bool(book_year and book_year == r_year)
        if year_match and pct < 100:
            pct = min(100.0, pct + 5)

        if pct >= min_score:
            matches.append({
                'book': book_full, 'item': r_full,
                'score': round(pct, 1),
                'matched_phrases': [mm['phrase'] for mm in found],
                'matched_words': mw,
                'matched_chars': mc,
                'book_total_words': btw,
                'registry_total_words': rwc,
                'strike_count': len(found),
                'max_strike_len': max(mm['length'] for mm in found),
                'isbn_match': False,
                'year_match': year_match,
                'source': 'fuzzy',
                'user_verdict': '',
            })

    matches.sort(key=lambda x: (x['score'] == 100.0, x['score']), reverse=True)
    return matches


# ============================================================
# ГЛАВНАЯ ФУНКЦИЯ: run_search (для worker_server)
# ============================================================
def _load_registry_cached(registry_file):
    """Кеш реестра: если файл не менялся — берём из памяти."""
    key = registry_file
    try:
        st = os.stat(registry_file)
        fingerprint = (st.st_mtime_ns, st.st_size)
    except Exception:
        fingerprint = (0, 0)
    c = _registry_cache.get(key)
    if c and c.get('fingerprint') == fingerprint:
        return c['records']

    t0 = time.time()
    records = read_file(registry_file)
    log_info(f"Реестр загружен: {len(records)} записей за {time.time()-t0:.1f}с")
    _registry_cache[key] = {'records': records, 'fingerprint': fingerprint}
    # Храним только 5 последних реестров
    if len(_registry_cache) > 5:
        oldest = min(_registry_cache.keys(),
                     key=lambda k: _registry_cache[k].get('fingerprint', (0, 0))[0])
        if oldest != key:
            _registry_cache.pop(oldest, None)
    return records


def run_search(task, on_progress=None, is_cancelled=None):
    """
    Главная функция сверки.

    task = {
        'user': str,
        'task_id': str,
        'my_file': path,
        'registry_file': path,
        'title_col': int|None,
        'author_col': int|None,
        'year_col': int|None,
        'isbn_col': int|None,
        'min_score': int,
        'filename': str,
        'fsem_date': str,
    }

    on_progress(pct: int, status: str, eta: str) — callback прогресса.
        Вызывается часто, воркер сам решает, когда слать в web.
    is_cancelled() -> bool  — проверка флага отмены.

    Возвращает dict:
        {
            'results': [...],
            'all_books': [...],      # строки «full» из файла юзера
            'all_registry': [...],   # строки «full» из ФСЭМ
            'total_found': int,
            'total_matches': int,
            'total_books_unique': int,
            'total_registry_unique': int,
            'total_books_all': int,
            'total_registry_all': int,
            'time': float,
            'check_date': str,
            'fsem_date': str,
            'filename': str,
            'min_score': int,
            'timestamp': str,
        }
    """
    started = time.time()
    user = task.get('user', '?')
    task_id = task.get('task_id', '?')
    my_file = task['my_file']
    registry_file = task['registry_file']
    tc = task.get('title_col')
    ac = task.get('author_col')
    yc = task.get('year_col')
    ic = task.get('isbn_col')
    min_score = int(task.get('min_score', 50))
    filename = task.get('filename', os.path.basename(my_file))
    fsem_date = task.get('fsem_date', '—')

    # --- вспомогательные ---
    def _check_cancel():
        if is_cancelled and is_cancelled():
            raise RuntimeError("Отменено")

    # Автоматическое определение колонок, если не заданы
    if (tc is None or ac is None) and Path(my_file).suffix.lower() in ('.xlsx', '.xls'):
        auto_tc, auto_ac, auto_yc, auto_ic, _, _, _, _ = detect_excel_columns(my_file)
        tc = tc or auto_tc
        ac = ac or auto_ac
        if yc is None:
            yc = auto_yc
        if ic is None:
            ic = auto_ic

    def emit(pct, status='', eta='---'):
        if on_progress:
            try:
                on_progress(int(pct), status, eta)
            except Exception as e:
                log_error(f"on_progress error: {e}")

    log_info(f"[{user}] Начинаю сверку. task={task_id}")
    emit(0, "Чтение файла...")

    # --- читаем файл юзера ---
    _check_cancel()
    user_records = read_file(my_file, tc, ac, yc, ic)
    if not user_records:
        raise RuntimeError("Не удалось прочитать файл или он пуст")
    total_books_all = len(user_records)
    log_info(f"[{user}] Файл юзера: {total_books_all} записей")

    emit(5, f"Прочитано {total_books_all} книг. Чтение ФСЭМ...")

    # --- читаем реестр (с кешем) ---
    _check_cancel()
    registry_records = _load_registry_cached(registry_file)
    if not registry_records:
        raise RuntimeError("Не удалось прочитать ФСЭМ")
    total_registry_all = len(registry_records)

    if len(registry_records) < 5:
        raise RuntimeError(f"В ФСЭМ только {len(registry_records)} записей — мало данных")
    if len(user_records) == 0:
        raise RuntimeError("В файле нет книг")

    emit(15, f"ФСЭМ: {total_registry_all} записей. Подготовка...")

    # --- извлекаем названия (строки 'full') ---
    n1 = extract_names(user_records, clean_mode=True)
    n2 = extract_names(registry_records, clean_mode=False)
    if len(n2) < 5 or len(n1) == 0:
        raise RuntimeError("Мало данных после извлечения названий")

    raw_books = [r['full'] for r in user_records]
    raw_registry = [r['full'] for r in registry_records]

    log_info(f"[{user}] Уникальных: юзер {len(n1)}, ФСЭМ {len(n2)}")

    # --- предобработка реестра: слова, стемы, длины ---
    emit(20, "Индексация ФСЭМ...")
    rd = []
    ti = len(registry_records)
    for idx, r in enumerate(registry_records):
        _check_cancel()
        full = r['full']
        m = get_meaningful_words(full)
        if len(m) >= 2:
            _stems = set(w['stem'] for w in m)
            rd.append({
                'num': idx + 1,
                'item': full,
                'words': m,
                'stems': _stems,
                # Длинные стемы — для допуска на одну опечатку. Держим отдельно,
                # чтобы не перебирать весь набор слов на каждом сравнении.
                'long_stems': set(s for s in _stems if len(s) >= 7),
                'total_chars': sum(w['len'] for w in m),
                'total_words': len(m),
                'year': r.get('year', '') or '',
                'isbn': normalize_isbn(r.get('isbn', '')),
            })
        if idx % 500 == 0 and ti > 0:
            p = 20 + int((idx / ti) * 10)  # 20..30
            emit(p, f"Индексация ФСЭМ: {int(idx/ti*100)}%")

    emit(30, f"Индексация готова ({len(rd)} записей)")

    # --- инвертированные индексы: сравнение только с кандидатами ---
    from collections import defaultdict as _dd
    stem_index = _dd(list)
    isbn_index = _dd(list)
    # Индекс с допуском на опечатку: у длинного слова берём начало и конец,
    # «мусульанин» и «мусульманин» дают один ключ. Иначе книга с опечаткой
    # не попадала даже в кандидаты.
    fkey_index = _dd(list)
    for _i, _r in enumerate(rd):
        _r['rcl'] = clean_text(_r['item']).lower()
        _q = ' '.join(RE_QUOTED.findall(_r['item']))
        # Слова из кавычек: по ним проверяем, что короткое название — это
        # название материала, а не случайный набор слов из описания.
        _r['quoted'] = get_meaningful_words(_q) if _q else []
        for _st in _r['stems']:
            stem_index[_st].append(_i)
            if len(_st) >= 7:
                fkey_index[_fkey(_st)].append(_i)
        if _r['isbn']:
            isbn_index[_r['isbn']].append(_i)
    t_search_start = time.time()
    log_info(f"[{user}] Индекс: {len(stem_index)} стемов, {len(isbn_index)} ISBN")

    # --- основная сверка ---
    all_results = {}
    tb = len(user_records)
    total_matches = 0

    # Пустые записи отбрасываем, но короткие названия проверяем:
    # иначе они молча остаются «не проверено» и выглядят как ошибка сервиса.
    user_records = [r for r in user_records if (r.get('full') or '').strip()]
    log_info(f"[{user}] К проверке: {len(user_records)} книг")

    # Честная оценка времени: медиана времени на книгу по последним замерам,
    # а не средняя с начала (иначе один медленный старт врёт на весь прогон).
    _chunk = []
    _eta_done = 0
    _eta_ts = t_search_start
    for i, book_rec in enumerate(user_records):
        _check_cancel()
        book_full = book_rec['full']
        book_year = (book_rec.get('year') or '').strip()
        book_isbn = normalize_isbn(book_rec.get('isbn') or '')

        bw = get_meaningful_words(book_full)
        if not bw:
            continue
        bss = set(w['stem'] for w in bw)
        btc = sum(w['len'] for w in bw)
        btw = len(bw)
        bcl = clean_text(book_full).lower()

        book_matches = []

        # 1) ISBN — жёсткое правило (мгновенно)
        if book_isbn:
            for rd_item in (rd[_i] for _i in isbn_index.get(book_isbn, ())):
                if rd_item['isbn'] and rd_item['isbn'] == book_isbn:
                    book_matches.append({
                        'book': book_full,
                        'item': rd_item['item'],
                        'reg_num': rd_item.get('num', 0),
                        'score': 100.0,
                        'matched_phrases': ['ISBN: ' + book_isbn],
                        'matched_words': rd_item['total_words'],
                        'book_total_words': btw,
                        'registry_total_words': rd_item['total_words'],
                        'isbn_match': True,
                        'year_match': bool(book_year and rd_item['year'] == book_year),
                        'source': 'isbn',
                        'user_verdict': '',
                    })

        # 2) Кандидаты по стемам: вместо полного перебора реестра на каждой
        #    книге — только записи, у которых есть общий стем с книгой.
        #    Любое точное вхождение заведомо попадает в этот набор.
        _cnt = {}
        _use_fkey = btw <= 6  # опечатка важна для коротких названий
        for _st in bss:
            for _ri in stem_index.get(_st, ()):
                _cnt[_ri] = _cnt.get(_ri, 0) + 1
            if _use_fkey and len(_st) >= 7:
                # «Рядом» из-за опечатки считаем за отдельный сигнал.
                for _ri in fkey_index.get(_fkey(_st), ()):
                    if _st not in rd[_ri]['stems']:
                        _cnt[_ri] = _cnt.get(_ri, 0) + 1
        already = {m['item'] for m in book_matches}

        # 2a) Книга целиком входит в запись реестра.
        #     Такой записи есть все стемы книги, значит она лежит в списке
        #     самого редкого стема — его и перебираем.
        if len(bcl) > 3 and bss:
            _rare = min(bss, key=lambda _s: len(stem_index.get(_s, ())))
            for _ri in stem_index.get(_rare, ()):
                rd_item = rd[_ri]
                if rd_item['item'] in already:
                    continue
                if bcl in rd_item['rcl']:
                    # Короткое название (до 5 слов) засчитываем, только если оно
                    # действительно цитируется в записи ФСЭМ. Иначе «Королевство
                    # Саудовская Аравия» из адреса издательства — «точное» совпадение.
                    if btw <= 4 and not _title_in_quotes(bw, btw, rd_item):
                        continue
                    book_matches.append({
                        'book': book_full, 'item': rd_item['item'], 'reg_num': rd_item.get('num', 0),
                        'score': 100.0,
                        'matched_phrases': [book_full],
                        'matched_words': btw,
                        'book_total_words': btw,
                        'registry_total_words': rd_item['total_words'],
                        'isbn_match': False,
                        'year_match': bool(book_year and rd_item['year'] == book_year),
                        'source': 'exact',
                        'user_verdict': '',
                    })
                    already.add(rd_item['item'])

        # 2b) Запись реестра входит в книгу — только среди кандидатов.
        for _ri in _cnt:
            rd_item = rd[_ri]
            if rd_item['item'] in already:
                continue
            rcl = rd_item['rcl']
            # Запись из одного короткого слова («Шура») внутри названия книги —
            # это другое издание, а не совпадение.
            if rd_item['total_words'] < 2:
                continue
            if len(rcl) > 3 and rcl in bcl:
                book_matches.append({
                    'book': book_full, 'item': rd_item['item'],
                    'reg_num': rd_item.get('num', 0),
                    'score': 100.0,
                    'matched_phrases': [rd_item['item']],
                    'matched_words': rd_item['total_words'],
                    'book_total_words': btw,
                    'registry_total_words': rd_item['total_words'],
                    'isbn_match': False,
                    'year_match': bool(book_year and rd_item['year'] == book_year),
                    'source': 'exact',
                    'user_verdict': '',
                })
                already.add(rd_item['item'])

        # 3) Нечёткое сравнение — те же кандидаты с общими стемами
        bw_lim = bw[:60] if len(bw) > 60 else bw
        # Короткому названию хватает двух общих слов (второе может быть с
        # опечаткой), длинному — трёх: иначе кандидатов слишком много.
        _min_sig = 2 if btw <= 5 else 3
        for _ri, _n in _cnt.items():
            if _n < _min_sig:
                continue
            rd_item = rd[_ri]
            if rd_item['item'] in already:
                continue

            # Кандидат уже отобран индексом по двум сигналам (точным или с
            # опечаткой). Здесь — только требование 25% общих слов: без него
            # перебор разрастался в разы на коротких названиях.
            short_len = min(btw, rd_item['total_words'])
            if _cnt[_ri] < max(2, int(short_len * 0.25)):
                continue

            # Обрезаем слишком длинные тексты (это ускоряет сравнение в разы)
            if len(rd_item['words']) > 60:
                rw_lim = rd_item['words'][:60]
            else:
                rw_lim = rd_item['words']

            found = find_continuous_matches(bw_lim, rw_lim)
            if not found:
                continue

            # Короткое название совпало, но не как название материала ФСЭМ —
            # это случайный набор слов в описании. Не считаем совпадением.
            if btw <= 4 and not _title_in_quotes(bw, btw, rd_item):
                continue

            mc = sum(mm['chars'] for mm in found)
            mw = sum(mm['length'] for mm in found)
            pct = calculate_percent_from_min(
                btc, rd_item['total_chars'],
                btw, rd_item['total_words'],
                mc, mw, found
            )
            if book_full.lower() == rd_item['item'].lower():
                pct = 100.0
            elif btw <= 4 and mw >= btw:
                # Название целиком найдено как название — процент выше штрафа
                # за короткое название, иначе точное попадание висит на 50%.
                pct = min(100.0, pct + 25)
            year_match = bool(book_year and rd_item['year'] == book_year)
            if year_match and pct < 100:
                pct = min(100.0, pct + 5)
            if pct >= min_score:
                book_matches.append({
                    'book': book_full, 'item': rd_item['item'],
                    'reg_num': rd_item.get('num', 0),
                    'score': round(pct, 1),
                    'matched_phrases': [mm['phrase'] for mm in found],
                    'matched_words': mw,
                    'matched_chars': mc,
                    'book_total_words': btw,
                    'registry_total_words': rd_item['total_words'],
                    'strike_count': len(found),
                    'max_strike_len': max(mm['length'] for mm in found),
                    'isbn_match': False,
                    'year_match': year_match,
                    'source': 'fuzzy',
                    'user_verdict': '',
                })
                already.add(rd_item['item'])

        if book_matches:
            book_matches.sort(
                key=lambda x: (x['score'] == 100.0, x['score']),
                reverse=True
            )
            all_results[book_full] = book_matches
            total_matches += len(book_matches)

        # Прогресс 30..99
        if tb > 0:
            pct_done = (i + 1) / tb
            p = 30 + int(pct_done * 69)
            if i % max(1, tb // 100) == 0 or i == tb - 1:
                now_ts = time.time()
                done = i + 1
                chunk_n = done - _eta_done
                if chunk_n > 0:
                    _chunk.append((now_ts - _eta_ts) / chunk_n)
                    if len(_chunk) > 60:
                        del _chunk[:-60]
                _eta_done = done
                _eta_ts = now_ts
                if len(_chunk) >= 5 and tb > done:
                    _sorted = sorted(_chunk)
                    eta_sec = _sorted[len(_sorted) // 2] * (tb - done)
                    if eta_sec < 60:
                        eta = f"{max(1, int(round(eta_sec)))}с"
                    elif eta_sec < 3600:
                        eta = f"{int(eta_sec // 60)}м {int(eta_sec % 60)}с"
                    else:
                        eta = f"{int(eta_sec // 3600)}ч {int((eta_sec % 3600) // 60)}м"
                else:
                    eta = '---'
                emit(p, f"Сверка идёт", eta)

    emit(99, "Формирование результата...")

    # --- собираем результат ---
    rl = []
    for book, matches in all_results.items():
        cl = []
        for m in matches:
            cl.append({
                'book': m['book'],
                'item': m['item'],
                'reg_num': m.get('reg_num', 0),
                'score': m['score'],
                'matched_phrases': m.get('matched_phrases', []),
                'matched_words': m.get('matched_words', 0),
                'book_total_words': m.get('book_total_words', 0),
                'registry_total_words': m.get('registry_total_words', 0),
                'isbn_match': m.get('isbn_match', False),
                'year_match': m.get('year_match', False),
                'source': m.get('source', ''),
                'user_verdict': m.get('user_verdict', ''),
            })
        rl.append({'book': book, 'matches': cl})

    el = time.time() - started
    check_dt = datetime.now().strftime('%d.%m.%Y %H:%M')

    result = {
        "timestamp": time.strftime("%Y-%m-%d %H:%M:%S"),
        "check_date": check_dt,
        "fsem_date": fsem_date,
        "filename": filename,
        "min_score": min_score,
        "total_books_raw": len(raw_books),
        "total_registry_raw": len(raw_registry),
        "total_books_all": total_books_all,
        "total_registry_all": total_registry_all,
        "total_books_unique": len(n1),
        "total_registry_unique": len(n2),
        "total_found": len(all_results),
        "total_matches": total_matches,
        "time": round(el, 1),
        "results": rl,
        # extras
        "all_books": raw_books,
        "all_registry": raw_registry,
    }

    emit(100, "Готово!", "0м 0с")
    log_info(f"[{user}] Готово за {el:.1f}с, найдено {len(all_results)} книг, "
             f"{total_matches} совпадений")
    return result


# ============================================================
# САМОПРОВЕРКА (при запуске файла напрямую)
# ============================================================
if __name__ == '__main__':
    import sys
    print("worker_core.py — ядро сверки. Импортируется из worker_server.py")
    print(f"openpyxl: {XLSX_SUPPORT}")
    print(f"xlrd:     {XLS_SUPPORT}")
    print(f"PyPDF2:   {PDF_SUPPORT}")

    if len(sys.argv) >= 3:
        my = sys.argv[1]
        reg = sys.argv[2]
        print(f"\nТестовый запуск: {my} vs {reg}\n")

        def prog(p, s, e):
            print(f"  {p:3d}% — {s}  ETA: {e}")

        t0 = time.time()
        try:
            r = run_search({
                'user': 'test',
                'task_id': 'cli-test',
                'my_file': my,
                'registry_file': reg,
                'title_col': None,
                'author_col': None,
                'year_col': None,
                'isbn_col': None,
                'min_score': 50,
                'filename': os.path.basename(my),
                'fsem_date': '—',
            }, on_progress=prog)
            print(f"\nНайдено книг: {r['total_found']}")
            print(f"Совпадений: {r['total_matches']}")
            print(f"Время: {r['time']}с")
        except Exception as e:
            print(f"\nОШИБКА: {e}")
            traceback.print_exc()
    else:
        print("\nЗапусти с аргументами для теста:")
        print("  python worker_core.py my_books.xlsx fsem.docx")
