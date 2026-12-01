"""Local dashboard, report endpoints and scheduled jobs."""

import argparse
import csv
import io
import json
import logging
import os
import secrets
from pathlib import Path

from flask import Flask, Response, abort, jsonify, render_template, request, session

import module_b as analytics
from demo import demo_sources
from module_g import Jobs, pipeline, start_schedule
from storage import connect, init_db


def create_app(operator_password, interval=60, demo_enabled=False):
    app = Flask(__name__)
    app.secret_key = os.environ.get("FINANCE_SESSION_KEY") or secrets.token_hex(32)
    app.config.update(SESSION_COOKIE_HTTPONLY=True, SESSION_COOKIE_SAMESITE="Strict",
                      MAX_CONTENT_LENGTH=16 * 1024)
    jobs = Jobs()

    def filters():
        return {key: request.args.get(key, "") for key in ("branch", "start", "end")}

    def dashboard():
        with connect() as db:
            db.execute("BEGIN")
            return analytics.latest(db, **filters())

    def protect():
        if not session.get("operator"):
            abort(403)

    def protect_write():
        protect()
        token = request.headers.get("X-Session-Token", "")
        if not secrets.compare_digest(token.encode(), session.get("token", "missing").encode()):
            abort(403)

    @app.after_request
    def headers(response):
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'"
        )
        if request.path.startswith("/api/"):
            response.headers["Cache-Control"] = "no-store"
        return response

    @app.get("/")
    def home():
        return render_template("index.html", interval=interval, demo_enabled=demo_enabled)

    @app.get("/api/dashboard")
    def get_dashboard():
        try:
            return jsonify(data=dashboard(), operator=bool(session.get("operator")),
                           login_enabled=bool(operator_password), token=session.get("token"))
        except ValueError as error:
            return jsonify(error=str(error)), 400

    @app.post("/api/login")
    def login():
        # A local viewer may open the dashboard. Operator actions require the configured password.
        incoming = request.get_json(silent=True) or {}
        supplied = incoming.get("password", "") if isinstance(incoming, dict) else ""
        if (not operator_password or not isinstance(supplied, str)
                or not secrets.compare_digest(supplied.encode(), operator_password.encode())):
            return jsonify(error="Проверьте пароль оператора."), 403
        session.clear()
        session.update(operator=True, token=secrets.token_urlsafe(24))
        return jsonify(ok=True)

    @app.post("/api/logout")
    def logout():
        protect_write()
        session.clear()
        return jsonify(ok=True)

    @app.get("/api/monitor")
    def get_monitor():
        protect()
        with connect() as db:
            db.execute("BEGIN")
            return jsonify(analytics.monitor(db))

    @app.post("/api/jobs/<action>")
    def start_job(action):
        protect_write()
        if action not in ("update", "train", "shift") or (action == "shift" and not demo_enabled):
            abort(404)
        if not jobs.start(f"оператор: {action}", force=action == "train",
                          scenario="shift" if action == "shift" else None):
            return jsonify(error="Обновление уже выполняется."), 409
        return jsonify(ok=True), 202

    @app.get("/api/report/<kind>.csv")
    def report(kind):
        if kind not in ("history", "forecast"):
            abort(404)
        try:
            data = dashboard()
        except ValueError as error:
            return jsonify(error=str(error)), 400
        if not data:
            abort(404)
        entries = data["forecast"]["rows"] if kind == "forecast" else data["history"]
        keys = ["day", "inflow", "outflow", "net"]
        header = ["Дата", "Поступления, ₽", "Выплаты, ₽", "Чистый поток, ₽"]
        if kind == "forecast":
            keys.extend(("low", "high", "balance"))
            header.extend(("Нижняя оценка потока, ₽", "Верхняя оценка потока, ₽",
                           "Накопленный поток, ₽"))
        output = io.StringIO(newline="")
        writer = csv.writer(output, delimiter=";")
        writer.writerow(header)
        for item in entries:
            writer.writerow([item[key] if key == "day" else f'{item[key]:.2f}'.replace(".", ",") for key in keys])
        return Response("\ufeff" + output.getvalue(), mimetype="text/csv",
                        headers={"Content-Disposition": f'attachment; filename="{kind}.csv"'})

    start_schedule(jobs, interval)
    return app


def main(argv=None):
    parser = argparse.ArgumentParser(description="Денежные потоки: демонстрация и локальный сервер")
    parser.add_argument("command", choices=("demo", "serve", "update", "seed"))
    parser.add_argument("--sources", type=Path, help="каталог источников для update")
    parser.add_argument("--scenario", choices=("base", "shift"), default="base")
    parser.add_argument("--force", action="store_true", help="переобучение в режиме update")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--interval", type=int, default=60, help="секунды между запусками, 0 отключает расписание")
    args = parser.parse_args(argv)
    if args.interval < 0:
        parser.error("--interval должен быть неотрицательным")
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    init_db()
    if args.command == "seed":
        print(demo_sources(args.scenario))
        return
    if args.command == "update":
        print(json.dumps(pipeline(args.sources, force=args.force), ensure_ascii=False))
        return
    if args.command == "demo":
        with connect() as db:
            existing = db.execute("SELECT 1 FROM publications LIMIT 1").fetchone()
            mode = db.execute("SELECT value FROM settings WHERE key='demo'").fetchone()
        if existing and (not mode or mode[0] != "1"):
            parser.error("Для демонстрации задайте отдельный FINANCE_HOME.")
        if not existing:
            print("Загрузка данных и обучение моделей…", flush=True)
            print(json.dumps(pipeline(demo_sources("base")), ensure_ascii=False))
    password = os.environ.get("FINANCE_OPERATOR_PASSWORD")
    if args.command == "demo" and not password:
        password = "operator-demo"
    create_app(password, args.interval, args.command == "demo").run(
        host="127.0.0.1", port=args.port, use_reloader=False, threaded=True,
    )


if __name__ == "__main__":
    main()
