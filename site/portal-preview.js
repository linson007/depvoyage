// The static portal can only read this bundled Commerce snapshot.
window.commercePortal = (method, args) => {
  const {release, reviews, changes} = window.commerceData;
  const {version, registry, report} = release.policy;
  const {environment, sync_status} = report.publication;
  const cite = (hit) => ({...hit, digest: reviews[hit.path]?.source?.digest});
  switch (method) {
    case "registry":
      return {version, environment, sync_status, paths: report.paths, repositories: registry, source: true, search: true};
    case "file_at": {
      const source = reviews[args.path]?.source;
      if (source && source.digest === args.revision_id)
        return {untrusted_lines: source.untrusted_lines.slice(args.line - 1)};
      break;
    }
    case "impact_summary": {
      const sample = changes.find(c => c.paths.join("\n") === args.paths.join("\n"));
      if (sample) return sample.enterprise.report;
      break;
    }
    case "search_code": {
      const term = args.query.trim().toLowerCase();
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
