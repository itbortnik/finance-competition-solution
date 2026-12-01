"""Reproducible invoices and source snapshots for the offline demonstration."""

import csv
import dbm.dumb
import json
import random
import sqlite3
import xml.etree.ElementTree as ET
from contextlib import closing
from datetime import date, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory

from module_a import FIELDS
from storage import ROOT

START = date(2024, 1, 1)
SCENARIOS = {"base": 539, "shift": 581}
BRANCHES = ("Север", "Центр", "Юг")


def build_demo(root: Path, scenario: str) -> date:
    last_day = SCENARIOS[scenario]
    as_of = START + timedelta(days=last_day)
    root.mkdir(parents=True, exist_ok=True)
    rng = random.Random(802)
    rows = []
    for day in range(last_day + 1):
        issued = START + timedelta(days=day)
        for branch_index, branch in enumerate(BRANCHES):
            for kind, base, names in [
                ("in", 91000, ("Розница", "Опт", "Услуги")),
                ("out", 73000, ("Закупки", "Логистика", "Аренда")),
            ]:
                # Calendar, branch mix, a lasting cost shock, and random payment delays.
                weekday_factor = (1.14, 1.0, 0.96, 1.02, 1.25, 0.60, 0.51)[issued.weekday()]
                shift = 1.60 if day >= 548 and kind == "out" else 1.0
                seasonal = 1.12 if issued.day >= 24 else 0.96
                amount = round(base * (1 - 0.17 * branch_index) * weekday_factor * shift * seasonal
                               * rng.uniform(0.82, 1.18), 2)
                due = issued + timedelta(days=rng.choice((4, 7, 7, 10)) if kind == "in" else 5)
                delay = rng.choices((-1, 0, 1, 3, 5, 14), (9, 58, 12, 9, 8, 4))[0]
                settled = due + timedelta(days=delay)
                row = dict(zip(FIELDS, (
                    f"{issued:%Y%m%d}-{branch_index}-{kind}", issued.isoformat(), due.isoformat(),
                    settled.isoformat() if settled <= as_of else "", kind, branch,
                    rng.choice(names), f"{'Клиент' if kind == 'in' else 'Поставщик'} {rng.randrange(1, 21):02d}",
                    f"{amount:.2f}", (settled if settled <= as_of else issued).isoformat(),
                )))
                rows.append(row)

    csv_rows, json_rows, xml_rows, sql_rows, document_rows = (rows[i::5] for i in range(5))
    with (root / "sales.csv").open("w", newline="", encoding="utf-8-sig") as file:
        writer = csv.DictWriter(file, FIELDS, delimiter=";")
        writer.writeheader()
        writer.writerows(csv_rows + csv_rows[:1])
        writer.writerow({**csv_rows[1], "id": "BAD-ROW", "amount": "ошибка"})
    (root / "bank.json").write_text(json.dumps(json_rows, ensure_ascii=False), encoding="utf-8")
    feed = ET.Element("records")
    for row in xml_rows:
        ET.SubElement(feed, "record", row)
    ET.ElementTree(feed).write(root / "erp.xml", encoding="utf-8", xml_declaration=True)
    with closing(sqlite3.connect(root / "billing.sqlite")) as db, db:
        db.execute("DROP TABLE IF EXISTS invoices")
        columns = ", ".join(f"{field} TEXT" for field in FIELDS)
        db.execute(f"CREATE TABLE invoices ({columns})")
        marks = ", ".join("?" for _ in FIELDS)
        db.executemany(f"INSERT INTO invoices VALUES ({marks})",
                       [tuple(row[name] for name in FIELDS) for row in sql_rows])
    with dbm.dumb.open(str(root / "documents"), "n") as db:
        for row in document_rows:
            db[row["id"]] = json.dumps(row, ensure_ascii=False).encode("utf-8")
    (root / "as_of.txt").write_text(as_of.isoformat(), encoding="utf-8")
    (root / "demo.flag").touch()
    return as_of


def demo_sources(scenario: str) -> Path:
    """Return a complete demo snapshot, generating it atomically if needed."""
    target = ROOT / f"demo-{scenario}"
    if not (target / "as_of.txt").is_file():
        with TemporaryDirectory(dir=ROOT) as folder:
            stage = Path(folder) / "snapshot"
            build_demo(stage, scenario)
            try:
                stage.rename(target)
            except OSError:
                if not (target / "as_of.txt").is_file():
                    raise
    return target
