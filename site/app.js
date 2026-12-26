const one = (selector) => document.querySelector(selector);
const all = (selector) => document.querySelectorAll(selector);

for (const toggle of all("button[aria-controls]")) {
  const menu = document.getElementById(toggle.getAttribute("aria-controls"));
  menu.addEventListener("click", (event) => {
    if (event.target.closest("a") && menu.classList.contains("open")) toggle.click();
  });
  toggle.onclick = () => {
    const open = menu.classList.toggle("open");
    toggle.setAttribute("aria-expanded", String(open));
  };
}
for (const node of all(".stepnode")) {
  node.onclick = () => {
    for (const item of all(".stepnode")) item.setAttribute("aria-pressed", String(item === node));
    one(".caption").textContent = node.dataset.caption;
  };
}
one(".stepnode[aria-pressed=true]")?.click();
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
const searchable = text => text.toLowerCase().replace(/[_\s-]+/g, " ").trim();
function filter() {
  const query = searchable(input.value);
  const flag = input.value.trim().startsWith("--");
  const words = query.split(/\s+/);
  results.replaceChildren();
  for (const [title, group, url, fields = ""] of window.sections) {
    if (flag && !searchable(fields).includes(query)) continue;
    const name = searchable(title);
    const text = name + " " + searchable(group + " " + fields);
    if (!words.every((word) => text.includes(word))) continue;
    const link = document.createElement("a");
    link.href = url;
    link.textContent = title;
    const subtitle = document.createElement("small");
    subtitle.textContent = group;
    link.append(subtitle);
    link.onclick = () => dialog.close();
    if (name === query) results.prepend(link);
    else results.append(link);
  }
  const count = results.children.length;
  one(".search-status").textContent = count
    ? `${count} ${count === 1 ? "result" : "results"}`
    : "No matches. Try “gateway” or “impact”.";
  results.scrollTop = 0;
}
one(".search").onclick = () => {
  input.value = "";
  filter();
  dialog.showModal();
  input.focus();
};
document.addEventListener("keydown", (event) => {
  if (event.key === "/" && !dialog.open && !event.metaKey && !event.ctrlKey) {
    event.preventDefault();
    one(".search").click();
  }
});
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
function reveal() {
  const heading = document.getElementById(decodeURIComponent(location.hash.slice(1)));
  if (heading?.closest("details")) {
    heading.closest("details").open = true;
    heading.scrollIntoView();
  }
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
