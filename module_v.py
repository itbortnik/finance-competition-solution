"""Модуль В. Обучение, сравнение моделей и прогноз потоков на 14 дней."""

from datetime import date, timedelta

import numpy as np
from sklearn.ensemble import RandomForestRegressor
from sklearn.linear_model import Ridge
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler

HORIZON = 14
MIN_DAYS = 150
FEATURE_GROUPS = {"История платежей": slice(0, 10), "Известные счета": slice(10, 12),
                  "Календарь": slice(12, 15), "Горизонт и время": slice(15, 17),
                  "Филиал": slice(17, None)}
NAMES = {"seasonal": "Сезонный ориентир", "ridge": "Ridge", "forest": "Случайный лес"}
INTERPRETABILITY = {"seasonal": 1.0, "ridge": .9, "forest": .6}
GRID = {"seasonal": (None,), "ridge": (4, 24, 96), "forest": (7, 11)}


class CashSeries:
    def __init__(self, rows, as_of):
        if not rows:
            raise ValueError("В хранилище нет корректных счетов.")
        self.first = date.fromisoformat(min(row["issued"] for row in rows))
        self.as_of = date.fromisoformat(as_of)
        self.days = (self.as_of - self.first).days + 1
        if not MIN_DAYS <= self.days <= 3650:
            raise ValueError(f"Для обучения нужно от {MIN_DAYS} до 3650 календарных дней.")
        self.branches = sorted({row["branch"] for row in rows})
        if len(self.branches) > 30:
            raise ValueError("Демонстрационная конфигурация поддерживает до 30 филиалов.")
        branch_index = {name: index for index, name in enumerate(self.branches)}
        self.actual = np.zeros((self.days, len(self.branches), 2))
        self.issued = [[] for _ in range(self.days)]
        for row in rows:
            branch = branch_index[row["branch"]]
            side = int(row["kind"] == "out")
            value = row["cents"] / 100000  # thousands of RUB
            issue = (date.fromisoformat(row["issued"]) - self.first).days
            due = (date.fromisoformat(row["due"]) - self.first).days
            self.issued[issue].append((due, branch, side, value))
            if row["settled"]:
                paid = (date.fromisoformat(row["settled"]) - self.first).days
                if 0 <= paid < self.days:
                    self.actual[paid, branch, side] += value

    def features(self, targets_available):
        known_due = np.zeros((self.days + HORIZON, len(self.branches), 2))
        identity = np.eye(len(self.branches))
        inputs, labels, indices = [], [], []
        for origin, issues in enumerate(self.issued):
            for due, branch, side, value in issues:
                if due < len(known_due):
                    known_due[due, branch, side] += value
            if origin < 28 or (not targets_available and origin != self.days - 1):
                continue
            recent = self.actual[origin-27:origin+1]
            stats = np.concatenate((recent[-1], recent[-7], recent[-7:].mean(0),
                                    recent.mean(0)), axis=1)
            for step in range(1, HORIZON + 1):
                target = origin + step
                if targets_available and target >= self.days:
                    break
                point = self.first + timedelta(days=target)
                weekly = recent[(step - 1) % 7::7].mean(0)
                angle = point.weekday() * 2 * np.pi / 7
                calendar = np.tile([np.sin(angle), np.cos(angle), point.day / 31,
                                    step / HORIZON, origin / 365], (len(self.branches), 1))
                inputs.extend(np.column_stack((weekly, stats, known_due[target], calendar, identity)))
                indices.extend((origin, target, step, branch) for branch in range(len(self.branches)))
                if targets_available:
                    labels.extend(self.actual[target])
        return np.asarray(inputs), np.asarray(labels), np.asarray(indices)


def new_model(key, setting):
    if key == "ridge":
        return make_pipeline(StandardScaler(), Ridge(alpha=setting))
    if key == "forest":
        return RandomForestRegressor(n_estimators=28, max_depth=setting, min_samples_leaf=10,
                                     random_state=802, n_jobs=2)
    return None


def fit(key, setting, x, y):
    model = new_model(key, setting)
    return model.fit(x, y) if model is not None else None


def predict(model, x):
    predictions = model.predict(x) if model is not None else x[:, :2]
    return np.maximum(predictions, 0)


def measures(y, predicted):
    error = np.abs(y - predicted)
    net_error = np.abs((y[:, 0] - y[:, 1]) - (predicted[:, 0] - predicted[:, 1]))
    return {"wape": float(error.sum() / max(np.abs(y).sum(), 1e-9)),
            "mae_net": float(net_error.mean() * 1000),
            "rmse_net": float(np.sqrt(np.mean(net_error ** 2)) * 1000)}


def select_model(series):
    x, y, indices = series.features(True)
    origins, targets, _, branches = indices.T
    test_start = series.days - 42
    test = origins >= test_start
    final_train = targets <= test_start
    folds = []
    for boundary in (test_start - 56, test_start - 28):
        train = targets <= boundary
        validation = (origins >= boundary) & (targets <= boundary + 28)
        noise = x[validation].copy()
        rng = np.random.default_rng(boundary + 802)
        noise[:, :12] *= rng.normal(1, .10, size=noise[:, :12].shape)
        folds.append((train, validation, noise))

    evaluation = []
    for key, settings in GRID.items():
        tuned = []
        for setting in settings:
            clean, noisy = [], []
            for train, validation, perturbed in folds:
                model = fit(key, setting, x[train], y[train])
                clean.append(measures(y[validation], predict(model, x[validation]))["wape"])
                noisy.append(measures(y[validation], predict(model, perturbed))["wape"])
            wape, stability, worst = float(np.mean(clean)), float(np.mean(noisy)), max(clean)
            tuned.append({"key": key, "name": NAMES[key], "setting": setting, "wape": wape,
                          "noise_wape": stability, "fold_max_wape": worst,
                          "interpretability": INTERPRETABILITY[key],
                          "score": .72*wape + .12*stability + .12*worst
                          + .04*(1 - INTERPRETABILITY[key])})
        selected = min(tuned, key=lambda row: row["score"])
        evaluation.append(selected)
    evaluation.sort(key=lambda row: row["score"])
    winner = evaluation[0]["key"]
    for candidate in evaluation:
        model = fit(candidate["key"], candidate["setting"], x[final_train], y[final_train])
        candidate["test"] = measures(y[test], predict(model, x[test]))
        if candidate["key"] == winner:
            checked_model = model

    sample = x[test].copy()
    checked = predict(checked_model, sample)
    clean_error = measures(y[test], checked)["wape"]
    effects = []
    rng = np.random.default_rng(16)
    for name, columns in FEATURE_GROUPS.items():
        permuted = sample.copy()
        permuted[:, columns] = permuted[rng.permutation(len(permuted)), columns]
        effect = measures(y[test], predict(checked_model, permuted))["wape"] - clean_error
        effects.append({"group": name, "wape_increase": float(effect)})
    effects.sort(key=lambda row: row["wape_increase"], reverse=True)

    residuals = (y[test, 0] - y[test, 1]) - (checked[:, 0] - checked[:, 1])
    all_dates = indices[test]
    bands = {}
    for index, name in enumerate(series.branches):
        bands[name] = quantiles(residuals[branches[test] == index])
    aggregates = {}
    for item, residual in zip(all_dates, residuals):
        point = (int(item[0]), int(item[2]))
        aggregates[point] = aggregates.get(point, 0) + residual
    bands["total"] = quantiles(list(aggregates.values()))

    report = {"algorithm": NAMES[winner], "candidates": evaluation, "importance": effects,
              "test_start": (series.first + timedelta(days=test_start + 1)).isoformat(),
              "test_end": series.as_of.isoformat(), "sample_count": int(test.sum()),
              "horizon": HORIZON}
    return {"model": fit(winner, evaluation[0]["setting"], x, y),
            "branches": series.branches, "bands": bands}, report


def quantiles(residuals):
    lower, upper = np.quantile(residuals, [.10, .90])
    return min(0, float(lower)), max(0, float(upper))


def produce_forecast(series, artifact):
    x, _, indices = series.features(False)
    predictions = predict(artifact["model"], x)
    output = {"branches": {name: [] for name in series.branches}, "total": []}
    for step in range(1, HORIZON + 1):
        point = (series.as_of + timedelta(days=step)).isoformat()
        frame = predictions[indices[:, 2] == step]
        for values, name in zip(frame, series.branches):
            output["branches"][name].append(forecast_row(point, values, artifact["bands"][name]))
        output["total"].append(forecast_row(point, frame.sum(0), artifact["bands"]["total"]))
    return output


def forecast_row(day, values, interval):
    inflow, outflow = values
    net = inflow - outflow
    low, high = interval
    return {"day": day, "inflow": round(inflow * 1000, 2), "outflow": round(outflow * 1000, 2),
            "net": round(net * 1000, 2), "low": round((net + low) * 1000, 2),
            "high": round((net + high) * 1000, 2)}


def drift_report(series):
    actual = series.actual.sum(axis=1)
    old = actual[-84:-28].mean(axis=0)
    new = actual[-28:].mean(axis=0)
    threshold = .20
    change = [float((current - reference) / reference) if reference else None if current else 0.0
              for current, reference in zip(new, old)]
    return {"inflow_change": change[0], "outflow_change": change[1],
            "threshold": threshold,
            "detected": any(value is None or abs(value) >= threshold for value in change),
            "recent_days": 28, "reference_days": 56}


def main():
    import argparse
    import json
    from pathlib import Path

    from demo import demo_sources
    from module_b import latest
    from module_g import pipeline
    from storage import connect, init_db

    parser = argparse.ArgumentParser(description="Обучить модель и вывести прогноз в JSON")
    inputs = parser.add_mutually_exclusive_group()
    inputs.add_argument("--sources", type=Path, help="каталог со снимком входных данных")
    inputs.add_argument("--scenario", choices=("base", "shift"), help="синтетический снимок")
    parser.add_argument("--current", action="store_true", help="выдать последний прогноз из хранилища")
    parser.add_argument("--branch", default="", help="филиал, по умолчанию вся компания")
    parser.add_argument("--output", type=Path, help="файл для JSON-отчёта")
    args = parser.parse_args()
    if args.current and (args.sources or args.scenario):
        parser.error("--current применяется без --sources и --scenario")
    init_db()
    try:
        if not args.current:
            source = args.sources or demo_sources(args.scenario or "base")
            pipeline(source, force=True, requested_by="модуль В")
        with connect() as db:
            db.execute("BEGIN")
            snapshot = latest(db, branch=args.branch)
        if not snapshot:
            parser.exit(1, "Прогноз пока не опубликован. Запустите модуль без --current.\n")
        report = {key: snapshot[key] for key in ("as_of", "branch", "model_id", "model", "forecast")}
        content = json.dumps(report, ensure_ascii=False, indent=2)
        if args.output:
            args.output.parent.mkdir(parents=True, exist_ok=True)
            args.output.write_text(content + "\n", encoding="utf-8")
            print(args.output.resolve())
        else:
            print(content)
    except (OSError, ValueError) as error:
        parser.exit(1, str(error) + "\n")


if __name__ == "__main__":
    main()
