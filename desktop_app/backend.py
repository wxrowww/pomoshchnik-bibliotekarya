"""JSON CLI used by the Electron window. Files stay on this computer."""
import argparse
import json
import os
import shutil
import sys
import tempfile
import urllib.request
import zipfile
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import worker_core

DATA = Path(os.environ.get("APPDATA") or Path.home()) / "PomoshchnikBibliotekarya"
REGISTRY = DATA / "exportfsm.docx"
REPORTS = DATA / "reports"
SOURCE = ROOT / "fsem_files" / "exportfsm.docx"
URL = "https://minjust.gov.ru/uploaded/files/exportfsm.docx"


def setup():
    REPORTS.mkdir(parents=True, exist_ok=True)
    if not REGISTRY.exists() and SOURCE.exists():
        shutil.copy2(SOURCE, REGISTRY)


def state():
    setup()
    return {"registry": str(REGISTRY), "registry_date": datetime.fromtimestamp(REGISTRY.stat().st_mtime).strftime("%d.%m.%Y %H:%M") if REGISTRY.exists() else None, "reports": str(REPORTS), "local_only": True}


def update():
    setup()
    temporary = None
    try:
        request = urllib.request.Request(URL, headers={"User-Agent": "PomoshchnikBibliotekarya/1.0"})
        with urllib.request.urlopen(request, timeout=40) as response:
            data = response.read(30 * 1024 * 1024 + 1)
        if len(data) > 30 * 1024 * 1024:
            raise ValueError("Файл списка слишком большой")
        with tempfile.NamedTemporaryFile(dir=DATA, suffix=".docx", delete=False) as file:
            temporary = Path(file.name)
            file.write(data)
        with zipfile.ZipFile(temporary) as archive:
            if "word/document.xml" not in archive.namelist():
                raise ValueError("Получен некорректный документ")
        temporary.replace(REGISTRY)
        return state()
    finally:
        if temporary and temporary.exists():
            temporary.unlink()


def check(path, score):
    setup()
    source = Path(path)
    if not source.is_file():
        raise ValueError("Файл каталога не найден")
    if not REGISTRY.exists():
        raise ValueError("Список Минюста ещё не загружен")
    if source.suffix.lower() not in {".xlsx", ".xls", ".txt", ".docx", ".pdf"}:
        raise ValueError("Формат файла не поддерживается")
    task = {"user": "desktop", "task_id": datetime.now().strftime("%Y%m%d%H%M%S"), "my_file": str(source), "registry_file": str(REGISTRY), "filename": source.name, "min_score": max(30, min(100, int(score))), "fsem_date": datetime.fromtimestamp(REGISTRY.stat().st_mtime).strftime("%d.%m.%Y")}
    result = worker_core.run_search(task)
    report = REPORTS / f"report-{task['task_id']}.json"
    report.write_text(json.dumps(result, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    return {"report": str(report), "matches": result.get("total_matches", 0), "books": result.get("total_books_all", 0), "registry_date": task["fsem_date"]}


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("command", choices=["state", "update", "check"])
    parser.add_argument("--file")
    parser.add_argument("--score", type=int, default=50)
    args = parser.parse_args()
    try:
        value = state() if args.command == "state" else update() if args.command == "update" else check(args.file or "", args.score)
        print(json.dumps({"ok": True, "data": value}, ensure_ascii=False))
    except Exception as exc:
        print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False))
        sys.exit(1)
