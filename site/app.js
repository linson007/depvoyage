const one = (selector) => document.querySelector(selector);
const all = (selector) => document.querySelectorAll(selector);

for (const toggle of all("button[aria-controls]")) {
  const menu = document.getElementById(toggle.getAttribute("aria-controls"));
  const setOpen = (open) => {
    menu.classList.toggle("open", open);
    toggle.setAttribute("aria-expanded", String(open));
  };
  toggle.onclick = () => setOpen(!menu.classList.contains("open"));
  menu.addEventListener("click", (event) => {
    if (event.target.closest("a")) setOpen(false);
  });
  if (menu.id !== "primary") continue;
  document.addEventListener("click", (event) => {
    if (!menu.contains(event.target) && !toggle.contains(event.target)) setOpen(false);
  });
  document.addEventListener("keydown", (event) => {
    if (event.key === "Escape" && !one("dialog").open && menu.classList.contains("open")) {
      setOpen(false);
      toggle.focus();
    }
  });
}
for (const node of all(".stepnode")) {
  node.onclick = () => {
    for (const item of all(".stepnode")) item.setAttribute("aria-pressed", String(item === node));
    one(".caption").textContent = node.dataset.caption;
  };
}
for (const block of all("pre:has(> code)")) {
  const button = document.createElement("button");
  button.textContent = "Copy";
  button.className = "copy";
  button.onclick = async () => {
    try {
      await navigator.clipboard.writeText(block.querySelector("code").textContent);
      button.textContent = "Copied";
    } catch {
      const range = document.createRange();
      range.selectNodeContents(block.querySelector("code"));
      const selection = window.getSelection();
      selection.removeAllRanges();
      selection.addRange(range);
      button.textContent = "Selected";
    }
    setTimeout(() => (button.textContent = "Copy"), 1800);
  };
  block.prepend(button);
}
const dialog = one("dialog");
const input = one("dialog input");
const results = one(".results");
const searchButton = one(".search");
const searchStatus = one(".search-status");
const searchable = text => text.toLowerCase().replace(/[_\s-]+/g, " ").trim();
function matches(rawQuery) {
  const flagPattern = /(?:^|\s)--[\w-]+/g;
  const flags = (rawQuery.match(flagPattern) ?? []).map(searchable);
  const query = searchable(rawQuery.replace(flagPattern, " "));
  if (!query && !flags.length) return [];
  const words = query ? query.split(" ") : [];
  const ranked = [];
  for (const entry of window.siteSearch.entries) {
    const [title, group, , fields = ""] = entry;
    // Explicit flags and arguments match from the start of an indexed field.
    const keys = flags.length ? fields.split(/\s+/).map(searchable) : [];
    if (!flags.every(flag => keys.some(key => key.startsWith(flag)))) continue;
    const name = searchable(title);
    const category = searchable(group);
    const includesWords = text => words.every(word => text.includes(word));
    if (!includesWords(`${name} ${category} ${searchable(fields)}`)) continue;
    const rank = !query ? 0
      : name === query ? 4
      : name.includes(query) ? 3
      : includesWords(name) ? 2
      : includesWords(category) ? 1 : 0;
    const exactFlags = flags.filter(flag => keys.includes(flag)).length;
    ranked.push({ entry, rank, exactFlags });
  }
  return ranked.sort((a, b) => b.rank - a.rank || b.exactFlags - a.exactFlags).map(result => result.entry);
}
function filter() {
  const query = input.value.trim();
  const entries = query ? matches(query) : window.siteSearch.suggested;
  results.replaceChildren();
  for (const [title, group, url] of entries) {
    const link = document.createElement("a");
    link.href = url;
    link.textContent = title;
    const subtitle = document.createElement("small");
    subtitle.textContent = group;
    link.append(subtitle);
    link.onclick = () => dialog.close();
    results.append(link);
  }
  const count = entries.length;
  searchStatus.textContent = !query ? "Popular destinations"
    : count ? `${count} ${count === 1 ? "result" : "results"}`
    : "No matches. Try a guide title, tool name or flag.";
  results.scrollTop = 0;
}
searchButton.onclick = () => {
  input.value = "";
  filter();
  dialog.showModal();
  input.focus();
};
document.addEventListener("keydown", (event) => {
  if (event.key === "/" && !dialog.open && !event.metaKey && !event.ctrlKey && !event.altKey &&
      !event.target.closest("input, textarea, select, [contenteditable]")) {
    event.preventDefault();
    searchButton.click();
  }
});
one(".close-search").onclick = () => dialog.close();
input.oninput = filter;
input.onkeydown = (event) => {
  if (event.key === "Enter" || event.key === "ArrowDown") {
    event.preventDefault();
    if (event.key === "Enter") results.firstElementChild?.click();
    else results.firstElementChild?.focus();
  }
};
results.onkeydown = (event) => {
  const targets = {
    ArrowDown: event.target.nextElementSibling,
    ArrowUp: event.target.previousElementSibling ?? input,
    Home: results.firstElementChild,
    End: results.lastElementChild,
  };
  if (!Object.hasOwn(targets, event.key)) return;
  event.preventDefault();
  targets[event.key]?.focus();
};
dialog.onclick = (event) => {
  if (event.target === dialog) dialog.close();
};
one(".compact-toc")?.addEventListener("click", (event) => {
  if (event.target.closest("a")) event.currentTarget.open = false;
});
function reveal() {
  let id;
  try {
    id = decodeURIComponent(location.hash.slice(1));
  } catch {
    return;
  }
  const heading = document.getElementById(id);
  const container = heading?.closest("details:not([open])");
  if (!container) return;
  container.open = true;
  heading.scrollIntoView();
}
window.addEventListener("hashchange", reveal);
reveal();
const toc = [...all('.toc a[href^="#"]')].map(link => ({
  link, heading: document.getElementById(decodeURIComponent(link.hash.slice(1))),
}));
if (toc.length) {
  const markCurrent = () => {
    let active;
    for (const entry of toc) {
      const heading = entry.heading;
      if (heading?.getClientRects().length && heading.getBoundingClientRect().top <= 140) active = entry;
    }
    for (const entry of toc) {
      if (entry === active) entry.link.setAttribute("aria-current", "location");
      else entry.link.removeAttribute("aria-current");
    }
  };
  window.addEventListener("scroll", markCurrent, { passive: true });
  window.addEventListener("resize", markCurrent);
  markCurrent();
}
if (window.mermaid) {
  mermaid.initialize({
    startOnLoad: false,
    securityLevel: "strict",
    theme: "base",
    themeVariables: {
      fontFamily: "Manrope, sans-serif",
      primaryColor: "#efedff",
      primaryTextColor: "#232443",
      primaryBorderColor: "#9383ee",
      lineColor: "#7163bf",
      secondaryColor: "#dbf6ee",
      tertiaryColor: "#f3f3f7",
    },
  });
  document.fonts.ready.then(async () => {
    await mermaid.run({ querySelector: ".mermaid" });
    for (const diagram of all(".diagram")) {
      const zoom = document.createElement("button");
      zoom.className = "zoom";
      zoom.textContent = "Enlarge diagram";
      zoom.setAttribute("aria-pressed", "false");
      zoom.onclick = () => {
        const large = diagram.classList.toggle("large");
        zoom.textContent = large ? "Fit diagram" : "Enlarge diagram";
        zoom.setAttribute("aria-pressed", String(large));
      };
      diagram.before(zoom);
    }
  }).catch(() => {
    for (const diagram of all(".diagram:not(:has(svg g))")) {
      const fallback = document.createElement("p");
      fallback.textContent = "This diagram could not be rendered.";
      diagram.replaceChildren(fallback);
    }
  });
}

const comparison = one(".integrations");
if (comparison) {
  const selected = () => {
    const sources = [...comparison.querySelectorAll("input:checked")].map((el) => el.id);
    const mode = sources.length === 2 ? "combined" : ["native", ...sources].join("+");
    for (const result of comparison.querySelectorAll("[data-mode]"))
      result.hidden = result.dataset.mode !== mode;
  };
  comparison.addEventListener("change", selected);
  window.addEventListener("pageshow", selected);
  selected();
}

for (const button of all(".lab-controls button")) {
  button.onclick = () => {
    for (const item of all(".lab-controls button"))
      item.setAttribute("aria-pressed", String(item === button));
    for (const result of all("[data-result]"))
      result.hidden = result.dataset.result !== button.dataset.input;
    const result = one("[data-result]:not([hidden])");
    one("#comparison-status").textContent = result?.dataset.summary ?? "";
  };
}
