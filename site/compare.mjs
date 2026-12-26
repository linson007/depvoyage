const labels = {
  graphify: "Graphify export",
  repowise: "Repowise export",
  native: "DepVoyage",
  "native+graphify": "DepVoyage + Graphify",
  "native+repowise": "DepVoyage + Repowise",
  combined: "All three",
};

export function compare({ repo }, { exports, modes }, plans) {
  const entries = Object.entries(labels);
  const report = ([mode, name]) => {
    const row = modes[mode];
    const plan = plans[mode];
    const sources = mode === "combined" ? ["native", "graphify", "repowise"] : mode.split("+");
    function edge(id, from, to) {
      const found = row.hits.includes(id);
      const citations = sources.filter(s => modes[s].hits.includes(id))
        .map(s => labels[s].split(" ")[0]).join(" + ");
      return `<li class="${found ? "found" : "missing"}"><span>${from} → ${to}</span>
        <small>${found ? citations : "No match"}</small></li>`;
    }
    return `<section data-result="${mode}" data-summary="${name}, ${row.hits.length} of 6 links, ${row.endpoints} endpoints" ${mode === "combined" ? "" : "hidden"}>
      <div class="lab-title"><h3>${name}</h3><strong>${row.hits.length}/6 links · ${row.endpoints} endpoints</strong></div>
      ${exports[mode] ? `<p><b>Direct export check · ${score(exports[mode])}</b> ${mode === "graphify" ? "selected function calls in graph.json" : "selected contracts in contracts.json"}. The map below checks all six links after import.</p>` : ""}
      <div class="probe-map">
        <ul>${edge(1, "POST /v1/orders/cancel", "cancel()")}</ul>
        <div class="topic">order.cancelled</div>
        <div class="fork">
          <ul>${edge(2, "Event", "listen()")}${edge(4, "listen()", "lookup()")}</ul>
          <ul>${edge(3, "Event", "release()")}${edge(5, "release()", "release_stock()")}${edge(6, "release_stock()", "POST /release")}</ul>
        </div>
      </div>
      ${plan ? `<p><b>Blocked by warehouse policy.</b> Ask Warehouse integrations to review partial releases with Order management.
        ${plan.carrier_check ? "Shipping also reaches the carrier’s /check endpoint. Partial cancellation support remains unconfirmed." : "The trace stops before the carrier’s /check endpoint."}</p>
        <p class="plan-count">${plan.files} files · ${plan.relationships} relationships · ${plan.citations} citations · ${plan.unknowns} open questions</p>`
      : `<p><b>Decision unresolved.</b> ${mode === "graphify" ? "Both function calls appear, including the aliased shipping call." : "The route, shipping subscription and warehouse HTTP call appear."} These links alone leave gaps between the order route and partner APIs. Team ownership and policy require additional evidence.</p>`}
    </section>`;
  };
  const score = checks => checks.filter(Boolean).length + "/" + checks.length;
  return `<main class="wrap comparison-page" id="main">
    <div class="eyebrow">Tool comparison · Five fictional repositories</div>
    <h1>DepVoyage <em>vs</em> Graphify <em>vs</em> Repowise</h1>
    <p class="intro">Which tool can help you review a change? Start with the question you need to answer.</p>
    <div class="choices">
      <div><a href="https://github.com/Graphify-Labs/graphify">Graphify on GitHub ↗</a><p>Explore connections between symbols, documents and subsystems in a knowledge graph.</p></div>
      <div><a href="https://github.com/repowise-dev/repowise">Repowise on GitHub ↗</a><p>Check service contracts and find consumers affected by an API change.</p></div>
      <div><a href="docs.html#quick-start">DepVoyage →</a><p>Trace callers locally or coordinate a release across service owners. <a href="products.html">Compare Teams vs Enterprise →</a></p></div>
    </div>
    <section id="demo">
      <div class="eyebrow">Interactive demo · Recorded results</div>
      <h2>Can a customer cancel one item after payment?</h2>
      <p>Assume the order hasn’t shipped. Switch inputs to see which links DepVoyage finds. Export-only views use only imported relationships. <a href="#benchmarks">Fixture and versions</a> · <a href="#standalone">Direct tool checks ↓</a></p>
      <div class="lab">
        <fieldset class="source-group"><legend class="visually-hidden">Evidence sources</legend>
          <div class="lab-controls">${entries.map(([key, name]) =>
            `<button data-input="${key}" aria-pressed="${key === "combined"}">${name}</button>`).join("")}</div>
        </fieldset>
        <p id="comparison-status" class="visually-hidden" role="status"></p>
        <div>${entries.map(report).join("")}</div>
      </div>
      <p class="note">The diagram shows six selected links. Source names show which inputs found each link independently. Endpoint counts use the full graph from the order route.</p>
    </section>
    <section id="standalone">
      <h2>What each tool found on its own</h2>
      <p>We checked the original exports directly and queried DepVoyage with native facts only. Each check targets the records that tool produces. The denominators differ.</p>
      <div class="table"><table aria-label="Standalone checks"><thead><tr><th>Tool</th><th>Matches</th><th>What we checked</th></tr></thead><tbody>
        <tr><td>Graphify</td><td>${score(exports.graphify)}</td><td>Call edges in graph.json from listen to lookup and release to release_stock.</td></tr>
        <tr><td>Repowise</td><td>${score(exports.repowise)}</td><td>Handler, two event subscriptions and warehouse POST in contracts.json. The warehouse subscription was missing.</td></tr>
        <tr><td>DepVoyage</td><td>${modes.native.hits.length}/6</td><td>All six links above with default parsers. The aliased TypeScript call was missing.</td></tr>
      </tbody></table></div>
    </section>
    <section id="benchmarks">
      <h2>What changes when you combine them?</h2>
      <p>These six runs use the same DepVoyage queries. Graphify adds the call that reveals a fourth endpoint. Repowise confirms three selected links. With both, the plan retains ${plans.combined.citations} citations across ${plans.combined.relationships} relationships.</p>
      <div class="table"><table aria-label="DepVoyage evidence comparison"><thead><tr><th>Input</th><th>Links</th><th>Endpoints</th><th>False links</th><th>Plan citations</th></tr></thead><tbody>
        ${entries.map(([key, label]) => `<tr><td>${label}</td><td>${modes[key].hits.length}/6</td><td>${modes[key].endpoints}</td><td>${modes[key].false_links}/2</td><td>${plans[key]?.citations ?? "—"}</td></tr>`).join("")}
      </tbody></table></div>
      <p class="note">False links count matches against two deliberately incorrect connections. A dash means the native change plan is outside that run’s scope. Zero endpoints means no complete route through the imported links. These results describe this fixture and adapter coverage only.</p>
      <h3>When to combine tools</h3>
      <p>Start with DepVoyage for change reviews. Its optional TypeScript compiler also finds all six links here. Import an existing Graphify graph for additional call evidence or Repowise contracts for independent confirmation. The blocker comes from a reviewed warehouse rule supplied with the fixture.</p>
      <p><a href="providers.html#use-existing-exports">Connect your exports →</a></p>
      <h3>What if cancellation fails?</h3>
      <p>The sample trace records an HTTP 504 from the warehouse. <a href="providers.html#trace-a-failure-back-to-the-order-api">Follow the timeout back to the order API →</a></p>
      <h3>Reproduce the benchmark</h3>
      <p>Graphify 0.9.132 (code only) and Repowise 0.65.0 (mock embeddings, no prose) ran on the same curated Commerce fixture. DepVoyage used language parsers without the optional TypeScript compiler. The <a href="dashboard.html?view=review">Teams dashboard demo</a> uses a smaller Python sample with three services. Its counts differ from this five-repository lab.</p>
      <p><a href="providers.html#reproduce-the-five-repository-lab">Run the lab →</a> · <a href="${repo}/blob/main/benchmarks/comparison.py">Export checks</a> · <a href="providers.html#comparison">Raw results and limitations</a></p>
    </section>
  </main>`;
}
