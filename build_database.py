"""Rebuild the annotated project dataset from fieldwork.tsv and the reviewed source notes."""

import argparse
from contextlib import closing
import csv
import json
import re
import sqlite3
from pathlib import Path
from tempfile import NamedTemporaryFile

LOCAL = "Локальный объект / организация"
MULTI = "Несколько объектов Ленобласти"
GROUP = "Группа компаний"
ENTITY = "Юрлицо целиком вместо филиала"
UNKNOWN = "Граница охвата не подтверждена"

# IDs refer to the preserved fieldwork records and source links.
SCOPE_EXCEPTIONS = {
    MULTI: {9, 36, 37, 71, 97, 148, 149, 158, 173, 187, 502, 503, 504, 505,
            506, 507, 511, 512, 524, 529, 540, 544},
    GROUP: {75, 110},
    ENTITY: {94},
    UNKNOWN: {3, 15, 24, 95, 96, 525},
}
DISTRICT_FROM_ADDRESS = {263: "Всеволожский", 285: "Гатчинский", 286: "Всеволожский"}
PUBLICATION = {1, 5, 7, 14, 15, 16, 19, 24, 25, 36, 41, 148, 187, 260, 263,
               286, 338, 371, 515, 519, 526, 527, 528, 537, 540, 541}
SOURCE_TYPES = {
    "Отчёт / документ работодателя": {11, 33, 34, 71, 89, 95, 96, 97, 117, 274, 285,
                                     502, 503, 504, 505, 510, 511, 512, 513, 514,
                                     516, 520, 521, 522, 524, 539},
    "Сообщение работодателя": {1, 5, 7, 15, 16, 19, 24, 25, 28, 36, 94, 118, 148,
                               149, 187, 260, 263, 338, 371, 501, 538},
    "Муниципальный / региональный отчёт": {26, 39, 286, *range(529, 537), *range(542, 547)},
    "Внешняя публикация / интервью": {14, 37, 41, 515, 519, 526, 527, 528, 537, 540, 541},
}
PROFILE = "Профиль / карьера работодателя"
RECENT = "2024–2026"
HISTORICAL = "До 2024 года"
UNDATED = "Без даты"
REPORT_PERIOD = "Период показателя"
PUB_DATE = "Дата публикации / источника"
UNSPECIFIED_DATE = "Дата отсутствует"
REVIEWED = {
    "analysis_municipality": "Район для анализа",
    "geographic_scope": "Категория охвата",
    "time_class": "Группа по давности",
    "date_basis": "К чему относится дата",
    "source_type": "Тип источника числа",
    "inn": "ИНН юрлица",
    "inn_url": "Источник ИНН",
}


def read_tsv(path):
    with path.open(encoding="utf-8", newline="") as stream:
        return list(csv.DictReader(stream, delimiter="\t"))


def invert(categories):
    result = {}
    for tag, members in categories.items():
        for number in members:
            if number in result:
                raise ValueError(f"Duplicate tag for ID {number}")
            result[number] = tag
    return result


def valid_inn(value):
    weights = (2, 4, 10, 3, 5, 9, 4, 6, 8)
    return (re.fullmatch(r"[0-9]{10}", value) is not None
            and sum(int(digit) * weight for digit, weight in zip(value, weights)) % 11 % 10 == int(value[-1]))


def load_rows(directory):
    rows = read_tsv(directory / "fieldwork.tsv")
    inn_path = directory / "verified_inn.tsv"
    inn = {int(row["id"]): row for row in read_tsv(inn_path)} if inn_path.exists() else {}
    scope = invert(SCOPE_EXCEPTIONS)
    source = invert(SOURCE_TYPES)
    all_ids = {int(row["id"]) for row in rows}
    numeric_ids = {int(row["id"]) for row in rows if row["headcount"]}
    if len(all_ids) != len(rows) or not set(inn) <= all_ids:
        raise ValueError("Invalid review IDs")
    if not (set(DISTRICT_FROM_ADDRESS) | set(scope) | set(source) | PUBLICATION) <= numeric_ids:
        raise ValueError("Review metadata requires a numeric observation")
    for row in rows:
        number = int(row["id"])
        verified = inn.get(number, {})
        row.update(dict.fromkeys(REVIEWED, ""))
        row["analysis_municipality"] = row["municipality"] or DISTRICT_FROM_ADDRESS.get(number, "")
        if verified:
            if not valid_inn(verified["inn"]) or not verified["inn_url"].startswith("https://"):
                raise ValueError(f"Invalid INN evidence for ID {number}")
            row.update(inn=verified["inn"], inn_url=verified["inn_url"])
        if not row["headcount"]:
            continue
        if not row["count_url"].startswith("https://"):
            raise ValueError(f"Missing headcount source for ID {number}")
        years = [int(year) for year in re.findall(r"(?<!\d)20\d{2}(?!\d)", row["period"])]
        if row["period"] and not years:
            raise ValueError(f"Unrecognized period for ID {number}")
        if years and max(years) > 2026:
            raise ValueError(f"Future period for ID {number}")
        row.update(
            geographic_scope=scope.get(number, LOCAL),
            time_class=(RECENT if max(years) >= 2024 else HISTORICAL) if years else UNDATED,
            date_basis=(PUB_DATE if number in PUBLICATION else REPORT_PERIOD) if years else UNSPECIFIED_DATE,
            source_type=source.get(number, PROFILE),
        )
    return rows


def build_database(rows, output):
    fields = tuple(rows[0])
    declarations = {"id": "INTEGER PRIMARY KEY", "headcount": "REAL CHECK (headcount > 0)"}
    column_defs = ", ".join(f"{key} {declarations.get(key, 'TEXT')}" for key in fields)
    placeholders = ", ".join("?" for _ in fields)
    with NamedTemporaryFile(dir=output.parent, suffix=".sqlite", delete=False) as file:
        temporary = Path(file.name)
    try:
        with closing(sqlite3.connect(temporary)) as db, db:
            db.execute(f"CREATE TABLE enterprises ({column_defs})")
            db.executemany(
                f"INSERT INTO enterprises VALUES ({placeholders})",
                ([row[key] or None for key in fields] for row in rows),
            )
            # This view controls geography only. Periods and definitions still need filtering.
            db.execute(f"CREATE VIEW local_headcounts AS SELECT * FROM enterprises WHERE geographic_scope = '{LOCAL}'")
            counts = db.execute("SELECT COUNT(*), COUNT(headcount) FROM enterprises").fetchone()
            expected = (len(rows), sum(bool(row["headcount"]) for row in rows))
            if counts != expected or db.execute("PRAGMA integrity_check").fetchone() != ("ok",):
                raise ValueError("SQLite validation failed")
        temporary.replace(output)
    finally:
        temporary.unlink(missing_ok=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=Path(__file__).with_name("enterprises.sqlite"))
    parser.add_argument("--json", type=Path, help="Optional input for the Excel builder")
    args = parser.parse_args()
    rows = load_rows(Path(__file__).resolve().parent)
    build_database(rows, args.output)
    if args.json:
        args.json.write_text(json.dumps(rows, ensure_ascii=False), encoding="utf-8")
