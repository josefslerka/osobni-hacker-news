"use strict";

const entries = JSON.parse(document.getElementById("entries-data").textContent);
const template = document.getElementById("entry-template");
const list = document.getElementById("entries");
const filters = document.getElementById("categories");
const search = document.getElementById("search");
const sortOrder = document.getElementById("sort-order");
const expandAll = document.getElementById("expand-all");
const readingProgress = document.getElementById("reading-progress");
const newCount = document.getElementById("new-count");
const readingAction = document.getElementById("reading-action");
const markRead = document.getElementById("mark-read");
const readError = document.getElementById("read-error");
const empty = document.getElementById("empty");
const saveError = document.getElementById("save-error");
const status = document.getElementById("status");
const updated = document.getElementById("updated-at");
const buildTime = Date.parse(updated.dateTime);
const formatDate = new Intl.DateTimeFormat("cs-CZ", {dateStyle: "medium", timeStyle: "short"});
const pluralRules = new Intl.PluralRules("cs-CZ");
const newsForms = {one: "nová zpráva", few: "nové zprávy", other: "nových zpráv"};
const savedFilter = Symbol("saved");
const savedPrefix = "osobni-hacker-news.saved:";
const readThroughKey = "osobni-hacker-news.read-through";
const feedEntries = new Map(entries.map((entry) => [entry.entry_id, entry]));

function loadReadThrough() {
  try {
    const stored = Date.parse(localStorage.getItem(readThroughKey));
    return Number.isFinite(stored) ? stored : -Infinity;
  } catch {
    return -Infinity;
  }
}

let readThrough = loadReadThrough();

function parseSavedEntry(value, id) {
  try {
    const entry = JSON.parse(value);
    const textFields = ["published_at", "title_cs", "title_orig", "summary_cs", "source_name", "category"];
    if (entry?.entry_id === id && /^[1-9]\d*$/.test(id)
        && textFields.every((field) => typeof entry[field] === "string")
        && Number.isFinite(Date.parse(entry.published_at))) {
      return entry;
    }
  } catch {
    // Poškozený záznam lze přeskočit při načítání ostatních uložených článků.
  }
  return null;
}

function loadSavedEntries() {
  const saved = new Map();
  try {
    for (let index = 0; index < localStorage.length; index++) {
      const key = localStorage.key(index);
      if (!key?.startsWith(savedPrefix)) continue;
      const id = key.slice(savedPrefix.length);
      const stored = localStorage.getItem(key);
      const snapshot = parseSavedEntry(stored, id);
      if (snapshot === null) continue;
      const fresh = feedEntries.get(id);
      saved.set(id, fresh ?? snapshot);
      if (fresh) {
        const updated = JSON.stringify(fresh);
        try {
          if (updated !== stored && localStorage.getItem(key) === stored) {
            localStorage.setItem(key, updated);
          }
        } catch {
          // Při chybě zápisu zůstane dostupný poslední uložený text.
        }
      }
    }
  } catch {
    // Když úložiště není dostupné, hlavní přehled lze procházet dál.
  }
  return saved;
}

const savedEntries = loadSavedEntries();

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
  if (minutes >= 48 * 60) return formatDate.format(timestamp);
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

function updateStar(row) {
  const saved = savedEntries.has(row.entry.entry_id);
  row.star.setAttribute("aria-pressed", String(saved));
  row.star.textContent = saved ? "★" : "☆";
  row.star.title = saved ? "Odebrat z uložených" : "Uložit na později";
}

function toggleSaved(row) {
  const entry = row.entry;
  const id = entry.entry_id;
  const keep = !savedEntries.has(id);
  const key = savedPrefix + id;
  try {
    if (keep) localStorage.setItem(key, JSON.stringify(entry));
    else localStorage.removeItem(key);
  } catch {
    saveError.textContent = keep ? "Článek se nepodařilo uložit v prohlížeči." : "Článek se nepodařilo odebrat z uložených.";
    saveError.hidden = false;
    return;
  }
  saveError.hidden = true;

  if (keep) {
    savedEntries.set(id, entry);
  } else {
    savedEntries.delete(id);
    if (!feedEntries.has(id)) {
      rows.splice(rows.indexOf(row), 1);
      row.node.remove();
    }
  }
  updateStar(row);
  savedCount.textContent = ` ${savedEntries.size}`;
  applyFilters();
  if (!keep && activeCategory === savedFilter) buttons.get(savedFilter).focus();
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
  const firstSeen = typeof entry.first_seen_at === "string" ? Date.parse(entry.first_seen_at) : timestamp;
  age.title = formatDate.format(timestamp);
  age.textContent = relativeAge(timestamp);

  const drawer = node.querySelector(".drawer");
  const toggle = node.querySelector(".summary-toggle");
  const star = node.querySelector(".save-toggle");
  drawer.id = `summary-${index}`;
  toggle.setAttribute("aria-controls", drawer.id);
  title.id = `title-${index}`;
  star.setAttribute("aria-describedby", title.id);
  const row = {
    entry, node, rank: node.querySelector(".rank"), age, timestamp, drawer, toggle, star,
    firstSeen: Number.isFinite(firstSeen) ? firstSeen : timestamp,
    searchText: searchable([entry.title_cs, entry.title_orig, entry.summary_cs, source, domain, entry.category].join(" ")),
  };
  setExpanded(row, true);
  updateStar(row);
  star.addEventListener("click", () => toggleSaved(row));
  toggle.addEventListener("click", () => {
    setExpanded(row, !isExpanded(row));
    updateExpandButton();
  });
  return row;
}

let activeCategory = null;
let visible = [];

function updateExpandButton() {
  expandAll.disabled = visible.length === 0;
  expandAll.textContent = rows.some(isExpanded) ? "Sbalit vše" : "Rozbalit vše";
}

function updateReadingProgress() {
  const unread = rows.filter((row) => row.firstSeen > readThrough && feedEntries.has(row.entry.entry_id));
  const count = unread.length;
  const message = `${count} ${newsForms[pluralRules.select(count)]}`;
  if (message !== newCount.textContent) newCount.textContent = message;
  readingProgress.hidden = false;

  const canMark = activeCategory !== savedFilter && count > 0 && unread.every((row) => !row.node.hidden);
  if (canMark) unread.at(-1).node.after(readingAction);
  readingAction.hidden = !canMark;
}

function markNewsAsRead() {
  if (readingAction.hidden) return;
  const stored = loadReadThrough();
  try {
    // Otevřený přehled může být starší než poslední nasazení nebo jiná karta.
    if (buildTime > stored) localStorage.setItem(readThroughKey, updated.dateTime);
  } catch {
    readError.hidden = false;
    return;
  }
  readThrough = Math.max(readThrough, stored, buildTime);
  readError.hidden = true;
  updateReadingProgress();
  readingProgress.focus();
}

function applyFilters() {
  const words = searchable(search.value).trim().split(/\s+/).filter(Boolean);
  const showSaved = activeCategory === savedFilter;
  visible = [];
  for (const row of rows) {
    const inView = showSaved
      ? savedEntries.has(row.entry.entry_id)
      : feedEntries.has(row.entry.entry_id) && (activeCategory === null || activeCategory === row.entry.category);
    const matches = inView && words.every((word) => row.searchText.includes(word));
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
  const itemCount = showSaved ? savedEntries.size : entries.length;
  const emptyList = showSaved ? "Zatím tu nejsou žádné uložené články." : "Za posledních 48 hodin tu nejsou žádné články.";
  empty.textContent = itemCount ? "Žádný článek neodpovídá filtrům." : emptyList;
  status.textContent = `Počet výsledků ${visible.length}.`;
  updateExpandButton();
  updateReadingProgress();
}

function addFilter(category, label, count) {
  const button = document.createElement("button");
  button.type = "button";
  button.className = "filter";
  button.textContent = label;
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
  return badge;
}

function applyOrder() {
  const byFirstSeen = sortOrder.value === "added";
  rows.sort((left, right) =>
    (byFirstSeen ? right.firstSeen - left.firstSeen : 0)
    || right.timestamp - left.timestamp
    || Number(BigInt(right.entry.entry_id) - BigInt(left.entry.entry_id)),
  );
  const fragment = document.createDocumentFragment();
  for (const row of rows) fragment.append(row.node);
  list.append(fragment);
  applyFilters();
}

const savedOnly = [...savedEntries.values()].filter((entry) => !feedEntries.has(entry.entry_id));
const rows = [...entries, ...savedOnly].map(createRow);
const counts = new Map();
for (const entry of entries) {
  counts.set(entry.category, (counts.get(entry.category) ?? 0) + 1);
}

const buttons = new Map();
const collator = new Intl.Collator("cs");
addFilter(null, "Vše", entries.length);
const savedCount = addFilter(savedFilter, "Na později", savedEntries.size);
for (const category of [...counts.keys()].sort(collator.compare)) {
  addFilter(category, category, counts.get(category));
}

updated.textContent = formatDate.format(buildTime);
document.getElementById("show-usage")?.addEventListener("click", () => {
  document.getElementById("usage-dialog").showModal();
});
search.addEventListener("input", applyFilters);
sortOrder.addEventListener("change", applyOrder);
markRead.addEventListener("click", markNewsAsRead);
window.addEventListener("storage", (event) => {
  if (event.key === readThroughKey || event.key === null) {
    readThrough = loadReadThrough();
    updateReadingProgress();
  }
});
expandAll.addEventListener("click", () => {
  const expand = !rows.some(isExpanded);
  for (const row of rows) setExpanded(row, expand);
  updateExpandButton();
});
applyOrder();

if (rows.length) {
  setInterval(() => {
    for (const row of rows) row.age.textContent = relativeAge(row.timestamp);
  }, 60000);
}
