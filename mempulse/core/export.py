"""CSV and Excel reports built from stored history."""
import csv
import time
from datetime import datetime
from pathlib import Path

from .models import MB
from .storage import HistoryReader


def _safe(value):
    """Stops spreadsheet apps from running a process name as a formula."""
    if isinstance(value, str) and value[:1] in ("=", "+", "-", "@", "\t", "\r"):
        return "'" + value
    return value


def _mb(value):
    return None if value is None else round(value / MB, 1)


def _when(ts):
    return datetime.fromtimestamp(ts).replace(microsecond=0)


def build_tables(reader: HistoryReader, hours: int, processes, system: dict) -> dict[str, list]:
    """Sheet name -> rows, header first."""
    since = time.time() - hours * 3600
    bucket = 10 if hours <= 1 else 60
    summary = reader.summary(since)
    rows = [["Item", "Value"], ["Report created", _when(time.time())], ["Period (hours)", hours],
            ["Computer", system["hostname"]], ["Windows", f"{system['os']} {system['version']}"],
            ["Processor", system["cpu"]]]
    if summary:
        rows += [["First sample in period", _when(summary["first_ts"])],
                 ["Total RAM (MB)", _mb(summary["total"])],
                 ["Average in use (MB)", _mb(summary["average"])],
                 ["Peak in use (MB)", _mb(summary["peak"])],
                 ["Peak time", _when(summary["peak_ts"])],
                 ["Lowest available (MB)", _mb(summary["lowest_available"])]]
    return {
        "Summary": rows,
        "Memory": [["Time", "Average in use (MB)", "Peak in use (MB)", "Cached (MB)", "Committed (MB)",
                    "Available (MB)"]]
        + [[_when(r[0]), *map(_mb, r[1:])] for r in reader.series(since, bucket)],
        "Apps": [["App", "Average (MB)", "Peak (MB)", "Most processes"]]
        + [[n, _mb(a), _mb(p), c] for n, a, p, c in reader.top_apps(since, 100)],
        "Processes": [["Name", "PID", "Memory (MB)", "Working set (MB)", "Private bytes (MB)"]]
        + [[p.name, p.pid, _mb(p.private_ws), _mb(p.working_set), _mb(p.private_bytes)]
           for p in sorted(processes, key=lambda p: -p.private_ws)],
        "Events": [["Time", "Type", "Severity", "Event", "Detail"]]
        + [[_when(e.ts), *e[1:]] for e in reader.events(since, 5000)],
    }


def write_report(path: Path, tables: dict[str, list]) -> list[Path]:
    """.xlsx makes one workbook; .csv makes one file per table. Returns the files written."""
    path = Path(path)
    if path.suffix.lower() == ".xlsx":
        from openpyxl import Workbook  # loaded on demand: it is large and rarely needed
        from openpyxl.utils import get_column_letter
        book = Workbook(write_only=True)
        for name, rows in tables.items():
            sheet = book.create_sheet(name)
            sheet.freeze_panes = "A2"
            for i in range(len(rows[0])):
                sheet.column_dimensions[get_column_letter(i + 1)].width = 28 if i == 0 else 20
            for row in rows:
                sheet.append([_safe(v) for v in row])
        book.save(path)
        return [path]
    written = []
    for name, rows in tables.items():
        target = path.with_name(f"{path.stem}-{name.lower()}.csv")
        with target.open("w", newline="", encoding="utf-8-sig") as file:
            csv.writer(file).writerows([_safe(v) for v in row] for row in rows)
        written.append(target)
    return written
