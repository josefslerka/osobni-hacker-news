"use strict";

const entries = JSON.parse(document.getElementById("entries-data").textContent);
const template = document.getElementById("entry-template");
const list = document.getElementById("entries");
const filters = document.getElementById("categories");
const search = document.getElementById("search");
const expandAll = document.getElementById("expand-all");
const empty = document.getElementById("empty");
const status = document.getElementById("status");
const updated = document.getElementById("updated-at");
const formatDate = new Intl.DateTimeFormat("cs-CZ", {dateStyle: "medium", timeStyle: "short"});

function safeUrl(value) {
  if (typeof value !== "string" || !/^https?:\/\/[^/]/i.test(value) || /[\s\\\x00-\x1f\x7f]/u.test(value)) {
    return null;
  }
  try {
    const url = new URL(value);
    if (["https:", "http:"].includes(url.protocol) && url.hostname && !url.username && !url.password) {
      return url;
    }
  } catch {
    return null;
  }
  return null;
}

function searchable(text) {
  return text.normalize("NFD").replace(/\p{M}/gu, "").toLocaleLowerCase("cs");
}

function relativeAge(timestamp) {
  const minutes = Math.max(0, Math.floor((Date.now() - timestamp) / 60000));
  if (minutes === 0) return "právě teď";
  if (minutes < 60) return `před ${minutes} min`;
  return `před ${Math.floor(minutes / 60)} h`;
}

function setExpanded(row, expanded) {
  row.toggle.textContent = expanded ? "[− shrnutí]" : "[+ shrnutí]";
  row.toggle.setAttribute("aria-expanded", String(expanded));
  row.drawer.setAttribute("aria-hidden", String(!expanded));
  row.drawer.classList.toggle("is-open", expanded);
}

function isExpanded(row) {
  return row.toggle.getAttribute("aria-expanded") === "true";
}

function createRow(entry, index) {
  const node = template.content.firstElementChild.cloneNode(true);
  const title = node.querySelector(".entry-title");
  const url = safeUrl(entry.url);
  if (url) {
    const link = document.createElement("a");
    link.href = url.href;
    link.target = "_blank";
    link.rel = "noopener noreferrer";
    link.textContent = entry.title_cs;
    title.append(link);
  } else {
    title.textContent = entry.title_cs;
  }

  const domain = url?.hostname.replace(/^www\./, "") || "";
  const source = entry.source_name || domain;
  node.querySelector(".source").textContent = source;
  node.querySelector(".category").textContent = entry.category;
  node.querySelector(".summary-text").textContent = entry.summary_cs || "Shrnutí zatím není k dispozici.";
  node.querySelector(".original-title").textContent = entry.title_orig;

  const age = node.querySelector(".age");
  age.dateTime = entry.published_at;
  const timestamp = Date.parse(entry.published_at);
  age.title = formatDate.format(timestamp);
  age.textContent = relativeAge(timestamp);

  const drawer = node.querySelector(".drawer");
  const toggle = node.querySelector(".summary-toggle");
  drawer.id = `summary-${index}`;
  toggle.setAttribute("aria-controls", drawer.id);
  const row = {
    node, rank: node.querySelector(".rank"), age, timestamp, drawer, toggle,
    category: entry.category,
    searchText: searchable([entry.title_cs, entry.title_orig, entry.summary_cs, source, domain, entry.category].join(" ")),
  };
  toggle.addEventListener("click", () => {
    setExpanded(row, !isExpanded(row));
    updateExpandButton();
  });
  return row;
}

let activeCategory = null;
let visible = [];

function updateExpandButton() {
  const allExpanded = visible.length > 0 && visible.every(isExpanded);
  expandAll.disabled = visible.length === 0;
  expandAll.textContent = allExpanded ? "Sbalit vše" : "Rozbalit vše";
}

function applyFilters() {
  const words = searchable(search.value).trim().split(/\s+/).filter(Boolean);
  visible = [];
  for (const row of rows) {
    const matches = (activeCategory === null || activeCategory === row.category)
      && words.every((word) => row.searchText.includes(word));
    row.node.hidden = !matches;
    if (matches) {
      visible.push(row);
      row.rank.textContent = `${visible.length}.`;
    }
  }
  for (const [category, button] of buttons) {
    button.setAttribute("aria-pressed", String(category === activeCategory));
  }
  empty.hidden = visible.length > 0;
  empty.textContent = rows.length ? "Žádný článek neodpovídá filtrům." : "Za posledních 48 hodin tu nejsou žádné články.";
  status.textContent = `Počet výsledků ${visible.length}.`;
  updateExpandButton();
}

function addFilter(category, count) {
  const button = document.createElement("button");
  button.type = "button";
  button.className = "filter";
  button.textContent = category ?? "Vše";
  const badge = document.createElement("span");
  badge.className = "filter-count";
  badge.textContent = ` ${count}`;
  button.append(badge);
  button.addEventListener("click", () => {
    activeCategory = category;
    applyFilters();
  });
  buttons.set(category, button);
  filters.append(button);
}

const rows = entries.map(createRow);
const fragment = document.createDocumentFragment();
const counts = new Map();
for (const row of rows) {
  fragment.append(row.node);
  counts.set(row.category, (counts.get(row.category) ?? 0) + 1);
}
list.append(fragment);

const buttons = new Map();
const collator = new Intl.Collator("cs");
addFilter(null, rows.length);
for (const category of [...counts.keys()].sort(collator.compare)) {
  addFilter(category, counts.get(category));
}

updated.textContent = formatDate.format(new Date(updated.dateTime));
search.addEventListener("input", applyFilters);
expandAll.addEventListener("click", () => {
  const expand = !visible.every(isExpanded);
  for (const row of visible) setExpanded(row, expand);
  updateExpandButton();
});
applyFilters();

if (rows.length) {
  setInterval(() => {
    for (const row of rows) row.age.textContent = relativeAge(row.timestamp);
  }, 60000);
}
