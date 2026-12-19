(() => {
  "use strict";

  const CY = document.getElementById("cy");
  const SIDE_PANEL = document.getElementById("side-panel");
  const SIDE_CONTENT = document.querySelector(".side-panel-content");
  const CLOSE_PANEL = document.getElementById("close-panel");
  const VIEW_SELECT = document.getElementById("view-select");
  const TYPE_FILTER = document.getElementById("type-filter");
  const ENTITY_TYPE_FILTER = document.getElementById("entity-type-filter");
  const COMMUNITY_FILTER = document.getElementById("community-filter");
  const DOC_FILTER = document.getElementById("doc-filter");
  const LIMIT_INPUT = document.getElementById("limit-input");
  const GRAPH_SEARCH = document.getElementById("graph-search");
  const GRAPH_LEGEND = document.getElementById("graph-legend");
  const GRAPH_STATUS = document.getElementById("graph-status");

  if (!CY) return;

  let cy = null;
  let currentNodes = [];
  let currentEdges = [];
  let currentView = "citation";
  let highlightMode = false;

  const COMMUNITY_PALETTE = [
    "#1f77b4", "#ff7f0e", "#2ca02c", "#d62728", "#9467bd",
    "#8c564b", "#e377c2", "#7f7f7f", "#bcbd22", "#17becf",
    "#aec7e8", "#ffbb78", "#98df8a", "#ff9896", "#c5b0d5",
  ];

  const EDGE_TYPES = new Set([
    "AMENDS", "SUPERSEDES", "APPLIES_TO_HSN", "CITES", "EFFECTIVE_FROM",
  ]);

  function showStatus(message, isError = false) {
    GRAPH_STATUS.textContent = message;
    GRAPH_STATUS.style.background = isError ? "#fff0f0" : "#f0f8ff";
    GRAPH_STATUS.style.borderColor = isError ? "#cc0000" : "#0000cc";
    GRAPH_STATUS.style.display = "block";
  }

  function hideStatus() {
    GRAPH_STATUS.style.display = "none";
  }

  function buildLegend(legendData) {
    GRAPH_LEGEND.innerHTML = "";
    if (!legendData || Object.keys(legendData).length === 0) return;

    const entries = Object.entries(legendData);
    const edgeEntries = entries.filter(([label]) => EDGE_TYPES.has(label));
    const entityEntries = entries.filter(([label]) => !EDGE_TYPES.has(label));

    function appendGroup(title, items, isEdge) {
      if (items.length === 0) return;
      const group = document.createElement("div");
      group.className = "graph-legend-group";
      if (title) {
        const heading = document.createElement("span");
        heading.className = "graph-legend-title";
        heading.textContent = title;
        group.append(heading);
      }
      items.forEach(([label, color]) => {
        const item = document.createElement("span");
        item.className = "graph-legend-item";

        const swatch = document.createElement("span");
        if (isEdge) {
          swatch.className = "graph-legend-line";
          swatch.style.borderTopColor = color;
        } else {
          swatch.className = "graph-legend-swatch";
          swatch.style.background = color;
        }

        const text = document.createTextNode(label);
        item.append(swatch, text);
        group.append(item);
      });
      GRAPH_LEGEND.append(group);
    }

    if (edgeEntries.length > 0) {
      appendGroup("Entities", entityEntries, false);
      appendGroup("Edges", edgeEntries, true);
    } else {
      appendGroup(null, entityEntries, false);
    }
  }

  function initCytoscape(elements) {
    if (cy) {
      cy.destroy();
    }

    cy = cytoscape({
      container: CY,
      elements,
      style: [
        {
          selector: "node",
          style: {
            label: "data(label)",
            "font-size": "10px",
            "font-family": "inherit",
            "text-valign": "bottom",
            "text-halign": "center",
            "text-wrap": "wrap",
            "text-max-width": "120px",
            "background-color": "data(color)",
            "border-width": 1.5,
            "border-color": "#333",
            width: "mapData(logDegree, 0, 3, 12, 55)",
            height: "mapData(logDegree, 0, 3, 12, 55)",
            "overlay-padding": "4px",
          },
        },
        {
          selector: "node.highlighted",
          style: {
            "border-width": 3,
            "border-color": "#ffd700",
            "z-index": 999,
          },
        },
        {
          selector: "node.dimmed",
          style: {
            opacity: 0.15,
          },
        },
        {
          selector: "edge",
          style: {
            width: "mapData(weight, 1, 5, 1, 4)",
            "line-color": "data(color)",
            "target-arrow-shape": "triangle",
            "target-arrow-color": "data(color)",
            "curve-style": "bezier",
            opacity: 0.7,
          },
        },
        {
          selector: "edge.dimmed",
          style: {
            opacity: 0.05,
          },
        },
      ],
      layout: {
        name: "cose",
        animate: false,
        nodeDimensionsIncludeLabels: true,
        padding: 20,
        idealEdgeLength: 100,
        nodeRepulsion: 4000,
        edgeElasticity: 100,
        nestingFactor: 1.2,
        gravity: 50,
        numIter: 1000,
        tile: true,
        tilt: 0,
        randomize: false,
      },
      minZoom: 0.1,
      maxZoom: 3,
      zoomingEnabled: true,
      userZoomingEnabled: true,
      pan: { x: 0, y: 0 },
      boxSelectionEnabled: true,
      selectionType: "single",
    });

    cy.on("tap", "node", (evt) => {
      const node = evt.target;
      showSidePanel("node", node.data());
    });

    cy.on("tap", "edge", (evt) => {
      const edge = evt.target;
      showSidePanel("edge", edge.data());
    });

    cy.on("tap", (evt) => {
      if (evt.target === cy) {
        hideSidePanel();
      }
    });

    cy.on("mouseover", "node", (evt) => {
      const node = evt.target;
      node.popper = showTooltip(node);
    });

    cy.on("mouseout", "node", (evt) => {
      const node = evt.target;
      if (node.popper) {
        node.popper.destroy();
        node.popper = null;
      }
    });
  }

  function showTooltip(node) {
    const data = node.data();
    const div = document.createElement("div");
    div.style.cssText = `
      position: absolute;
      background: var(--paper);
      border: 1px solid var(--line);
      padding: 0.5rem;
      font-size: 0.75rem;
      max-width: 200px;
      z-index: 1000;
      pointer-events: none;
      box-shadow: 0 2px 8px rgba(0,0,0,0.15);
    `;
    div.innerHTML = `
      <strong>${escapeHtml(data.label)}</strong><br>
      Type: ${escapeHtml(data.type)}<br>
      ${data.community !== null && data.community !== undefined ? `Community: ${data.community}<br>` : ""}
      Degree: ${data.degree || 0}
    `;
    document.body.appendChild(div);

    const pos = node.renderedPosition();
    const w = div.offsetWidth;
    const h = div.offsetHeight;
    div.style.left = (pos.x - w / 2) + "px";
    div.style.top = (pos.y - h - 10) + "px";

    return {
      destroy() {
        div.remove();
      },
    };
  }

  function escapeHtml(text) {
    if (!text) return "";
    return String(text)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#039;");
  }

  function showSidePanel(kind, data) {
    SIDE_PANEL.classList.add("open");
    let html = "";

    if (kind === "node") {
      // Show immediate data, then fetch detailed passages
      html = `
        <h4>${escapeHtml(data.label)}</h4>
        <dl class="panel-meta">
          <dt>Type</dt><dd>${escapeHtml(data.type)}</dd>
          ${data.community !== null && data.community !== undefined ? `<dt>Community</dt><dd>${data.community}</dd>` : ""}
          <dt>Degree</dt><dd>${data.degree || 0}</dd>
          ${data.doc_id ? `<dt>Doc ID</dt><dd>${escapeHtml(data.doc_id)}</dd>` : ""}
          ${data.summary ? `<dt>Summary</dt><dd>${escapeHtml(data.summary)}</dd>` : ""}
        </dl>
        <div id="passages-loading" class="loading">Loading passages…</div>
        <div id="passages-container"></div>
      `;
      SIDE_CONTENT.innerHTML = html;

      // Fetch detailed passages
      fetch(`/api/graph/node/${encodeURIComponent(data.id)}`)
        .then((r) => r.json())
        .then((payload) => {
          const loading = document.getElementById("passages-loading");
          if (loading) loading.remove();

          const container = document.getElementById("passages-container");
          if (!container) return;

          if (payload.detail) {
            container.innerHTML = `<p class="error">Error: ${escapeHtml(payload.detail)}</p>`;
            return;
          }

          const passages = payload.passages || [];
          if (passages.length === 0) {
            container.innerHTML = `<p class="no-passages">No supporting passages found.</p>`;
            return;
          }

          let passagesHtml = `<h4>Supporting Passages (${passages.length})</h4>`;
          passages.forEach((p, i) => {
            const quote = escapeHtml(p.quote || "");
            const offsets = p.start_offset !== undefined && p.end_offset !== undefined
              ? ` (chars ${p.start_offset}–${p.end_offset})`
              : "";
            passagesHtml += `
              <details class="passage-panel" ${i === 0 ? "open" : ""}>
                <summary>
                  <span class="citation-index">[${i + 1}]</span>
                  ${escapeHtml(p.doc_id || "unknown")}
                  ${p.chunk_id !== undefined ? ` · chunk ${p.chunk_id}` : ""}
                  ${offsets}
                </summary>
                <p class="evidence-text">${quote}</p>
                <p class="metadata">
                  ${p.court ? `${escapeHtml(p.court)} ` : ""}
                  ${p.year ? `(${p.year}) ` : ""}
                  ${p.source_url ? `<a href="${escapeHtml(p.source_url)}" class="citation-link">Open source</a>` : ""}
                </p>
              </details>
            `;
          });
          container.innerHTML = passagesHtml;
        })
        .catch((err) => {
          const loading = document.getElementById("passages-loading");
          if (loading) loading.remove();
          const container = document.getElementById("passages-container");
          if (container) {
            container.innerHTML = `<p class="error">Failed to load passages: ${escapeHtml(err.message)}</p>`;
          }
        });

    } else if (kind === "edge") {
      html = `
        <h4>${escapeHtml(data.type)}</h4>
        <dl class="panel-meta">
          <dt>Source</dt><dd>${escapeHtml(data.source)}</dd>
          <dt>Target</dt><dd>${escapeHtml(data.target)}</dd>
          <dt>Weight</dt><dd>${data.weight || 1}</dd>
          ${data.support_count ? `<dt>Support Count</dt><dd>${data.support_count}</dd>` : ""}
          ${data.evidence_text ? `<dt>Evidence</dt><dd class="evidence-text">${escapeHtml(data.evidence_text)}</dd>` : ""}
        </dl>
      `;
      SIDE_CONTENT.innerHTML = html;
    }
  }

  function hideSidePanel() {
    SIDE_PANEL.classList.remove("open");
  }

  function applyFilters() {
    if (!cy) return;

    const searchTerm = GRAPH_SEARCH.value.toLowerCase().trim();

    if (searchTerm) {
      highlightMode = true;
      cy.nodes().forEach((node) => {
        const label = (node.data("label") || "").toLowerCase();
        const type = (node.data("type") || "").toLowerCase();
        const matches = label.includes(searchTerm) || type.includes(searchTerm);
        if (matches) {
          node.removeClass("dimmed").addClass("highlighted");
        } else {
          node.removeClass("highlighted").addClass("dimmed");
        }
      });
      cy.edges().forEach((edge) => {
        const src = edge.source();
        const tgt = edge.target();
        if (src.hasClass("dimmed") || tgt.hasClass("dimmed")) {
          edge.addClass("dimmed");
        } else {
          edge.removeClass("dimmed");
        }
      });
    } else {
      highlightMode = false;
      cy.nodes().removeClass("highlighted dimmed");
      cy.edges().removeClass("dimmed");
    }
  }

  async function fetchGraph(view, params = {}) {
    showStatus("Loading graph…");
    try {
      const searchParams = new URLSearchParams({ view, ...params });
      const response = await fetch(`/api/graph/full?${searchParams.toString()}`);
      const payload = await response.json();

      if (payload.degraded) {
        showStatus(payload.warnings?.[0] || "Graph unavailable", true);
        return;
      }

      if (payload.truncated && payload.suggest) {
        showStatus(`Showing ${payload.node_count} of 500+ nodes. Use filters to narrow.`, false);
      } else {
        hideStatus();
      }

      const legend = payload.legend || {};
      const elements = [
        ...payload.nodes.map((n) => ({
          group: "nodes",
          data: {
            id: n.id,
            label: n.label,
            type: n.type,
            degree: n.degree || 0,
            community: n.community ?? null,
            doc_id: n.doc_id ?? null,
            summary: n.summary ?? null,
            color: n.color || (n.community !== null && n.community !== undefined ? COMMUNITY_PALETTE[n.community % COMMUNITY_PALETTE.length] : "#7f7f7f"),
            logDegree: Math.log10((n.degree || 1) + 1),
          },
        })),
        ...payload.edges.map((e) => ({
          group: "edges",
          data: {
            id: e.id,
            source: e.source,
            target: e.target,
            type: e.type,
            weight: e.weight || 1,
            support_count: e.support_count ?? 1,
            evidence_text: e.evidence_text ?? null,
            color: legend[e.type] || "#999",
          },
        })),
      ];

      initCytoscape(elements);
      buildLegend(payload.legend);

      if (payload.suggest) {
        populateSuggestFilters(payload.suggest);
      }
    } catch (err) {
      showStatus("Failed to load graph: " + err.message, true);
    }
  }

  function populateSuggestFilters(suggest) {
    if (suggest.available_types && TYPE_FILTER) {
      TYPE_FILTER.innerHTML = "";
      suggest.available_types.forEach((t) => {
        const opt = document.createElement("option");
        opt.value = t;
        opt.textContent = t;
        opt.selected = true;
        TYPE_FILTER.append(opt);
      });
    }
    if (suggest.available_communities && COMMUNITY_FILTER) {
      COMMUNITY_FILTER.innerHTML = '<option value="">All Communities</option>';
      suggest.available_communities.forEach((c) => {
        const opt = document.createElement("option");
        opt.value = c;
        opt.textContent = `Community ${c}`;
        COMMUNITY_FILTER.append(opt);
      });
    }
  }

  function getActiveFilters() {
    const params = { limit: parseInt(LIMIT_INPUT.value) || 500 };

    if (TYPE_FILTER && TYPE_FILTER.style.display !== "none") {
      const selected = Array.from(TYPE_FILTER.selectedOptions).map((o) => o.value);
      if (selected.length > 0 && selected.length < TYPE_FILTER.options.length) {
        params.types = selected.join(",");
      }
    }
    if (ENTITY_TYPE_FILTER && ENTITY_TYPE_FILTER.style.display !== "none") {
      const selected = Array.from(ENTITY_TYPE_FILTER.selectedOptions).map((o) => o.value);
      if (selected.length > 0 && selected.length < ENTITY_TYPE_FILTER.options.length) {
        params.types = selected.join(",");
      }
    }
    if (COMMUNITY_FILTER && COMMUNITY_FILTER.style.display !== "none") {
      const val = COMMUNITY_FILTER.value;
      if (val) params.community = parseInt(val, 10);
    }
    if (DOC_FILTER && DOC_FILTER.style.display !== "none") {
      const val = DOC_FILTER.value.trim();
      if (val) params.doc = val;
    }

    return params;
  }

  function updateViewVisibility() {
    const view = VIEW_SELECT.value;
    currentView = view;

    const isCitation = view === "citation";
    const isEntity = view === "entity";
    const isCommunity = view === "community";

    TYPE_FILTER.style.display = isCitation ? "flex" : "none";
    DOC_FILTER.style.display = isCitation ? "flex" : "none";
    ENTITY_TYPE_FILTER.style.display = (isEntity || isCommunity) ? "flex" : "none";
    COMMUNITY_FILTER.style.display = isCommunity ? "flex" : "none";
  }

  VIEW_SELECT.addEventListener("change", () => {
    updateViewVisibility();
    fetchGraph(VIEW_SELECT.value, getActiveFilters());
  });

  [TYPE_FILTER, ENTITY_TYPE_FILTER, COMMUNITY_FILTER].forEach((el) => {
    if (el) {
      el.addEventListener("change", () => {
        fetchGraph(VIEW_SELECT.value, getActiveFilters());
      });
    }
  });

  if (DOC_FILTER) {
    let debounceTimer;
    DOC_FILTER.addEventListener("input", () => {
      clearTimeout(debounceTimer);
      debounceTimer = setTimeout(() => {
        fetchGraph(VIEW_SELECT.value, getActiveFilters());
      }, 300);
    });
  }

  if (LIMIT_INPUT) {
    LIMIT_INPUT.addEventListener("change", () => {
      fetchGraph(VIEW_SELECT.value, getActiveFilters());
    });
  }

  if (GRAPH_SEARCH) {
    GRAPH_SEARCH.addEventListener("input", applyFilters);
  }

  CLOSE_PANEL.addEventListener("click", hideSidePanel);

  // Keyboard: Escape to close panel
  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape") hideSidePanel();
  });

  // Initial load
  updateViewVisibility();
  fetchGraph(currentView, getActiveFilters());
})();