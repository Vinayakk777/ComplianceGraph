(() => {
  "use strict";

  const history = document.getElementById("chat-history");
  const form = document.getElementById("chat-form");
  const input = document.getElementById("chat-input");
  const sendButton = document.getElementById("chat-send");
  const status = document.getElementById("chat-status");

  if (!history || !form || !input || !sendButton || !status) {
    return;
  }

  const ABSTAIN_REASONS = {
    no_evidence: "The agent did not retrieve a passage that supports an answer.",
    no_retrieved_passages:
      "The agent did not retrieve a passage that supports an answer.",
    unresolved_citation:
      "A citation in the question could not be resolved to a document in this corpus.",
    insufficient_support:
      "The retrieved passages did not provide strong enough support for an answer.",
    low_term_coverage:
      "The retrieved passages did not share enough of the question's key terms.",
    no_citable_passages:
      "The retrieved passages could not be tied to a citable source.",
    conflicting_passages:
      "The retrieved passages conflicted, so the agent declined to choose one.",
    planner_error:
      "The planner failed before it could complete a grounded answer.",
    max_steps:
      "The agent reached its step limit before it found sufficient evidence.",
  };

  let busy = false;
  let messageSequence = 0;

  function element(tagName, className, text) {
    const node = document.createElement(tagName);
    if (className) {
      node.className = className;
    }
    if (text !== undefined) {
      node.textContent = text;
    }
    return node;
  }

  function scrollToBottom() {
    history.scrollTop = history.scrollHeight;
  }

  function resizeInput() {
    input.style.height = "auto";
    input.style.height = `${Math.min(input.scrollHeight, 128)}px`;
  }

  function setBusy(value) {
    busy = value;
    input.disabled = value;
    sendButton.disabled = value;
    sendButton.textContent = value ? "Thinking…" : "Send";
  }

  function statusBadge(value) {
    const badge = element("span", "status-badge", value);
    badge.classList.add(
      `status-${String(value).replace(/[^a-z0-9_-]/gi, "").toLowerCase()}`,
    );
    return badge;
  }

  function plannerBadge(llmUsed) {
    const badge = element(
      "span",
      "planner-badge",
      llmUsed ? "Groq planner" : "Heuristic planner",
    );
    badge.classList.add(
      llmUsed ? "planner-badge-llm" : "planner-badge-heuristic",
    );
    badge.title = llmUsed
      ? "Tool selection came from the Groq language model."
      : "Tool selection came from the deterministic fallback; no LLM was used.";
    return badge;
  }

  function appendUserMessage(text) {
    const wrap = element("div", "chat-message chat-message-user");
    wrap.append(element("p", "chat-role", "You"));
    const bubble = element("div", "chat-bubble chat-bubble-user");
    bubble.append(element("p", "chat-answer-text", text));
    wrap.append(bubble);
    history.append(wrap);
    scrollToBottom();
  }

  function newAgentMessage() {
    const wrap = element("div", "chat-message chat-message-agent");
    wrap.append(element("p", "chat-role", "LexGraph agent"));
    const bubble = element("div", "chat-bubble chat-bubble-agent");
    wrap.append(bubble);
    history.append(wrap);
    return { wrap, bubble };
  }

  function appendTyping() {
    const { wrap, bubble } = newAgentMessage();
    wrap.id = "chat-typing";
    bubble.classList.add("chat-typing-bubble");

    const label = element("span", "chat-typing-label", "Retrieving evidence");
    const dots = element("span", "chat-typing-dots");
    dots.setAttribute("aria-hidden", "true");
    for (let index = 0; index < 3; index += 1) {
      dots.append(element("span", "typing-dot"));
    }
    bubble.append(label, dots);
    scrollToBottom();
  }

  function removeTyping() {
    const typing = document.getElementById("chat-typing");
    if (typing) {
      typing.remove();
    }
  }

  function markerButton(number, messageId) {
    const button = document.createElement("button");
    button.type = "button";
    button.className = "citation-marker";
    button.textContent = `[${number}]`;
    button.setAttribute("aria-label", `Show source ${number}`);
    button.addEventListener("click", () => {
      const panel = document.getElementById(
        `chat-citation-${messageId}-${number}`,
      );
      if (!panel) {
        return;
      }
      panel.open = true;
      panel.scrollIntoView({ behavior: "smooth", block: "nearest" });
      const summary = panel.querySelector("summary");
      if (summary) {
        summary.focus({ preventScroll: true });
      }
    });
    return button;
  }

  const SENTENCE_ABBREVIATIONS = new Set([
    "art",
    "cf",
    "co",
    "dr",
    "eg",
    "hon",
    "ie",
    "inc",
    "ltd",
    "mr",
    "mrs",
    "ms",
    "no",
    "sec",
    "v",
  ]);

  function firstSentences(text, maximumCharacters = 200) {
    const source = String(text || "").trim();
    if (!source) {
      return "";
    }

    const fragments = source.match(/[^.!?]+[.!?]+(?=\s|$)/g) || [];
    const sentences = [];
    let prefix = "";

    fragments.forEach((fragment) => {
      const cleaned = fragment.trim();
      if (!cleaned) {
        return;
      }

      const tail = cleaned
        .replace(/[.!?]+$/, "")
        .split(/\s+/)
        .pop()
        .toLowerCase();
      const isEnumeration = /^(?:\d+|[A-Z])\.$/.test(cleaned);
      if (isEnumeration || SENTENCE_ABBREVIATIONS.has(tail)) {
        prefix = prefix ? `${prefix} ${cleaned}` : cleaned;
        return;
      }

      sentences.push(prefix ? `${prefix} ${cleaned}` : cleaned);
      prefix = "";
    });

    if (prefix) {
      sentences.push(prefix);
    }
    if (!sentences.length) {
      return source;
    }

    let snippet = sentences[0];
    if (
      sentences[1] &&
      snippet.length + 1 + sentences[1].length <= maximumCharacters
    ) {
      snippet = `${snippet} ${sentences[1]}`;
    }
    return snippet;
  }

  function topCitationIndex(citations) {
    let bestIndex = 0;
    let bestScore = Number.NEGATIVE_INFINITY;

    citations.forEach((citation, index) => {
      const score = Number(citation.score);
      if (Number.isFinite(score) && score > bestScore) {
        bestScore = score;
        bestIndex = index;
      }
    });

    return bestIndex;
  }

  function appendAnswerSection(container, answer, citations, messageId) {
    const section = element("div", "chat-answer-section");
    const citationList = Array.isArray(citations) ? citations : [];
    const topIndex = topCitationIndex(citationList);
    const topCitation = citationList[topIndex] || null;

    const heading = element("div", "chat-section-heading");
    heading.append(element("p", "chat-panel-label", "Answer"));
    if (topCitation) {
      heading.append(element("span", "chat-excerpt-badge", "Excerpt"));
    }
    section.append(heading);

    const topPassage = topCitation
      ? String(topCitation.text || "").trim()
      : String(answer || "").trim();
    const snippet = firstSentences(topPassage);
    const paragraph = element("p", "chat-answer-snippet");

    if (!snippet) {
      paragraph.textContent = "The agent returned an empty answer.";
    } else {
      paragraph.append(document.createTextNode(snippet));
      citationList.forEach((_citation, index) => {
        paragraph.append(document.createTextNode(" "));
        paragraph.append(markerButton(index + 1, messageId));
      });
    }

    section.append(paragraph);

    if (topCitation) {
      section.append(
        element(
          "p",
          "chat-excerpt-note",
          "Excerpt from the top-ranked passage. The complete, unedited passage is shown under Sources.",
        ),
      );
    }

    container.append(section);
  }

  function appendCitations(container, citations, messageId) {
    if (!Array.isArray(citations) || citations.length === 0) {
      return;
    }

    const block = element("div", "chat-citations");
    block.append(element("p", "chat-panel-label", "Sources"));

    citations.forEach((citation, index) => {
      const panel = document.createElement("details");
      panel.className = "citation-panel";
      panel.id = `chat-citation-${messageId}-${index + 1}`;

      const summary = document.createElement("summary");
      const docId = citation.doc_id || "unknown source";
      summary.append(
        element("span", "citation-index", `[${index + 1}]`),
        document.createTextNode(" "),
        element("span", "citation-title", docId),
      );
      if (citation.chunk_id !== undefined && citation.chunk_id !== null) {
        summary.append(
          document.createTextNode(" · "),
          element("span", "citation-chunk", `chunk ${citation.chunk_id}`),
        );
      }
      panel.append(summary);

      const passage = element(
        "p",
        "passage citation-source-text",
        citation.text || "Passage text unavailable.",
      );
      panel.append(passage);

      const metadata = [];
      if (
        citation.char_start !== undefined &&
        citation.char_end !== undefined
      ) {
        metadata.push(`chars ${citation.char_start}–${citation.char_end}`);
      }
      if (citation.score !== undefined && citation.score !== null) {
        metadata.push(`support ${Number(citation.score).toFixed(3)}`);
      }
      if (metadata.length) {
        panel.append(element("p", "metadata", metadata.join(" · ")));
      }

      if (typeof citation.url === "string" && citation.url.startsWith("/")) {
        const link = document.createElement("a");
        link.className = "citation-link";
        link.href = citation.url;
        link.textContent = "Open source passage";
        panel.append(link);
      }

      block.append(panel);
    });

    container.append(block);
  }

  function appendReasoning(wrap, steps, messageId) {
    if (!Array.isArray(steps) || steps.length === 0) {
      return;
    }

    const panelId = `chat-reasoning-${messageId}`;
    const toggle = element("button", "reasoning-toggle", "Show reasoning");
    toggle.type = "button";
    toggle.setAttribute("aria-expanded", "false");
    toggle.setAttribute("aria-controls", panelId);

    const panel = element("div", "reasoning-panel");
    panel.id = panelId;
    panel.hidden = true;

    const list = document.createElement("ol");
    list.className = "reasoning-list";

    steps.forEach((step) => {
      const item = element("li", "reasoning-step");
      const heading = element("p", "reasoning-heading");
      const toolName = step.tool_called || "Final decision";
      heading.append(
        element(
          "strong",
          "",
          `Step ${step.step_number ?? "?"}: ${toolName}`,
        ),
      );
      if (step.result_status) {
        heading.append(statusBadge(step.result_status));
      }

      const reasoning = element("p", "reasoning-copy");
      reasoning.append(
        element("strong", "", "Reasoning: "),
        document.createTextNode(
          step.reasoning || "No reasoning was recorded for this step.",
        ),
      );

      const observed = element("p", "reasoning-copy");
      observed.append(
        element("strong", "", "Observed: "),
        document.createTextNode(
          step.result_summary || "No result summary was recorded.",
        ),
      );

      item.append(heading, reasoning, observed);
      list.append(item);
    });

    panel.append(list);

    toggle.addEventListener("click", () => {
      const expanded = toggle.getAttribute("aria-expanded") === "true";
      toggle.setAttribute("aria-expanded", String(!expanded));
      toggle.textContent = expanded ? "Show reasoning" : "Hide reasoning";
      panel.hidden = expanded;
    });

    wrap.append(toggle, panel);
  }

  function appendAbstain(bubble, payload) {
    const box = element("div", "chat-abstain");

    const icon = element("span", "abstain-icon", "!");
    icon.setAttribute("aria-hidden", "true");

    const body = element("div", "abstain-body");
    body.append(
      element(
        "h3",
        "abstain-title",
        "Insufficient evidence to answer confidently",
      ),
    );
    body.append(
      element(
        "p",
        "abstain-copy",
        ABSTAIN_REASONS[payload.reason] ||
          "The agent stopped without enough grounded evidence to answer.",
      ),
    );

    if (payload.reason) {
      body.append(
        element("p", "abstain-reason", `Reason code: ${payload.reason}`),
      );
    }

    box.append(icon, body);
    bubble.append(box);
  }

  function appendAgentMessage(payload) {
    messageSequence += 1;
    const messageId = `m${messageSequence}`;
    const citations = Array.isArray(payload.citations) ? payload.citations : [];
    const steps = Array.isArray(payload.trace)
      ? payload.trace
      : Array.isArray(payload.steps)
        ? payload.steps
        : [];

    const { wrap, bubble } = newAgentMessage();

    const header = element("div", "chat-answer-header");
    header.append(plannerBadge(Boolean(payload.planner && payload.planner.llm_used)));
    if (payload.status) {
      header.append(statusBadge(payload.status));
    }
    bubble.append(header);

    if (payload.abstained) {
      appendAbstain(bubble, payload);
    } else {
      appendAnswerSection(bubble, payload.answer, citations, messageId);
    }

    appendCitations(bubble, citations, messageId);
    appendReasoning(wrap, steps, messageId);
    scrollToBottom();
  }

  function appendError(message) {
    const { bubble } = newAgentMessage();
    bubble.classList.add("chat-bubble-error");
    bubble.setAttribute("role", "alert");
    bubble.append(element("h3", "chat-error-title", "Agent request failed"));
    bubble.append(element("p", "chat-answer-text", message));
    scrollToBottom();
  }

  async function sendQuestion(rawQuestion) {
    const question = String(rawQuestion || "").trim();
    if (!question || busy) {
      return;
    }

    const empty = document.getElementById("chat-empty");
    if (empty) {
      empty.remove();
    }

    appendUserMessage(question);
    input.value = "";
    resizeInput();
    setBusy(true);
    status.textContent = "Agent is retrieving evidence.";
    appendTyping();

    try {
      const params = new URLSearchParams({
        q: question,
        max_steps: "4",
        question_id: `chat-${Date.now()}`,
      });
      const response = await fetch(`/api/agent?${params.toString()}`, {
        headers: { Accept: "application/json" },
      });

      let payload = null;
      try {
        payload = await response.json();
      } catch (_error) {
        payload = null;
      }

      removeTyping();

      if (!response.ok || !payload) {
        const detail =
          payload && payload.detail
            ? payload.detail
            : `Agent request failed (HTTP ${response.status}).`;
        appendError(detail);
        status.textContent = "Agent request failed.";
        return;
      }

      appendAgentMessage(payload);
      status.textContent = payload.abstained
        ? "Agent abstained because evidence was insufficient."
        : "Agent answer received.";
    } catch (_error) {
      removeTyping();
      appendError(
        "Could not reach the agent API. Check that the server is running and try again.",
      );
      status.textContent = "Agent request failed.";
    } finally {
      setBusy(false);
      input.focus();
      scrollToBottom();
    }
  }

  form.addEventListener("submit", (event) => {
    event.preventDefault();
    sendQuestion(input.value);
  });

  input.addEventListener("input", resizeInput);
  input.addEventListener("keydown", (event) => {
    if (event.key === "Enter" && !event.shiftKey) {
      event.preventDefault();
      form.requestSubmit();
    }
  });

  document.querySelectorAll("[data-chat-suggestion]").forEach((button) => {
    button.addEventListener("click", () => {
      input.value = button.textContent.trim();
      resizeInput();
      input.focus();
    });
  });

  resizeInput();
})();
