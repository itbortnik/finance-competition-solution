"""Модуль А. Загрузка и предварительная обработка финансовых данных.

Демо: python module_a.py --demo
Свои данные: python module_a.py --sources ./input --db ./warehouse-a.sqlite

В каталоге источников нужен as_of.txt с датой среза в формате ГГГГ-ММ-ДД.
Импорт читает sales.csv (UTF-8, разделитель ;), bank.json (массив объектов),
erp.xml (элементы <record> с атрибутами), billing.sqlite (таблица invoices)
и DBM documents (значения в формате JSON). Используйте имеющиеся источники.
Общая схема полей задана в FIELDS. Суммы источников указаны в рублях,
в хранилище они представлены целым числом копеек. Для входящих платежей
используйте kind=in, для исходящих — kind=out. У открытого счёта settled пустой.

Результат записывается в SQLite. Таблица records хранит счета, jobs — запуски,
imports — статистику по источникам и примеры ошибок. В jobs время сохранено в UTC.

Для пяти демонстрационных источников достаточно стандартного Python.
Для MongoDB установите pymongo и задайте MONGO_URI, MONGO_DB и MONGO_COLLECTION.
"""

import argparse
import csv
import dbm.dumb
import json
import os
import sqlite3
import sys
import xml.etree.ElementTree as ET
from contextlib import closing, contextmanager
from datetime import date, datetime, timezone
from decimal import Decimal
from pathlib import Path
from tempfile import TemporaryDirectory

FIELDS = ("id", "issued", "due", "settled", "kind", "branch", "category", "party", "amount", "updated")

SCHEMA = """
CREATE TABLE IF NOT EXISTS records (
  id TEXT PRIMARY KEY, issued TEXT NOT NULL, due TEXT NOT NULL, settled TEXT,
  kind TEXT NOT NULL CHECK(kind IN ('in','out')), branch TEXT NOT NULL,
  category TEXT NOT NULL, party TEXT NOT NULL, cents INTEGER NOT NULL,
  updated TEXT NOT NULL, source TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS records_settled ON records(settled, branch);
CREATE INDEX IF NOT EXISTS records_issued ON records(issued, branch);
CREATE TABLE IF NOT EXISTS jobs (
  id INTEGER PRIMARY KEY, started TEXT NOT NULL, finished TEXT, state TEXT NOT NULL,
  as_of TEXT, message TEXT
);
CREATE TABLE IF NOT EXISTS imports (
  job_id INTEGER NOT NULL REFERENCES jobs(id), source TEXT NOT NULL,
  seen INTEGER NOT NULL, rejected INTEGER NOT NULL, duplicates INTEGER NOT NULL,
  changed INTEGER NOT NULL, problems TEXT NOT NULL
);
"""

UPSERT = """
INSERT INTO records VALUES (?,?,?,?,?,?,?,?,?,?,?)
ON CONFLICT(id) DO UPDATE SET issued=excluded.issued,due=excluded.due,
 settled=excluded.settled,kind=excluded.kind,branch=excluded.branch,
 category=excluded.category,party=excluded.party,cents=excluded.cents,updated=excluded.updated,
 source=excluded.source
WHERE excluded.updated >= records.updated
 AND (excluded.issued,excluded.due,excluded.settled,excluded.kind,excluded.branch,
      excluded.category,excluded.party,excluded.cents,excluded.updated,excluded.source)
 IS NOT (records.issued,records.due,records.settled,records.kind,records.branch,
         records.category,records.party,records.cents,records.updated,records.source)
"""


def utc_now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def csv_rows(path):
    with path.open(newline="", encoding="utf-8-sig") as file:
        return list(csv.DictReader(file, delimiter=";"))


def sql_rows(path):
    db = sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)
    db.row_factory = sqlite3.Row
    try:
        return [dict(row) for row in db.execute("SELECT * FROM invoices")]
    finally:
        db.close()


def document_rows(path):
    with dbm.dumb.open(str(path), "r") as db:
        return [json.loads(db[key]) for key in db.keys()]


def sources(root, include_mongo=True):
    adapters = {
        "CSV": ("sales.csv", csv_rows),
        "JSON": ("bank.json", lambda p: json.loads(p.read_text(encoding="utf-8-sig"))),
        "XML": ("erp.xml", lambda p: [dict(row.attrib) for row in ET.parse(p).getroot().findall("record")]),
        "SQLite": ("billing.sqlite", sql_rows),
        "DBM": ("documents", document_rows),
    }
    active = []
    for source, (name, reader) in adapters.items():
        path = root / name
        marker = path.with_suffix(".dat") if source == "DBM" else path
        if marker.is_file():
            active.append((source, reader(path)))
    uri = os.environ.get("MONGO_URI") if include_mongo else None
    if uri:
        from pymongo import MongoClient

        with MongoClient(uri, serverSelectionTimeoutMS=5000) as client:
            collection = client[os.environ.get("MONGO_DB", "finance")][os.environ.get("MONGO_COLLECTION", "invoices")]
            active.append(("MongoDB", list(collection.find({}, {"_id": False}))))
    if not active:
        raise ValueError(f"В каталоге {root.name} нет источников данных.")
    if any(not isinstance(rows, list) for _, rows in active):
        raise ValueError("Ожидается список записей в каждом источнике.")
    return active


def cleaned_date(value):
    text = str(value).strip()
    try:
        return date.fromisoformat(text).isoformat()
    except ValueError:
        return datetime.strptime(text, "%d.%m.%Y").date().isoformat()


def normalize(row, source, as_of):
    if not isinstance(row, dict):
        raise ValueError("Ожидается объект")
    values = {name: " ".join(str(row.get(name) or "").split())
              for name in ("id", "kind", "branch", "category", "party")}
    if not all(values.values()) or values["kind"] not in ("in", "out"):
        raise ValueError("Отсутствует обязательное поле или неизвестное направление")
    amount = Decimal(str(row["amount"]).replace(" ", "").replace(",", "."))
    if not amount.is_finite() or amount <= 0 or amount > Decimal("1000000000000"):
        raise ValueError("Сумма вне диапазона")
    cents = int(amount.quantize(Decimal("0.01")) * 100)
    if cents <= 0:
        raise ValueError("Сумма меньше копейки")
    issued, due = (cleaned_date(row[field]) for field in ("issued", "due"))
    settled = cleaned_date(row["settled"]) if row.get("settled") else None
    updated = cleaned_date(row.get("updated") or settled or issued)
    if (due < issued or updated < issued or max(issued, updated) > as_of
            or (settled and (settled < issued or settled > updated))):
        raise ValueError("Нарушена последовательность дат")
    return (values["id"], issued, due, settled, values["kind"], values["branch"],
            values["category"], values["party"], cents, updated, source)


@contextmanager
def connect(path):
    with closing(sqlite3.connect(path, timeout=20)) as db:
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        with db:
            yield db


def load_records(db, job_id, incoming, as_of):
    candidates = {}
    source_stats = {}
    for source_name, rows in incoming:
        stats = {"seen": len(rows), "rejected": 0, "duplicates": 0, "changed": 0, "problems": []}
        source_stats[source_name] = stats
        for position, row in enumerate(rows, start=1):
            try:
                record = normalize(row, source_name, as_of)
            except (ArithmeticError, KeyError, TypeError, ValueError) as error:
                stats["rejected"] += 1
                if len(stats["problems"]) < 10:
                    stats["problems"].append({"row": position, "error": str(error)})
                continue
            previous = candidates.get(record[0])
            if previous is not None:
                stats["duplicates"] += 1
                # Новая версия имеет приоритет. При равной дате выбираем первую запись.
                if record[9] <= previous[9]:
                    continue
            candidates[record[0]] = record

    for record in candidates.values():
        existing = db.execute("SELECT source, updated FROM records WHERE id=?", (record[0],)).fetchone()
        if existing and existing["updated"] == record[9] and existing["source"] != record[10]:
            continue
        source_stats[record[10]]["changed"] += db.execute(UPSERT, record).rowcount

    for source_name, stats in source_stats.items():
        db.execute("INSERT INTO imports VALUES (?,?,?,?,?,?,?)", (
            job_id, source_name, stats["seen"], stats["rejected"],
            stats["duplicates"], stats["changed"], json.dumps(stats["problems"], ensure_ascii=False),
        ))
    return source_stats, len(candidates)


def import_snapshot(root, path, *, include_mongo=True):
    path.parent.mkdir(parents=True, exist_ok=True)
    with connect(path) as db:
        db.execute("PRAGMA journal_mode=WAL")
        db.executescript(SCHEMA)
        job_id = db.execute(
            "INSERT INTO jobs(started,state) VALUES (?,'running')", (utc_now(),)
        ).lastrowid

    as_of = None
    try:
        as_of = date.fromisoformat((root / "as_of.txt").read_text(encoding="utf-8-sig").strip()).isoformat()
        incoming = sources(root, include_mongo)
        with connect(path) as db:
            db.execute("BEGIN IMMEDIATE")
            latest = db.execute("SELECT MAX(as_of) FROM jobs WHERE state='success'").fetchone()[0]
            if latest and as_of < latest:
                raise ValueError(f"Дата снимка {as_of} раньше последней загруженной даты {latest}.")
            stats, valid = load_records(db, job_id, incoming, as_of)
            state = "success" if valid else "failed"
            message = None if valid else "Ни один источник не передал корректных записей."
            db.execute(
                "UPDATE jobs SET finished=?, state=?, as_of=?, message=? WHERE id=?",
                (utc_now(), state, as_of, message, job_id),
            )
            total_records = db.execute("SELECT COUNT(*) FROM records").fetchone()[0]
    except Exception as error:
        with connect(path) as db:
            db.execute(
                "UPDATE jobs SET finished=?, state='failed', as_of=?, message=? WHERE id=?",
                (utc_now(), as_of, f"{type(error).__name__}: {error}"[:800], job_id),
            )
        raise

    totals = {key: sum(stats[name][key] for name in stats)
              for key in ("seen", "rejected", "duplicates", "changed")}
    return {"job": job_id, "state": state, "message": message, "as_of": as_of,
            "warehouse_records": total_records, **totals, "sources": stats}


def build_demo(output):
    """Создать пять небольших источников, дубль и строку с ошибкой."""
    if output.exists():
        if not (output / "as_of.txt").is_file():
            raise ValueError(f"Каталог {output} уже существует. Проверьте его содержимое.")
        return
    with TemporaryDirectory(dir=output.parent) as temp:
        root = Path(temp) / "snapshot"
        root.mkdir()
        common = {"issued": "2025-06-02", "due": "2025-06-09", "settled": "",
                  "updated": "2025-06-02", "branch": "Север", "party": "Демо"}
        records = [
            dict(common, id=f"INV-{index}", kind=kind, amount=amount, category=category)
            for index, (kind, amount, category) in enumerate((
                ("in", "12 000,50", "Продажи"), ("out", "35100", "Аренда"),
                ("in", "97000", "Услуги"), ("in", "15500", "Продажи"),
                ("out", "4500", "Логистика"),
            ), start=1)
        ]
        sale, bank, erp, invoice, document = records
        with (root / "sales.csv").open("w", newline="", encoding="utf-8-sig") as file:
            writer = csv.DictWriter(file, FIELDS, delimiter=";")
            writer.writeheader()
            writer.writerows((sale, sale, dict(sale, id="BAD-ROW", amount="ошибка")))
        (root / "bank.json").write_text(json.dumps([bank], ensure_ascii=False), encoding="utf-8")
        xml = ET.Element("records")
        ET.SubElement(xml, "record", erp)
        ET.ElementTree(xml).write(root / "erp.xml", encoding="utf-8", xml_declaration=True)
        with closing(sqlite3.connect(root / "billing.sqlite")) as db, db:
            columns = ", ".join(f"{name} TEXT" for name in FIELDS)
            marks = ", ".join("?" for _ in FIELDS)
            db.execute(f"CREATE TABLE invoices ({columns})")
            db.execute(f"INSERT INTO invoices VALUES ({marks})", [invoice[key] for key in FIELDS])
        with dbm.dumb.open(str(root / "documents"), "n") as db:
            db[document["id"]] = json.dumps(document, ensure_ascii=False).encode("utf-8")
        (root / "as_of.txt").write_text("2025-06-23", encoding="utf-8")
        try:
            root.rename(output)
        except OSError:
            if not (output / "as_of.txt").is_file():
                raise


def main():
    parser = argparse.ArgumentParser(description="Модуль А: импорт финансовых данных в SQLite")
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--demo", action="store_true", help="создать и загрузить тестовый снимок")
    mode.add_argument("--sources", type=Path, help="каталог со снимком данных")
    parser.add_argument("--db", type=Path, default=Path("warehouse-a.sqlite"), help="файл хранилища")
    args = parser.parse_args()
    root = Path("module-a-demo-sources").resolve() if args.demo else args.sources.resolve()
    try:
        if args.demo:
            build_demo(root)
        result = import_snapshot(root, args.db.resolve(), include_mongo=not args.demo)
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return int(result["state"] != "success")
    except Exception as error:
        print(f"Импорт прерван: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
