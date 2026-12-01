"""Модуль Б. Финансовые показатели, фильтры, отчёты и запуск дашборда."""

import json
from collections import defaultdict
from datetime import date, timedelta
from statistics import correlation, mean


def dates_between(first, last):
    return [first + timedelta(days=offset) for offset in range((last-first).days + 1)]


def latest(db, branch="", start="", end=""):
    publication = db.execute("SELECT * FROM publications ORDER BY id DESC LIMIT 1").fetchone()
    if not publication:
        return None
    bounds = db.execute("SELECT MIN(issued) FROM records").fetchone()
    first, as_of = map(date.fromisoformat, (bounds[0], publication["as_of"]))
    last = date.fromisoformat(end) if end else as_of
    begin = date.fromisoformat(start) if start else max(first, last - timedelta(days=29))
    if not first <= begin <= last <= as_of:
        raise ValueError("Укажите период в пределах доступных данных.")
    if (last - begin).days >= 366:
        raise ValueError("Выберите период не длиннее 366 календарных дней.")
    branches = [row[0] for row in db.execute("SELECT DISTINCT branch FROM records ORDER BY branch")]
    if branch and branch not in branches:
        raise ValueError("Неизвестный филиал.")
    db_rows = db.execute(
        "SELECT * FROM records WHERE issued <= ? AND (? = '' OR branch = ?)",
        (last.isoformat(), branch, branch),
    )
    rows = [dict(row) for row in db_rows]
    metrics = calculate(rows, begin, last)
    forecast_data = json.loads(publication["forecast"])
    forecast = forecast_data["branches"][branch] if branch else forecast_data["total"]
    balance = metrics["balance"] if last == as_of else calculate_balance(db, as_of.isoformat(), branch)
    for row in forecast:
        balance += row["net"]
        row["balance"] = round(balance, 2)
    model = db.execute("SELECT id, report FROM models WHERE id=?", (publication["model_id"],)).fetchone()
    future = {"rows": forecast, "negative_days": sum(row["net"] < 0 for row in forecast),
              "shortfall_days": sum(row["balance"] < 0 for row in forecast),
              "net_total": round(sum(row["net"] for row in forecast), 2)}
    mode = db.execute("SELECT value FROM settings WHERE key='demo'").fetchone()
    return {**metrics, "forecast": future, "model": json.loads(model["report"]), "model_id": model["id"],
            "as_of": as_of.isoformat(), "first_day": first.isoformat(), "branch": branch,
            "branches": branches, "start": begin.isoformat(), "end": last.isoformat(),
            "publication": publication["id"], "demo": bool(mode and mode[0] == "1")}


def calculate_balance(db, as_of, branch):
    # Net cash accumulated from the first source date. An opening balance is outside this fixture.
    amount = db.execute(
        """SELECT COALESCE(SUM(CASE WHEN kind='in' THEN cents ELSE -cents END),0)
           FROM records WHERE settled <= ? AND (? = '' OR branch = ?)""", (as_of, branch, branch),
    ).fetchone()[0]
    return amount / 100


def calculate(rows, begin, end):
    timeline = dates_between(begin, end)
    day_values = {point.isoformat(): [0, 0, 0, 0] for point in timeline}
    totals = [0, 0]
    balance = 0
    open_items = [0, 0]
    overdue = [0, 0]
    issued_amount = [0, 0]
    lateness = [[], []]
    by_category = defaultdict(int)
    start, last = begin.isoformat(), end.isoformat()

    for row in rows:
        side = int(row["kind"] == "out")
        cents = row["cents"]
        paid = row["settled"]
        if start <= row["issued"] <= last:
            issued_amount[side] += cents
        if row["due"] in day_values:
            day_values[row["due"]][side + 2] += cents
        if paid and paid <= last:
            balance += cents if side == 0 else -cents
            if paid in day_values:
                day_values[paid][side] += cents
                totals[side] += cents
                by_category[row["kind"], row["category"]] += cents
                lateness[side].append((date.fromisoformat(paid) - date.fromisoformat(row["due"])).days)
        else:
            open_items[side] += cents
            if row["due"] < last:
                overdue[side] += cents

    history = [{"day": day, "inflow": values[0]/100, "outflow": values[1]/100,
                "net": (values[0]-values[1])/100}
               for day, values in day_values.items()]
    weekday = [[item["net"] for item, point in zip(history, timeline) if point.weekday() == index]
               for index in range(7)]
    payment = [{"count": len(group), "on_time": sum(x <= 0 for x in group)/len(group) if group else None,
                "late_mean": mean(max(x, 0) for x in group) if group else None,
                "distribution": [sum(x <= 0 for x in group), sum(1 <= x <= 3 for x in group),
                                 sum(4 <= x <= 7 for x in group), sum(x > 7 for x in group)]}
               for group in lateness]
    pairs = list(day_values.values())
    signals = []
    for side in range(2):
        x, y = zip(*[(values[side+2], values[side]) for values in pairs])
        signals.append(correlation(x, y) if len(set(x)) > 1 and len(set(y)) > 1 else None)
    return {
        "inflow": totals[0]/100, "outflow": totals[1]/100, "net": (totals[0]-totals[1])/100,
        "balance": balance/100, "receivable": open_items[0]/100, "payable": open_items[1]/100,
        "working_capital": (open_items[0]-open_items[1])/100,
        "overdue_in": overdue[0]/100, "overdue_out": overdue[1]/100,
        "turnover_days": [open_items[i]*len(timeline)/issued_amount[i] if issued_amount[i] else None
                          for i in range(2)],
        "history": history, "weekday": [mean(group) if group else None for group in weekday],
        "payment": payment, "association": signals,
        "categories": [{"kind": kind, "category": category, "rub": value/100}
                       for (kind, category), value in sorted(by_category.items(), key=lambda item: -item[1])],
    }


def monitor(db):
    jobs = [dict(row) for row in db.execute("SELECT * FROM jobs ORDER BY id DESC LIMIT 30")]
    for job in jobs:
        job["sources"] = [dict(source) for source in db.execute(
            """SELECT source, seen, rejected, duplicates, changed, problems FROM imports
               WHERE job_id=? ORDER BY source""", (job["id"],))]
        for source in job["sources"]:
            source["problems"] = json.loads(source["problems"])
    publication = db.execute("SELECT id, as_of, model_id, drift FROM publications ORDER BY id DESC LIMIT 1").fetchone()
    published = dict(publication) if publication else None
    if published:
        published["drift"] = json.loads(published["drift"])
    models = [dict(row) for row in db.execute(
        "SELECT id, created, as_of, algorithm FROM models ORDER BY id DESC LIMIT 10")]
    return {"jobs": jobs, "published": published, "models": models}


def main():
    import argparse

    from app import main as run_application

    parser = argparse.ArgumentParser(description="Финансовый дашборд")
    parser.add_argument("--current", action="store_true", help="показать уже загруженные данные")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--interval", type=int, default=60, help="интервал загрузки в секундах, 0 отключает расписание")
    args = parser.parse_args()
    command = "serve" if args.current else "demo"
    run_application([command, "--port", str(args.port), "--interval", str(args.interval)])


if __name__ == "__main__":
    main()
