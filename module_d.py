"""Модуль Д. Сформировать HTML-отчёт для защиты по последней публикации."""

import argparse
from html import escape
from pathlib import Path

from module_b import latest, monitor
from storage import ROOT, connect, init_db


def money(value):
    return f"{value:,.0f}".replace(",", " ") + " ₽"


def percent(value):
    return f"{value:.1%}".replace(".", ",") if value is not None else "—"


def html_table(headers, rows):
    headings = "".join(f'<th scope="col">{escape(str(value))}</th>' for value in headers)
    body = "".join(
        "<tr>" + "".join(f"<td>{escape(str(value))}</td>" for value in row) + "</tr>"
        for row in rows
    )
    return f"<table><thead><tr>{headings}</tr></thead><tbody>{body}</tbody></table>"


def html_report(snapshot, status):
    published = status["published"]
    drift = published["drift"]
    model = snapshot["model"]
    metrics = [
        ("Поступления", money(snapshot["inflow"])),
        ("Выплаты", money(snapshot["outflow"])),
        ("Чистый поток", money(snapshot["net"])),
        ("К получению", money(snapshot["receivable"])),
        ("К оплате", money(snapshot["payable"])),
        ("Прогноз чистого потока на 14 дней", money(snapshot["forecast"]["net_total"])),
    ]
    job = next((entry for entry in status["jobs"] if entry["id"] == published["id"]), None)
    imports = [(source["source"], source["seen"], source["rejected"], source["duplicates"], source["changed"])
               for source in job["sources"]] if job else []
    candidates = [(row["name"], percent(row["wape"]), percent(row["test"]["wape"]), money(row["test"]["mae_net"]))
                  for row in model["candidates"]]
    forecast = [(row["day"], money(row["inflow"]), money(row["outflow"]), money(row["net"]))
                for row in snapshot["forecast"]["rows"]]
    dataset = "Демонстрационные данные" if snapshot["demo"] else "Загруженные данные"
    imports_view = (html_table(("Источник", "Строки", "Отклонено", "Дубли", "Изменено"), imports)
                    if imports else "<p>Запись об этой загрузке вне последних 30 запусков.</p>")
    return f"""<!doctype html>
<html lang="ru"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width">
<title>Денежные потоки — отчёт для защиты</title><style>
body {{ margin: 32px auto; padding: 0 16px; max-width: 860px; color: #19343e;
        background: #f5f2ea; font: 16px/1.5 system-ui, sans-serif; }}
table {{ border-collapse: collapse; width: 100%; background: #fffdf8; }}
th, td {{ text-align: left; padding: 6px 10px; border-bottom: 1px solid #d5d9d0; }}
th {{ background: #dce8df; }}
h2 {{ margin-top: 1.6em; }}
.table {{ overflow: auto; }}
</style></head>
<body><main>
<h1>Денежные потоки</h1>
<p>{dataset}. Снимок на {escape(snapshot["as_of"])}. Все филиалы.</p>
<h2>А. Загрузка данных</h2>
<div class="table">{imports_view}</div>
<h2>Б. Финансовые показатели</h2>
<p>Период с {escape(snapshot["start"])} по {escape(snapshot["end"])}.</p>
<div class="table">{html_table(("Показатель", "Сумма"), metrics)}</div>
<h2>В. Прогноз и качество моделей</h2>
<p>Модель {escape(model["algorithm"])}. Тест с {escape(model["test_start"])} по {escape(model["test_end"])}.</p>
<div class="table">{html_table(("Модель", "WAPE отбора", "WAPE теста", "MAE чистого потока"), candidates)}</div>
<p>MAE измеряется за день по филиалу. Сложите прогнозные поступления и выплаты по дням, чтобы оценить будущую нагрузку.</p>
<div class="table">{html_table(("Дата", "Поступления", "Выплаты", "Чистый поток"), forecast)}</div>
<h2>Г. Обновления</h2>
<p>Публикация № {published["id"]}, модель № {published["model_id"]}. {escape(drift["reason"])}.</p>
<div class="table">{html_table(("Показатель", "Значение"), [
    ("Дрейф", "Обнаружен" if drift["detected"] else "Не обнаружен"),
    ("Изменение среднего притока", percent(drift["inflow_change"])),
    ("Изменение среднего оттока", percent(drift["outflow_change"])),
    ("Порог", percent(drift["threshold"])),
])}</div>
<h2>Д. Сценарий показа</h2>
<ol><li>Покажите загрузку пяти источников и повторный импорт.</li>
<li>Выберите филиал в дашборде и откройте прогноз по дням.</li>
<li>Загрузите сценарий дрейфа, затем покажите новую публикацию и версию модели.</li></ol>
</main></body></html>
"""


def main():
    parser = argparse.ArgumentParser(description="Сохранить отчёт для защиты")
    parser.add_argument("--output", type=Path, default=ROOT / "defense-report.html", help="файл отчёта")
    args = parser.parse_args()
    init_db()
    with connect() as db:
        db.execute("BEGIN")
        snapshot, status = latest(db), monitor(db)
    if not snapshot:
        parser.exit(1, "Данных пока нет. Сначала запустите python module_v.py.\n")
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(html_report(snapshot, status), encoding="utf-8")
    print(args.output.resolve())


if __name__ == "__main__":
    main()
