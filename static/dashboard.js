"use strict";

const element = id => document.getElementById(id);
const make = (tag, value) => {
  const node = document.createElement(tag);
  if (value !== undefined) node.textContent = value;
  return node;
};
const number = new Intl.NumberFormat("ru-RU", {maximumFractionDigits: 1});
const percent = new Intl.NumberFormat("ru-RU", {style: "percent", maximumFractionDigits: 1});
const format = value => value == null ? "—" : number.format(value);
const share = value => value == null ? "—" : percent.format(value);
const day = value => value.split("-").reverse().join(".");
const shortDay = value => day(value).slice(0, 5);
const money = value => {
  const size = Math.abs(value);
  if (size >= 1000000) return format(value / 1000000) + " млн ₽";
  if (size >= 1000) return format(value / 1000) + " тыс. ₽";
  return format(value) + " ₽";
};
const groups = ["Поступления", "Выплаты"];
const colors = {inflow: "#2b7663", outflow: "#a64e3c", net: "#2e5e9d"};
const interval = Number(document.body.dataset.interval);
const state = {query: {}, modelKey: "", token: null, request: 0, monitorKey: "", forecast: null};

async function api(url, options) {
  const response = await fetch(url, options);
  const isJson = response.headers.get("content-type")?.includes("application/json");
  const content = isJson ? await response.json() : {};
  if (!response.ok) throw new Error(content.error || "Запрос не выполнен (" + response.status + ").");
  return content;
}

function message(value) {
  element("message").textContent = value;
  element("message").hidden = !value;
}

function factList(root, rows) {
  root.replaceChildren(...rows.map(([name, value]) => {
    const item = make("div");
    item.append(make("dt", name), make("dd", value));
    return item;
  }));
}

function kpis(root, rows) {
  root.replaceChildren(...rows.map(([label, amount, emphasis]) => {
    const node = make("div");
    node.className = "metric";
    const value = make("strong", amount);
    if (emphasis) value.classList.add("negative");
    node.append(make("span", label), value);
    return node;
  }));
}

function table(root, columns, rows, highlight = -1) {
  const result = make("table");
  const headRow = make("tr");
  columns.forEach(column => {
    const header = make("th", column);
    header.scope = "col";
    headRow.append(header);
  });
  result.append(make("thead"));
  result.tHead.append(headRow);
  const body = make("tbody");
  rows.forEach((items, i) => {
    const row = make("tr");
    if (i === highlight) row.className = "chosen";
    items.forEach(item => row.append(make("td", item)));
    body.append(row);
  });
  if (!rows.length) {
    const row = make("tr");
    const cell = make("td", "За указанный период нет операций.");
    cell.colSpan = columns.length;
    row.append(cell);
    body.append(row);
  }
  result.append(body);
  root.replaceChildren(result);
}

class Trend {
  constructor(canvas, detail, keys, bands = false) {
    this.canvas = canvas;
    this.detail = detail;
    this.keys = keys;
    this.bands = bands;
    this.rows = [];
    this.index = 0;
    this.bounds = [0, 1];
    new ResizeObserver(() => this.draw()).observe(canvas);
    canvas.addEventListener("pointermove", e => {
      const [left, width] = this.bounds;
      const x = e.clientX - canvas.getBoundingClientRect().left;
      this.select(Math.round((x - left) / width * (this.rows.length - 1)));
    });
    canvas.addEventListener("keydown", e => {
      if (e.key === "ArrowLeft" || e.key === "ArrowRight") {
        e.preventDefault();
        this.select(this.index + (e.key === "ArrowRight" ? 1 : -1));
      }
    });
  }

  set(rows) {
    this.rows = rows;
    this.index = rows.length - 1;
    this.draw();
  }

  select(index) {
    const bounded = Math.max(0, Math.min(this.rows.length - 1, index));
    if (bounded !== this.index) {
      this.index = bounded;
      this.draw();
    }
  }

  draw() {
    if (!this.rows.length || !this.canvas.clientWidth) return;
    const width = this.canvas.clientWidth;
    const height = this.canvas.clientHeight;
    const scale = window.devicePixelRatio || 1;
    this.canvas.width = Math.round(width * scale);
    this.canvas.height = Math.round(height * scale);
    const ctx = this.canvas.getContext("2d");
    ctx.scale(scale, scale);
    const left = 78, top = 14, plotW = width - left - 12, plotH = height - top - 30;
    this.bounds = [left, plotW];
    const columns = this.bands ? ["net", "low", "high"] : this.keys;
    const values = this.rows.flatMap(row => columns.map(key => row[key]));
    const rawMin = Math.min(0, ...values), rawMax = Math.max(0, ...values);
    const span = rawMax - rawMin || 1;
    const step = 10 ** Math.floor(Math.log10(span / 3));
    const low = Math.floor(rawMin / step) * step;
    const high = Math.ceil((rawMax || 1) / step) * step;
    const x = index => left + index / Math.max(this.rows.length - 1, 1) * plotW;
    const y = value => top + (high - value) / (high - low) * plotH;
    ctx.font = "11px Segoe UI, sans-serif";
    ctx.textBaseline = "middle";
    ctx.textAlign = "right";
    for (let tick = 0; tick <= 4; tick++) {
      const value = low + (high - low) * tick / 4;
      const lineY = y(value);
      ctx.strokeStyle = "#deddd3";
      ctx.beginPath(); ctx.moveTo(left, lineY); ctx.lineTo(width - 12, lineY); ctx.stroke();
      ctx.fillStyle = "#4b6067";
      ctx.fillText(money(value), left - 7, lineY);
    }
    if (rawMin < 0 && rawMax > 0) {
      ctx.strokeStyle = "#9aa9aa";
      ctx.beginPath(); ctx.moveTo(left, y(0)); ctx.lineTo(width - 12, y(0)); ctx.stroke();
    }
    if (this.bands) {
      ctx.beginPath();
      this.rows.forEach((row, i) => i ? ctx.lineTo(x(i), y(row.high)) : ctx.moveTo(x(i), y(row.high)));
      for (let i = this.rows.length - 1; i >= 0; i--) ctx.lineTo(x(i), y(this.rows[i].low));
      ctx.closePath();
      ctx.fillStyle = "#d6e5f7";
      ctx.fill();
    }
    this.keys.forEach(key => {
      ctx.strokeStyle = colors[key];
      ctx.lineWidth = 2;
      ctx.beginPath();
      this.rows.forEach((row, i) => i ? ctx.lineTo(x(i), y(row[key])) : ctx.moveTo(x(i), y(row[key])));
      ctx.stroke();
    });
    const labelCount = Math.min(this.rows.length, width < 430 ? 3 : 6);
    for (let i = 0; i < labelCount; i++) {
      const index = Math.round(i / Math.max(labelCount - 1, 1) * (this.rows.length - 1));
      ctx.textAlign = i === 0 ? "left" : i === labelCount - 1 ? "right" : "center";
      ctx.fillStyle = "#4b6067";
      ctx.fillText(shortDay(this.rows[index].day), x(index), height - 10);
    }
    const selected = this.rows[this.index];
    ctx.strokeStyle = "#698289";
    ctx.lineWidth = 1;
    ctx.beginPath(); ctx.moveTo(x(this.index), top); ctx.lineTo(x(this.index), top + plotH); ctx.stroke();
    this.keys.forEach(key => {
      ctx.fillStyle = colors[key];
      ctx.beginPath(); ctx.arc(x(this.index), y(selected[key]), 3.5, 0, 2 * Math.PI); ctx.fill();
    });
    this.detail.textContent = this.bands
      ? day(selected.day) + " · " + money(selected.net) + " · диапазон " + money(selected.low) + " … " + money(selected.high)
      : day(selected.day) + " · поступления " + money(selected.inflow) + " · выплаты " + money(selected.outflow) + " · чистый поток " + money(selected.net);
  }
}

const history = new Trend(element("history-chart"), element("history-detail"), ["inflow", "outflow", "net"]);
const forecast = new Trend(element("forecast-chart"), element("forecast-detail"), ["net"], true);

function renderDashboard(d) {
  element("demo-label").hidden = !d.demo;
  element("snapshot").textContent = "Данные на " + day(d.as_of);
  const select = element("branch");
  select.replaceChildren(new Option("Все филиалы", ""));
  d.branches.forEach(branch => select.add(new Option(branch, branch)));
  select.value = d.branch;
  for (const id of ["start", "end"]) {
    element(id).min = d.first_day;
    element(id).max = d.as_of;
    element(id).value = d[id];
  }
  const query = new URLSearchParams({branch: d.branch, start: d.start, end: d.end});
  element("export-history").href = "/api/report/history.csv?" + query;
  element("export-forecast").href = "/api/report/forecast.csv?" + query;
  kpis(element("cash-kpis"), [
    ["Поступления", money(d.inflow)], ["Выплаты", money(d.outflow)],
    ["Чистый поток", money(d.net), d.net < 0], ["Накопленный поток", money(d.balance), d.balance < 0],
  ]);
  history.set(d.history);
  element("working-time").textContent = "На " + day(d.end);
  factList(element("working-facts"), [
    ["К получению", money(d.receivable)], ["К оплате", money(d.payable)],
    ["Сальдо открытых счетов", money(d.working_capital)],
    ["Просрочено к получению", money(d.overdue_in)], ["Просрочено к оплате", money(d.overdue_out)],
    ["Дни оборота дебиторской задолженности", format(d.turnover_days[0])],
    ["Дни оборота кредиторской задолженности", format(d.turnover_days[1])],
  ]);
  const next = d.forecast;
  state.forecast = next;
  renderStress();
  kpis(element("future-kpis"), [
    ["Чистый поток за 14 дней", money(next.net_total), next.net_total < 0],
    ["Дни с отрицательным потоком", format(next.negative_days), next.negative_days > 0],
    ["Дни с накопленным дефицитом", format(next.shortfall_days), next.shortfall_days > 0],
  ]);
  forecast.set(next.rows);
  table(element("forecast-table"), ["Дата", "Поступления", "Выплаты", "Чистый поток", "Накопленный поток"],
    next.rows.map(row => [day(row.day), money(row.inflow), money(row.outflow), money(row.net), money(row.balance)]));
  table(element("payment-table"), ["Показатель", ...groups], [
    ["Оплачено счетов", ...d.payment.map(x => format(x.count))],
    ["В срок или заранее", ...d.payment.map(x => share(x.on_time))],
    ["Средняя задержка, дней", ...d.payment.map(x => format(x.late_mean))],
    ["С задержкой 1–3 дня", ...d.payment.map(x => format(x.distribution[1]))],
    ["С задержкой 4–7 дней", ...d.payment.map(x => format(x.distribution[2]))],
    ["С задержкой больше 7 дней", ...d.payment.map(x => format(x.distribution[3]))],
  ]);
  table(element("category-table"), ["Категория платежа", "Направление", "Сумма"],
    d.categories.map(x => [x.category, groups[Number(x.kind === "out")], money(x.rub)]));
  const maxWeek = Math.max(1, ...d.weekday.map(value => Math.abs(value || 0)));
  const names = ["Пн", "Вт", "Ср", "Чт", "Пт", "Сб", "Вс"];
  element("weekday-chart").replaceChildren(...d.weekday.map((value, i) => {
    const row = make("div");
    if (value < 0) row.className = "negative";
    const meter = make("meter");
    meter.max = maxWeek;
    meter.value = Math.abs(value || 0);
    meter.setAttribute("aria-label", names[i] + ", модуль среднего чистого потока");
    row.append(make("span", names[i]), meter, make("span", value == null ? "—" : money(value)));
    return row;
  }));
  factList(element("signals"), groups.map((label, i) => [label, d.association[i]?.toFixed(2).replace(".", ",") ?? "—"]));
  const model = d.model;
  element("model-title").textContent = "Версия " + d.model_id + " · " + model.algorithm;
  element("model-period").textContent = "Тест " + day(model.test_start) + " — " + day(model.test_end)
    + " · показатели качества по всем филиалам";
  table(element("model-table"), ["Модель", "Настройка", "WAPE отбора", "WAPE при шуме", "Худший срез", "Балл отбора ↓", "WAPE теста", "MAE чистого потока", "RMSE чистого потока"],
    model.candidates.map(c => [
      c.name, c.key === "ridge" ? "α = " + c.setting : c.key === "forest" ? "Глубина " + c.setting : "—",
      share(c.wape), share(c.noise_wape), share(c.fold_max_wape),
      c.score.toFixed(3).replace(".", ","), share(c.test.wape), money(c.test.mae_net), money(c.test.rmse_net),
    ]), 0);
  table(element("feature-table"), ["Группа признаков", "Изменение WAPE, п. п."],
    model.importance.map(item => [item.group, format(item.wape_increase * 100)]));
}

function renderStress() {
  if (!state.forecast) return;
  const inputs = [element("stress-in"), element("stress-out")];
  if (inputs.some(input => !input.value || !input.validity.valid)) {
    factList(element("stress-facts"), [["Введите значения", "от −100 до 200 %"]]);
    return;
  }
  const rates = inputs.map(input => 1 + Number(input.value) / 100);
  const rows = state.forecast.rows;
  let balance = rows[0].balance - rows[0].net;
  let total = 0, shortfall = 0;
  for (const row of rows) {
    const net = row.inflow * rates[0] - row.outflow * rates[1];
    total += net;
    balance += net;
    shortfall += balance < 0;
  }
  factList(element("stress-facts"), [["Чистый поток за 14 дней", money(total)],
    ["Отклонение от базового прогноза", money(total - state.forecast.net_total)],
    ["Дни с накопленным дефицитом", format(shortfall)]]);
}

function renderMonitor(m) {
  const seen = new Set([...element("jobs").querySelectorAll("details[open]")].map(x => x.dataset.job));
  element("jobs").replaceChildren(...m.jobs.map(job => {
    const details = make("details");
    details.dataset.job = job.id;
    details.open = seen.has(String(job.id));
    const state = {running: "В работе", success: "Готово", failed: "Ошибка"}[job.state];
    details.append(make("summary", "#" + job.id + " · " + state + " · " + job.requested_by + " · "
      + new Date(job.started).toLocaleString("ru-RU")));
    details.append(make("p", job.message || "Обработка данных…"));
    if (job.sources.length) {
      const report = make("div");
      report.className = "table-wrap";
      table(report, ["Источник", "Строки", "Отклонено", "Дубли", "Изменено"],
        job.sources.map(s => [s.source, s.seen, s.rejected, s.duplicates, s.changed]));
      details.append(report);
      job.sources.forEach(source => source.problems.forEach(item =>
        details.append(make("p", source.source + " · строка " + item.row + " · " + item.error))));
    }
    return details;
  }));
  const drift = m.published?.drift;
  factList(element("drift-facts"), drift ? [
    ["Данные на", day(m.published.as_of)], ["Модель", "#" + m.published.model_id],
    ["Результат проверки", drift.detected ? "Дрейф обнаружен" : "Дрейф не обнаружен"],
    ["Изменение среднего притока", share(drift.inflow_change)],
    ["Изменение среднего оттока", share(drift.outflow_change)],
    ["Порог изменения", share(drift.threshold)], ["Последняя публикация", drift.reason],
  ] : []);
  table(element("versions"), ["Версия", "Модель", "Данные на"],
    m.models.map(item => ["#" + item.id, item.algorithm, day(item.as_of)]));
}

async function refresh(query = state.query) {
  const run = ++state.request;
  try {
    const search = new URLSearchParams(query);
    const result = await api("/api/dashboard?" + search);
    if (run !== state.request) return;
    message("");
    state.query = query;
    state.token = result.token;
    element("dashboard").hidden = !result.data;
    element("empty").hidden = !!result.data;
    element("login").hidden = result.operator || !result.login_enabled;
    element("login-disabled").hidden = result.login_enabled;
    element("operator").hidden = !result.operator;
    if (result.data) {
      const key = result.data.publication + "?" + search;
      if (state.modelKey !== key) {
        renderDashboard(result.data);
        state.modelKey = key;
      }
    } else {
      element("snapshot").textContent = "Нет опубликованных данных";
      state.modelKey = "";
    }
    if (result.operator) {
      const monitor = await api("/api/monitor");
      if (run !== state.request) return;
      const key = JSON.stringify(monitor);
      if (key !== state.monitorKey) {
        renderMonitor(monitor);
        state.monitorKey = key;
      }
    }
  } catch (error) {
    if (run === state.request) message(error.message);
  }
}

element("schedule").textContent = interval ? "Автозагрузка каждые " + interval + " сек." : "Автозагрузка отключена.";
element("filters").addEventListener("submit", event => {
  event.preventDefault();
  refresh(Object.fromEntries(new FormData(event.currentTarget)));
});
element("clear-filters").addEventListener("click", () => refresh({}));
for (const id of ["stress-in", "stress-out"]) element(id).addEventListener("input", renderStress);
element("login").addEventListener("submit", async event => {
  event.preventDefault();
  try {
    await api("/api/login", {method: "POST", headers: {"Content-Type": "application/json"},
      body: JSON.stringify({password: element("password").value})});
    element("password").value = "";
    await refresh();
  } catch (error) {
    message(error.message);
  }
});
element("logout").addEventListener("click", async () => {
  try {
    await api("/api/logout", {method: "POST", headers: {"X-Session-Token": state.token}});
    await refresh();
  } catch (error) {
    message(error.message);
  }
});
document.querySelectorAll("[data-job]").forEach(button => button.addEventListener("click", async () => {
  try {
    await api("/api/jobs/" + button.dataset.job, {method: "POST", headers: {"X-Session-Token": state.token}});
    element("operator-message").textContent = "Запуск принят. Статус появится в журнале.";
    await refresh();
  } catch (error) {
    element("operator-message").textContent = error.message;
  }
}));

setInterval(() => {
  if (!document.hidden && document.activeElement?.tagName !== "INPUT" &&
      document.activeElement?.tagName !== "SELECT") refresh();
}, 3500);
refresh();
