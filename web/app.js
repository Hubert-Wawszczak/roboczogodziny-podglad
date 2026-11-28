const COLORS = ["#34d399", "#38bdf8", "#a78bfa", "#fbbf24", "#fb7185", "#2dd4bf", "#818cf8", "#f97316", "#4ade80", "#e879f9", "#22d3ee", "#facc15"];
const WEEKDAYS = ["niedziela", "poniedziałek", "wtorek", "środa", "czwartek", "piątek", "sobota"];
const BUCKETS = [
  [0, "brak liczby"],
  [1, "poniżej 10"],
  [2, "10 do 49"],
  [3, "50 do 199"],
  [4, "200 do 999"],
  [5, "1000 i więcej"],
];
const PAGE = 40;

const state = {
  data: null,
  hasHours: null,
  tab: "overview",
  page: 0,
  summaryPage: 0,
  packagePage: 0,
  sortKey: "",
  sortDir: 1,
};

const statusNode = document.querySelector("#status");
const tabs = document.querySelector("#tabs");

document.querySelectorAll(".tab").forEach((button) => {
  button.addEventListener("click", () => {
    state.tab = button.dataset.tab;
    document.querySelectorAll(".tab").forEach((item) => item.classList.toggle("active", item === button));
    document.querySelectorAll(".panel").forEach((panel) => {
      panel.hidden = panel.id !== state.tab;
    });
    render();
  });
});

for (const id of ["date-from", "date-to"]) {
  document.querySelector("#" + id).addEventListener("change", () => {
    state.page = 0;
    state.summaryPage = 0;
    state.packagePage = 0;
    render();
  });
}

fetch("data/snapshot-meta.json")
  .then((response) => {
    if (!response.ok) throw new Error(String(response.status));
    return response.json();
  })
  .then((data) => Promise.all(data.parts.map((name) => fetch("data/" + name).then((response) => {
    if (!response.ok) throw new Error(name);
    return response.json();
  }))).then((parts) => {
    data.rows = parts.flat();
    state.data = data;
    state.hasHours = new Uint8Array(data.proceedings.length);
    for (const row of data.rows) state.hasHours[row[0]] = 1;
    state.hay = data.proceedings.map((item) => fold([item[0], item[1], item[2], item[6] || "", item[3]].join(" ")));
    state.folds = {
      codes: data.codes.map(fold),
      forestries: (data.forestries || []).map(fold),
      addresses: (data.addresses || []).map(fold),
      packages: (data.packages || []).map(fold),
    };
    statusNode.hidden = true;
    tabs.hidden = false;
    document.querySelector("#stamp").textContent = data.stamp;
    document.querySelector("#phrase").textContent = "Fraza: " + data.phrase;
    render();
  }))
  .catch(() => {
    statusNode.textContent = "Nie udało się wczytać zrzutu bazy.";
  });

function render() {
  if (!state.data) return;
  const filtered = rowsInRange();
  if (state.tab === "overview") renderOverview(filtered);
  if (state.tab === "charts") renderCharts(filtered);
  if (state.tab === "table") renderTable();
}

function range() {
  return {
    from: document.querySelector("#date-from").value,
    to: document.querySelector("#date-to").value,
  };
}

function rowsInRange() {
  const { from, to } = range();
  const { proceedings, rows } = state.data;
  const allowed = new Uint8Array(proceedings.length);
  for (let index = 0; index < proceedings.length; index += 1) {
    const published = proceedings[index][4] || "";
    if ((from || to) && !published) continue;
    if (from && published < from) continue;
    if (to && published > to) continue;
    allowed[index] = 1;
  }
  const chosen = [];
  for (const row of rows) {
    if (allowed[row[0]]) chosen.push(row);
  }
  return chosen;
}

function renderOverview(rows) {
  const stats = summarize(rows);
  const root = document.querySelector("#overview");
  root.replaceChildren();
  const hero = el("section", "hero");
  hero.append(
    el("p", "kicker", "e-Zamówienia · Wszystkie lata"),
    el("h1", null, "Roboczogodziny"),
    el("p", "lede", "Kosztorysy z postępowań, których nazwa zawiera „" + state.data.phrase + "”. Liczby pochodzą z lokalnego pobrania, " + state.data.stamp + ". Zakres dat z panelu zawęża karty, wykresy i tabelę."),
  );
  const kpis = el("div", "kpi-row");
  for (const [label, value] of [
    ["Suma godzin", pl(stats.hours, 2)],
    ["Wiersze", pl(stats.rows, 0)],
    ["Postępowania", pl(stats.proceedings, 0)],
    ["Zamawiający", pl(stats.buyers, 0)],
  ]) {
    const card = el("article", "glass kpi");
    card.append(el("span", null, label), el("strong", null, value));
    kpis.append(card);
  }
  hero.append(kpis);
  root.append(hero, el("h2", "section-title", "Jak to działa"));
  const features = el("div", "features");
  for (const [title, body] of [
    ["Dwa źródła", "Ogłoszenia BZP i lista wyszukiwarki schodzą się po identyfikatorze postępowania."],
    ["Kolumna godzin", "Arkusz wchodzi do faktów dopiero, gdy nagłówek odpowiada roboczogodzinom."],
    ["Siatka", "Wpisany fragment nazwy otwiera wiersze nadleśnictwa. Pusty zakres dat zostawia cały zrzut."],
    ["Podgląd", "Ta strona pokazuje ostatni lokalny zrzut. Pobranie nowych postępowań zostaje na komputerze."],
  ]) {
    const card = el("article", "glass feature");
    card.append(el("h3", null, title), el("p", null, body));
    features.append(card);
  }
  root.append(features);
}

function renderCharts(rows) {
  const root = document.querySelector("#charts");
  root.replaceChildren();
  const { from, to } = range();
  const label = !from && !to ? "cały zrzut" : (from || "…") + " do " + (to || "…");
  root.append(el("p", "lede", "Te same daty publikacji co w panelu: " + label + "."));
  const grid = el("div", "chart-grid");
  const buyers = topGroups(rows, (row) => org(row), (row) => row[2] || 0, 8);
  const codes = topGroups(rows, (row) => codeName(row), (row) => row[2] || 0, 10);
  const months = series(rows, (row) => (published(row) || "").slice(0, 7), (row) => row[2] || 0, true);
  const provinces = topGroups(rows, (row) => province(row), (row) => row[2] || 0, 30);
  const rowBuyers = topCount(rows, (row) => org(row), 10);
  const averages = topAverage(rows, 8);
  const codeCounts = topDistinct(rows, (row) => org(row), (row) => row[1], 8);
  const cities = topGroups(rows, (row) => city(row), (row) => row[2] || 0, 10);
  const weekdays = weekdaySeries(rows);
  const offerMonths = series(rows, (row) => (offer(row) || "").slice(0, 7), (row) => row[2] || 0, true);
  const rowCodes = topCount(rows, (row) => codeName(row) || "brak kodu", 10);
  const share = provinces.map((item) => ({ ...item, value: shareOf(item.value, provinces) }));
  const cumulative = running(months);
  const proceedingCounts = countProceedings(rows);
  const buckets = bucketSeries(rows);
  const cards = [
    ["Suma godzin według zamawiającego", barChart(buyers, "#34d399", 0)],
    ["Suma godzin według kodu czynności", barChart(codes, "#34d399", 0)],
    ["Suma godzin według miesiąca publikacji", columnChart(months, "#34d399", 0)],
    ["Suma godzin według województwa", barChart(provinces, "#34d399", 0)],
    ["Liczba wierszy według zamawiającego", barChart(rowBuyers, "#38bdf8", 0)],
    ["Średnia godzin w wierszu według zamawiającego", barChart(averages, "#a78bfa", 1)],
    ["Liczba kodów czynności według zamawiającego", barChart(codeCounts, "#38bdf8", 0)],
    ["Suma godzin według miejscowości", barChart(cities, "#34d399", 0)],
    ["Suma godzin według dnia tygodnia publikacji", columnChart(weekdays, "#34d399", 0)],
    ["Suma godzin według miesiąca terminu ofert", columnChart(offerMonths, "#fbbf24", 0)],
    ["Liczba wierszy według kodu czynności", barChart(rowCodes, "#38bdf8", 0)],
    ["Udział godzin według województwa", arcChart(share)],
    ["Narastająca suma godzin według miesiąca", areaChart(cumulative)],
    ["Liczba postępowań według województwa", barChart(proceedingCounts, "#38bdf8", 0)],
    ["Rozkład wielkości wiersza godzin", columnChart(buckets, "#fbbf24", 0)],
  ];
  for (const [title, body] of cards) {
    const card = el("article", "glass chart");
    card.append(el("h2", null, title), body);
    grid.append(card);
  }
  root.append(grid);
}

function renderTable() {
  const root = document.querySelector("#table");
  let input = root.querySelector("#nadlesnictwo");
  let results = root.querySelector("#table-results");
  if (!input) {
    root.replaceChildren();
    const search = el("label", "search", "Szukaj");
    input = document.createElement("input");
    input.id = "nadlesnictwo";
    input.placeholder = "kod, miejscowość, leśnictwo, adres, pakiet";
    input.addEventListener("input", () => {
      state.page = 0;
      state.summaryPage = 0;
      state.packagePage = 0;
      renderTable();
    });
    search.append(input);
    results = el("div", null);
    results.id = "table-results";
    root.append(
      el("p", "lede"),
      search,
      el("p", "caption", "Szuka fragmentu w nazwie, miejscowości, tytule, województwie, roku, kodzie czynności, leśnictwie, adresie leśnym i pakiecie. Wielkość liter i polskie znaki nie mają znaczenia."),
      results,
    );
  }
  root.querySelector(".lede").textContent = "Zakres " + rangeLabel() + ". W bazie jest " + pl(state.data.rows.length, 0) + " wierszy. Tabela otwiera je po fragmencie nazwy, kodu, miejscowości albo innego pola.";
  const filters = ["f-org", "f-city", "f-title", "f-code", "f-forest", "f-address", "f-package", "f-hours"].map((id) => {
    const node = results.querySelector("#" + id);
    return node ? node.value : "";
  });
  const query = input.value;
  const activeId = document.activeElement ? document.activeElement.id : "";
  const caret = document.activeElement && typeof document.activeElement.selectionStart === "number"
    ? document.activeElement.selectionStart
    : null;
  results.replaceChildren();
  const restore = () => {
    if (!activeId) return;
    const again = document.getElementById(activeId);
    if (!again) return;
    again.focus();
    if (caret != null && again.setSelectionRange) again.setSelectionRange(caret, caret);
  };
  const needle = fold(query);
  if (!needle) {
    results.append(el("p", "info", "Wpisz fragment. Samo otwarcie zakładki nie ładuje setek tysięcy wierszy."));
    results.append(excelButton(null));
    restore();
    return;
  }
  const shown = matchingRows(needle);
  if (!shown.length) {
    results.append(el("p", "info", "Brak wierszy dla tego wyszukiwania."));
    results.append(excelButton([]));
    return;
  }
  const narrowed = shown.filter((row) => matchesFilters(row, filters));
  if (shown.length > 20000) {
    results.append(el("p", "info", "Za dużo wierszy na raz. Dopisz dłuższy fragment."));
    results.append(excelButton(null));
    return;
  }
  results.append(filterRow(filters));
  results.append(excelButton(narrowed));
  const ordered = sortRows(narrowed);
  const pages = Math.max(1, Math.ceil(ordered.length / PAGE));
  state.page = Math.min(state.page, pages - 1);
  const slice = ordered.slice(state.page * PAGE, state.page * PAGE + PAGE);
  results.append(dataTable(slice), pager(state.page, pages, ordered.length, (next) => {
    state.page = next;
    renderTable();
  }));
  results.append(el("h2", "section-title", "Podsumowanie"));
  const summary = groupSummary(narrowed);
  const summaryPages = Math.max(1, Math.ceil(summary.length / PAGE));
  state.summaryPage = Math.min(state.summaryPage, summaryPages - 1);
  const summarySlice = summary.slice(state.summaryPage * PAGE, state.summaryPage * PAGE + PAGE);
  results.append(summaryTable(summarySlice), pager(state.summaryPage, summaryPages, summary.length, (next) => {
    state.summaryPage = next;
    renderTable();
  }));
  results.append(el("h2", "section-title", "Pakiety"));
  const packages = groupPackages(narrowed);
  const packagePages = Math.max(1, Math.ceil(packages.length / PAGE));
  state.packagePage = Math.min(state.packagePage, packagePages - 1);
  const packageSlice = packages.slice(state.packagePage * PAGE, state.packagePage * PAGE + PAGE);
  results.append(packageTable(packageSlice), pager(state.packagePage, packagePages, packages.length, (next) => {
    state.packagePage = next;
    renderTable();
  }));
  restore();
}

function rowMatches(row, needle) {
  const folds = state.folds;
  if ((folds.codes[row[1]] || "").includes(needle)) return true;
  if ((folds.forestries[row[3] || 0] || "").includes(needle)) return true;
  if ((folds.addresses[row[4] || 0] || "").includes(needle)) return true;
  return (folds.packages[row[5] || 0] || "").includes(needle);
}

function matchingRows(needle) {
  const { proceedings, rows } = state.data;
  const wanted = [];
  const pick = new Uint8Array(proceedings.length);
  const inRange = new Uint8Array(proceedings.length);
  const { from, to } = range();
  for (let index = 0; index < proceedings.length; index += 1) {
    const published = proceedings[index][4] || "";
    if ((from || to) && !published) continue;
    if (from && published < from) continue;
    if (to && published > to) continue;
    inRange[index] = 1;
    if (!state.hay[index].includes(needle)) continue;
    pick[index] = 1;
    wanted.push(index);
  }
  const shown = [];
  for (const row of rows) {
    if (!inRange[row[0]]) continue;
    if (!pick[row[0]] && !rowMatches(row, needle)) continue;
    shown.push(viewRow(row));
    if (shown.length > 20000) return shown;
  }
  for (const index of wanted) {
    if (state.hasHours[index]) continue;
    const item = proceedings[index];
    shown.push({
      org: item[0], city: item[1], title: item[2], pub: item[4] || "", offer: item[5] || "",
      code: "", hours: null, year: item[3], forest: "", address: "", package: "",
    });
  }
  return shown;
}

function viewRow(row) {
  const item = state.data.proceedings[row[0]];
  return {
    org: item[0], city: item[1], title: item[2], pub: item[4] || "", offer: item[5] || "",
    code: state.data.codes[row[1]] || "", hours: row[2], year: item[3],
    forest: labelOf("forestries", row[3]),
    address: labelOf("addresses", row[4]),
    package: labelOf("packages", row[5]),
  };
}

function labelOf(name, index) {
  if (index == null || index < 0) return "";
  const list = state.data[name] || [];
  return list[index] || "";
}

function sortRows(rows) {
  if (!state.sortKey) return rows;
  const key = state.sortKey;
  const dir = state.sortDir;
  return [...rows].sort((a, b) => dir * (a[key] || "").localeCompare(b[key] || "", "pl"));
}

function toggleSort(key) {
  if (state.sortKey === key) state.sortDir = -state.sortDir;
  else {
    state.sortKey = key;
    state.sortDir = 1;
  }
  state.page = 0;
  renderTable();
}

function matchesFilters(row, filters) {
  const [org, city, title, code, forest, address, pack, hours] = filters;
  if (org && !fold(row.org).includes(fold(org))) return false;
  if (city && !fold(row.city).includes(fold(city))) return false;
  if (title && !fold(row.title).includes(fold(title))) return false;
  if (code && !fold(row.code).includes(fold(code))) return false;
  if (forest && !fold(row.forest).includes(fold(forest))) return false;
  if (address && !fold(row.address).includes(fold(address))) return false;
  if (pack && !fold(row.package).includes(fold(pack))) return false;
  if (hours && !(row.hours != null && String(row.hours).includes(hours.replace(",", ".")))) return false;
  return true;
}

function filterRow(values) {
  const wrap = el("div", "filters");
  const specs = [
    ["f-org", "Zamawiający zawiera"],
    ["f-city", "Miejscowość zawiera"],
    ["f-title", "Postępowanie zawiera"],
    ["f-code", "Kod zawiera"],
    ["f-forest", "Leśnictwo zawiera"],
    ["f-address", "Adres zawiera"],
    ["f-package", "Pakiet zawiera"],
    ["f-hours", "Godziny zawierają"],
  ];
  specs.forEach(([id, label], index) => {
    const field = el("label", "field", label);
    const input = document.createElement("input");
    input.id = id;
    input.value = values[index];
    input.addEventListener("input", () => {
      state.page = 0;
      state.summaryPage = 0;
      state.packagePage = 0;
      renderTable();
    });
    field.append(input);
    wrap.append(field);
  });
  return wrap;
}

function sortHeader(name, key) {
    const th = document.createElement("th");
    const button = document.createElement("button");
    button.type = "button";
    button.className = "sort";
    const mark = state.sortKey === key ? (state.sortDir > 0 ? " ↑" : " ↓") : "";
    button.textContent = name + mark;
    button.addEventListener("click", () => toggleSort(key));
    th.append(button);
    return th;
}

function dataTable(rows) {
  const wrap = el("div", "table-wrap glass");
  const table = document.createElement("table");
  const head = document.createElement("tr");
  for (const name of ["Zamawiający", "Miejscowość", "Postępowanie", "Data publikacji", "Termin ofert", "Kod czynności"]) {
    head.append(el("th", null, name));
  }
  head.append(sortHeader("Leśnictwo", "forest"), sortHeader("Adres leśny", "address"), el("th", null, "Pakiet"));
  for (const name of ["Roboczogodziny", "Rok"]) {
    head.append(el("th", null, name));
  }
  const thead = document.createElement("thead");
  thead.append(head);
  const body = document.createElement("tbody");
  for (const row of rows) {
    const line = document.createElement("tr");
    line.append(
      cell(row.org), cell(row.city), cell(row.title), cell(formatDate(row.pub)), cell(formatDate(row.offer)),
      cell(row.code), cell(row.forest), cell(row.address), cell(row.package),
      cell(row.hours == null ? "" : pl(row.hours, 2), "num"), cell(row.year == null ? "" : String(row.year), "num"),
    );
    body.append(line);
  }
  table.append(thead, body);
  wrap.append(table);
  return wrap;
}

function summaryTable(rows) {
  const wrap = el("div", "table-wrap glass");
  const table = document.createElement("table");
  const head = document.createElement("tr");
  for (const name of ["Zamawiający", "Kod czynności", "Suma roboczogodzin", "Liczba wierszy"]) {
    head.append(el("th", null, name));
  }
  const thead = document.createElement("thead");
  thead.append(head);
  const body = document.createElement("tbody");
  for (const row of rows) {
    const line = document.createElement("tr");
    line.append(cell(row.org), cell(row.code), cell(pl(row.hours, 2), "num"), cell(pl(row.count, 0), "num"));
    body.append(line);
  }
  table.append(thead, body);
  wrap.append(table);
  return wrap;
}

function packageTable(rows) {
  const wrap = el("div", "table-wrap glass");
  const table = document.createElement("table");
  const head = document.createElement("tr");
  for (const name of ["Zamawiający", "Postępowanie", "Pakiet", "Suma roboczogodzin", "Liczba wierszy"]) {
    head.append(el("th", null, name));
  }
  const thead = document.createElement("thead");
  thead.append(head);
  const body = document.createElement("tbody");
  for (const row of rows) {
    const line = document.createElement("tr");
    line.append(cell(row.org), cell(row.title), cell(row.package), cell(pl(row.hours, 2), "num"), cell(pl(row.count, 0), "num"));
    body.append(line);
  }
  table.append(thead, body);
  wrap.append(table);
  return wrap;
}

function groupPackages(rows) {
  const groups = new Map();
  for (const row of rows) {
    const packageName = row.package || "brak pakietu";
    const key = row.org + "\0" + row.title + "\0" + packageName;
    const current = groups.get(key) || { org: row.org, title: row.title, package: packageName, hours: 0, count: 0 };
    current.hours += row.hours || 0;
    current.count += 1;
    groups.set(key, current);
  }
  return [...groups.values()].sort((a, b) => a.org.localeCompare(b.org, "pl") || a.package.localeCompare(b.package, "pl"));
}

function groupSummary(rows) {
  const groups = new Map();
  for (const row of rows) {
    const key = row.org + "\0" + row.code;
    const current = groups.get(key) || { org: row.org, code: row.code, hours: 0, count: 0 };
    current.hours += row.hours || 0;
    current.count += 1;
    groups.set(key, current);
  }
  return [...groups.values()].sort((a, b) => a.org.localeCompare(b.org, "pl") || a.code.localeCompare(b.code, "pl"));
}

function pager(page, pages, count, go) {
  const bar = el("div", "pager");
  const prev = document.createElement("button");
  prev.type = "button";
  prev.textContent = "Poprzednia";
  prev.disabled = page <= 0;
  prev.addEventListener("click", () => go(page - 1));
  const next = document.createElement("button");
  next.type = "button";
  next.textContent = "Następna";
  next.disabled = page >= pages - 1;
  next.addEventListener("click", () => go(page + 1));
  bar.append(prev, el("span", null, "Strona " + (page + 1) + " z " + pages + ". Wiersze: " + pl(count, 0)), next);
  return bar;
}

function summarize(rows) {
  const proceedings = new Set();
  const buyers = new Set();
  let hours = 0;
  for (const row of rows) {
    proceedings.add(row[0]);
    buyers.add(org(row));
    hours += row[2] || 0;
  }
  return { hours, rows: rows.length, proceedings: proceedings.size, buyers: buyers.size };
}

function topGroups(rows, labelOf, valueOf, limit) {
  const groups = new Map();
  for (const row of rows) {
    const label = labelOf(row) || "brak";
    groups.set(label, (groups.get(label) || 0) + valueOf(row));
  }
  return [...groups.entries()].map(([label, value]) => ({ label, value })).sort((a, b) => b.value - a.value).slice(0, limit);
}

function topCount(rows, labelOf, limit) {
  const groups = new Map();
  for (const row of rows) {
    const label = labelOf(row) || "brak";
    groups.set(label, (groups.get(label) || 0) + 1);
  }
  return [...groups.entries()].map(([label, value]) => ({ label, value })).sort((a, b) => b.value - a.value).slice(0, limit);
}

function topAverage(rows, limit) {
  const groups = new Map();
  for (const row of rows) {
    if (row[2] == null) continue;
    const label = org(row);
    const current = groups.get(label) || { sum: 0, count: 0 };
    current.sum += row[2];
    current.count += 1;
    groups.set(label, current);
  }
  return [...groups.entries()]
    .map(([label, item]) => ({ label, value: item.sum / item.count }))
    .sort((a, b) => b.value - a.value)
    .slice(0, limit);
}

function topDistinct(rows, groupOf, valueOf, limit) {
  const groups = new Map();
  for (const row of rows) {
    const label = groupOf(row);
    if (!groups.has(label)) groups.set(label, new Set());
    groups.get(label).add(valueOf(row));
  }
  return [...groups.entries()].map(([label, values]) => ({ label, value: values.size })).sort((a, b) => b.value - a.value).slice(0, limit);
}

function series(rows, labelOf, valueOf, chronological) {
  const groups = new Map();
  for (const row of rows) {
    const label = labelOf(row);
    if (!label) continue;
    groups.set(label, (groups.get(label) || 0) + valueOf(row));
  }
  const items = [...groups.entries()].map(([label, value]) => ({ label, value }));
  items.sort((a, b) => chronological ? a.label.localeCompare(b.label) : b.value - a.value);
  return items;
}

function weekdaySeries(rows) {
  const sums = [0, 0, 0, 0, 0, 0, 0];
  for (const row of rows) {
    const published = publishedDate(row);
    if (!published) continue;
    sums[published.getDay()] += row[2] || 0;
  }
  const order = [1, 2, 3, 4, 5, 6, 0];
  return order.map((index) => ({ label: WEEKDAYS[index], value: sums[index] }));
}

function countProceedings(rows) {
  const groups = new Map();
  for (const row of rows) {
    const label = province(row);
    if (!groups.has(label)) groups.set(label, new Set());
    groups.get(label).add(row[0]);
  }
  return [...groups.entries()].map(([label, values]) => ({ label, value: values.size })).sort((a, b) => b.value - a.value);
}

function bucketSeries(rows) {
  const counts = [0, 0, 0, 0, 0, 0];
  for (const row of rows) {
    const hours = row[2];
    let index = 5;
    if (hours == null) index = 0;
    else if (hours < 10) index = 1;
    else if (hours < 50) index = 2;
    else if (hours < 200) index = 3;
    else if (hours < 1000) index = 4;
    counts[index] += 1;
  }
  return BUCKETS.map(([index, label]) => ({ label, value: counts[index] }));
}

function running(items) {
  let total = 0;
  return items.map((item) => {
    total += item.value;
    return { label: item.label, value: total };
  });
}

function shareOf(value, items) {
  const total = items.reduce((sum, item) => sum + item.value, 0);
  return total ? (100 * value) / total : 0;
}

function barChart(items, color, digits) {
  if (!items.length) return el("p", "info", "Brak wierszy dla tego zakresu dat.");
  const max = Math.max(...items.map((item) => item.value), 0);
  const wrap = el("div", null);
  for (const item of items) {
    const line = el("div", "bar-row");
    line.title = item.label + ": " + pl(item.value, digits);
    const name = el("div", "bar-name", item.label);
    const track = el("div", "track");
    const fill = document.createElement("span");
    fill.style.width = (max ? (100 * item.value) / max : 0) + "%";
    fill.style.background = color;
    track.append(fill);
    line.append(name, track, el("div", "bar-value", pl(item.value, digits)));
    wrap.append(line);
  }
  return wrap;
}

function columnChart(items, color, digits) {
  if (!items.length) return el("p", "info", "Brak wierszy dla tego zakresu dat.");
  const max = Math.max(...items.map((item) => item.value), 0);
  const wrap = el("div", "columns");
  for (const item of items) {
    const column = el("div", "col");
    column.title = item.label + ": " + pl(item.value, digits);
    const stem = el("div", "stem");
    const fill = document.createElement("span");
    fill.style.height = (max ? (100 * item.value) / max : 0) + "%";
    fill.style.background = color;
    stem.append(fill);
    column.append(stem, el("small", null, item.label));
    wrap.append(column);
  }
  return wrap;
}

function arcChart(items) {
  const present = items.filter((item) => item.value > 0);
  if (!present.length) return el("p", "info", "Brak wierszy dla tego zakresu dat.");
  const wrap = el("div", "pie-wrap");
  const pie = el("div", "pie");
  let cursor = 0;
  const stops = present.map((item, index) => {
    const start = cursor;
    cursor += item.value;
    return COLORS[index % COLORS.length] + " " + start + "% " + cursor + "%";
  });
  pie.style.background = "conic-gradient(" + stops.join(", ") + ")";
  const legend = el("div", "legend");
  present.forEach((item, index) => {
    const line = el("div", "legend-item");
    const swatch = document.createElement("i");
    swatch.style.background = COLORS[index % COLORS.length];
    line.append(swatch, el("span", null, item.label + " · " + pl(item.value, 1) + "%"));
    legend.append(line);
  });
  wrap.append(pie, legend);
  return wrap;
}

function areaChart(items) {
  if (!items.length) return el("p", "info", "Brak wierszy dla tego zakresu dat.");
  const width = 640;
  const height = 180;
  const max = Math.max(...items.map((item) => item.value), 1);
  const step = items.length > 1 ? width / (items.length - 1) : width;
  const points = items.map((item, index) => [index * step, height - 24 - ((height - 36) * item.value) / max]);
  const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  svg.setAttribute("viewBox", "0 0 " + width + " " + height);
  svg.setAttribute("class", "area");
  const line = document.createElementNS("http://www.w3.org/2000/svg", "polyline");
  line.setAttribute("fill", "none");
  line.setAttribute("stroke", "#34d399");
  line.setAttribute("stroke-width", "2");
  line.setAttribute("points", points.map((point) => point.join(",")).join(" "));
  svg.append(line);
  const labelStep = Math.ceil(items.length / 6);
  items.forEach((item, index) => {
    if (index % labelStep !== 0 && index !== items.length - 1) return;
    const text = document.createElementNS("http://www.w3.org/2000/svg", "text");
    text.setAttribute("x", String(points[index][0]));
    text.setAttribute("y", String(height - 4));
    text.textContent = item.label;
    svg.append(text);
  });
  svg.title = items.map((item) => item.label + ": " + pl(item.value, 0)).join("\n");
  return svg;
}

function org(row) { return state.data.proceedings[row[0]][0] || "brak"; }
function city(row) { return state.data.proceedings[row[0]][1] || "brak"; }
function province(row) { return state.data.proceedings[row[0]][6] || "brak"; }
function published(row) { return state.data.proceedings[row[0]][4] || ""; }
function offer(row) { return state.data.proceedings[row[0]][5] || ""; }
function codeName(row) { return state.data.codes[row[1]] || ""; }

function publishedDate(row) {
  const value = published(row);
  if (!value) return null;
  const [year, month, day] = value.split("-").map(Number);
  return new Date(year, month - 1, day);
}

function rangeLabel() {
  const { from, to } = range();
  if (!from && !to) return "cały zrzut";
  return (from || "…") + " do " + (to || "…");
}

function formatDate(value) {
  if (!value) return "";
  const [year, month, day] = value.split("-");
  return day && month && year ? day + "." + month + "." + year : value;
}

function pl(value, digits) {
  const number = Number(value) || 0;
  const negative = number < 0;
  const [whole, fraction] = Math.abs(number).toFixed(digits).split(".");
  const grouped = whole.replace(/\B(?=(\d{3})+(?!\d))/g, " ");
  return (negative ? "-" : "") + grouped + (digits ? "," + fraction : "");
}

function fold(value) {
  return String(value ?? "")
    .normalize("NFKD")
    .replace(/\p{M}/gu, "")
    .toLowerCase()
    .replace(/ł/g, "l")
    .replace(/\u00a0/g, " ")
    .replace(/[_\-.]/g, " ")
    .replace(/\s+/g, " ")
    .trim();
}

const EXCEL_COLUMNS = [
  ["Zamawiający", "org"],
  ["Miejscowość", "city"],
  ["Postępowanie", "title"],
  ["Data publikacji", "pub"],
  ["Termin ofert", "offer"],
  ["Kod czynności", "code"],
  ["Leśnictwo", "forest"],
  ["Adres leśny", "address"],
  ["Pakiet", "package"],
  ["Roboczogodziny", "hours"],
  ["Rok", "year"],
];

function excelButton(rows) {
  const button = el("button", "export", "Pobierz Excel");
  button.type = "button";
  const ready = rows && rows.length && rows.length <= 20000;
  button.disabled = !ready;
  if (ready) {
    button.addEventListener("click", () => downloadExcel(sortRows(rows)));
  }
  return button;
}

function xmlEscape(value) {
  return String(value == null ? "" : value)
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

function excelCell(value, numeric) {
  if (numeric && value != null && value !== "" && Number.isFinite(Number(value))) {
    return `<Cell><Data ss:Type="Number">${Number(value)}</Data></Cell>`;
  }
  return `<Cell><Data ss:Type="String">${xmlEscape(value)}</Data></Cell>`;
}

function downloadExcel(rows) {
  const header = `<Row>${EXCEL_COLUMNS.map(([name]) => excelCell(name, false)).join("")}</Row>`;
  const body = rows.map((row) => {
    const cells = EXCEL_COLUMNS.map(([name, key]) => {
      if (key === "pub" || key === "offer") return excelCell(formatDate(row[key]), false);
      if (key === "hours" || key === "year") return excelCell(row[key], true);
      return excelCell(row[key], false);
    });
    return `<Row>${cells.join("")}</Row>`;
  }).join("");
  const xml = `<?xml version="1.0" encoding="UTF-8"?>
<?mso-application progid="Excel.Sheet"?>
<Workbook xmlns="urn:schemas-microsoft-com:office:spreadsheet" xmlns:ss="urn:schemas-microsoft-com:office:spreadsheet">
<Worksheet ss:Name="Wiersze"><Table>${header}${body}</Table></Worksheet>
</Workbook>`;
  const blob = new Blob([xml], { type: "application/vnd.ms-excel" });
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = "roboczogodziny.xls";
  link.click();
  URL.revokeObjectURL(url);
}

function el(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text != null) node.textContent = text;
  return node;
}

function cell(text, className) {
  return el("td", className, text);
}
