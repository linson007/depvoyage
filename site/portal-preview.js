// The static portal can only read this bundled Commerce snapshot.
window.commercePortal = (method, args = {}) => {
  const {release, reviews, changes} = window.commerceData;
  const {version, registry, report} = release.policy;
  const {environment, sync_status} = report.publication;
  const cite = (hit) => ({...hit, digest: reviews[hit.path]?.source?.digest});
  switch (method) {
    case "registry":
      return {version, environment, sync_status, paths: report.paths, repositories: registry, source: true, search: true};
    case "file_at": {
      const source = reviews[args.path]?.source;
      if (source && source.digest === args.revision_id) {
        const start = Number.isInteger(args.line) && args.line > 0 ? args.line - 1 : 0;
        return {untrusted_lines: source.untrusted_lines.slice(start)};
      }
      break;
    }
    case "impact_summary": {
      const paths = Array.isArray(args.paths) ? args.paths : [];
      const sample = changes.find(c => c.paths.join("\n") === paths.join("\n"));
      if (sample) return sample.enterprise.report;
      break;
    }
    case "search_code": {
      const term = (typeof args.query === "string" ? args.query : "").trim().toLowerCase();
      const matches = [];
      for (const [path, {source}] of Object.entries(reviews)) {
        if (!source || !term) continue;
        source.untrusted_lines.forEach((text,i) => {
          if (text.toLowerCase().includes(term)) matches.push(cite({path,line:i+1}));
        });
      }
      return {matches};
    }
  }
  throw Error("Choose an indexed Commerce path, such as orders/api.py.");
};
const portalHost = location.protocol === "file:" ? window : window.parent;
window.commercePortal.initialView = new URLSearchParams(portalHost.location.search).get("view");
window.commercePortal.setView = (id, title) => {
  const url = new URL(portalHost.location.href);
  if (id === "registry") url.searchParams.delete("view");
  else url.searchParams.set("view", id);
  portalHost.history.replaceState(portalHost.history.state, "", url);
  document.title = portalHost.document.title = `${title} · Commerce review portal`;
};
