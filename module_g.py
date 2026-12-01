"""Модуль Г. Интеграция, автоматические обновления и публикация прогноза."""

import hashlib
import json
import logging
import pickle
import threading
from datetime import date
from pathlib import Path

from demo import demo_sources
from module_a import load_records, sources, utc_now
from module_v import CashSeries, drift_report, produce_forecast, select_model
from storage import ROOT, connect, pipeline_lock


class Jobs:
    def __init__(self):
        self.lock = threading.Lock()

    def start(self, requested_by, *, force=False, scenario=None):
        if not self.lock.acquire(blocking=False):
            return False

        def run():
            try:
                source = demo_sources(scenario) if scenario else None
                pipeline(source, force=force, requested_by=requested_by)
            except Exception:
                logging.exception("Ошибка запуска %s", requested_by)
            finally:
                self.lock.release()

        threading.Thread(target=run, daemon=True).start()
        return True


def start_schedule(jobs, interval):
    def schedule():
        timer = threading.Event()
        while not timer.wait(interval):
            jobs.start("расписание")

    if interval:
        threading.Thread(target=schedule, daemon=True).start()


def pipeline(root=None, *, force=False, requested_by="cli"):
    with pipeline_lock():
        with connect() as db:
            now = utc_now()
            db.execute("UPDATE jobs SET state='failed',finished=?,message=? WHERE state='running'",
                       (now, "Предыдущий процесс прерван",))
            job_id = db.execute("INSERT INTO jobs(started,state,requested_by) VALUES (?,'running',?)",
                                (now, requested_by)).lastrowid
            active = db.execute("SELECT value FROM settings WHERE key='source_root'").fetchone()
        try:
            source_root = root or (Path(active["value"]) if active else ROOT / "sources")
            result = execute(job_id, source_root.resolve(), force)
        except Exception as error:
            with connect() as db:
                db.execute("UPDATE jobs SET state='failed',finished=?,message=? WHERE id=?",
                           (utc_now(), f"{type(error).__name__}: {error}"[:800], job_id))
            raise
        return result


def execute(job_id, root, force):
    as_of = date.fromisoformat((root / "as_of.txt").read_text(encoding="utf-8-sig").strip()).isoformat()
    incoming = sources(root, include_mongo=not (root / "demo.flag").is_file())
    with connect() as db:
        db.execute("BEGIN IMMEDIATE")
        previous = db.execute("SELECT * FROM publications ORDER BY id DESC LIMIT 1").fetchone()
        if previous and as_of < previous["as_of"]:
            raise ValueError(f"Дата снимка {as_of} раньше опубликованной {previous['as_of']}.")
        per_source, valid = load_records(db, job_id, incoming, as_of)
        if not valid:
            raise ValueError("Ни один источник не передал корректных записей.")
        stats = {key: sum(item[key] for item in per_source.values())
                 for key in ("seen", "rejected", "duplicates", "changed")}
        rows = [dict(row) for row in db.execute("SELECT * FROM records ORDER BY id")]
        series = CashSeries(rows, as_of)
        drift = drift_report(series)
        signature = hashlib.sha256(json.dumps([as_of, rows], ensure_ascii=False).encode()).hexdigest()
        trained = (db.execute("SELECT * FROM models WHERE id=?", (previous["model_id"],)).fetchone()
                   if previous else None)
        artifact = pickle.loads(trained["artifact"]) if trained else None  # own local warehouse
        updated = previous is None or as_of != previous["as_of"] or stats["changed"] > 0
        if force:
            reason = "Запрос оператора"
        elif not trained:
            reason = "Первое обучение"
        elif artifact["branches"] != series.branches:
            reason = "Изменился состав филиалов"
        elif updated and drift["detected"]:
            reason = "Обнаружен дрейф"
        elif updated and as_of == previous["as_of"]:
            reason = "Поступили исправления данных"
        elif updated and (date.fromisoformat(as_of) - date.fromisoformat(trained["as_of"])).days >= 28:
            reason = "Плановое переобучение"
        else:
            reason = None

        if reason:
            artifact, report = select_model(series)
            model_id = db.execute(
                """INSERT INTO models(created,as_of,algorithm,training_signature,report,artifact)
                   VALUES (?,?,?,?,?,?)""",
                (utc_now(), as_of, report["algorithm"], signature,
                 json.dumps(report, ensure_ascii=False), pickle.dumps(artifact)),
            ).lastrowid
        else:
            model_id = trained["id"]
        if updated or reason:
            forecast = produce_forecast(series, artifact)
            db.execute("INSERT INTO publications VALUES (?,?,?,?,?)",
                       (job_id, as_of, model_id, json.dumps(forecast, ensure_ascii=False),
                        json.dumps({**drift, "reason": reason or "Прогноз пересчитан"}, ensure_ascii=False)))
        message = reason or ("Прогноз пересчитан" if updated else "Источники не изменились")
        db.executemany("INSERT OR REPLACE INTO settings VALUES (?,?)",
                       [("source_root", str(root)), ("demo", str(int((root / "demo.flag").is_file())))])
        db.execute("UPDATE jobs SET state='success',finished=?,message=? WHERE id=?",
                   (utc_now(), message, job_id))
        return {**stats, "job": job_id, "model": model_id, "as_of": as_of, "message": message,
                "drift": drift}


if __name__ == "__main__":
    from app import main

    main()
