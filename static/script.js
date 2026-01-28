document.addEventListener("DOMContentLoaded", () => {
  const sourceDb = document.getElementById("sourceDb");
  const targetDb = document.getElementById("targetDb");
  const promptInput = document.getElementById("prompt");
  const submitBtn = document.getElementById("submitBtn");

  const sourceTableList = document.getElementById("sourceTableList");
  const targetTableList = document.getElementById("targetTableList");

  const resultPlaceholder = document.getElementById("resultPlaceholder");
  const resultContent = document.getElementById("resultContent");

  /* ===================== HELPERS ===================== */

  async function fetchJSON(url, options = {}) {
    const res = await fetch(url, options);
    const text = await res.text();
    try {
      return {
        ok: res.ok,
        status: res.status,
        body: JSON.parse(text),
        raw: text
      };
    } catch {
      return {
        ok: res.ok,
        status: res.status,
        body: null,
        raw: text
      };
    }
  }

  function escapeHtml(text = "") {
    return String(text)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;");
  }

  /* ===================== LOAD DATABASES ===================== */

  async function loadDatabases() {
    try {
      const { ok, body } = await fetchJSON("/api/databases");
      if (!ok || !Array.isArray(body)) return;

      body.forEach(db => {
        sourceDb.appendChild(new Option(db, db));
        targetDb.appendChild(new Option(db, db));
      });
    } catch (err) {
      console.error("loadDatabases error:", err);
    }
  }

  /* ===================== LOAD TABLES ===================== */

  async function loadTables(database, target) {
    try {
      const { ok, body } = await fetchJSON("/api/tables", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ database })
      });
      if (!ok || !Array.isArray(body)) return;
      renderTableList(body, target);
    } catch (err) {
      console.error("loadTables error:", err);
    }
  }

  function renderTableList(tables, container) {
    container.innerHTML = "";
    tables.forEach(t => {
      const chip = document.createElement("div");
      chip.className = "table-chip";
      chip.textContent = t;
      chip.onclick = async () => {
        try {
          await navigator.clipboard.writeText(t);
          chip.classList.add("copied");
          setTimeout(() => chip.classList.remove("copied"), 600);
        } catch {}
      };
      container.appendChild(chip);
    });
  }

  sourceDb.addEventListener("change", () => {
    if (sourceDb.value) loadTables(sourceDb.value, sourceTableList);
  });

  targetDb.addEventListener("change", () => {
    if (targetDb.value) loadTables(targetDb.value, targetTableList);
  });

  /* ===================== SUBMIT ===================== */

  submitBtn.addEventListener("click", async () => {
    if (!sourceDb.value || !targetDb.value) {
      alert("Please select both databases");
      return;
    }

    if (!promptInput.value.trim()) {
      alert("Please enter a validation condition");
      return;
    }

    resultPlaceholder.style.display = "block";
    resultContent.style.display = "none";
    resultContent.innerHTML = "";

    const payload = {
      source_db: sourceDb.value,
      target_db: targetDb.value,
      prompt: promptInput.value
    };

    console.log("Sending payload:", payload);

    try {
      const res = await fetchJSON("/api/validate", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload)
      });

      console.log("API response:", res);

      /* 🔥 THIS IS THE FIX 🔥 */
      const body = res.body;
      let results = [];

      if (body?.result && typeof body.result === "object") {
        results = [body.result]; // wrap single result
      } else if (Array.isArray(body?.results)) {
        results = body.results;
      } else if (Array.isArray(body)) {
        results = body;
      }

      displayResults(results);
    } catch (err) {
      resultContent.innerHTML = `<p style="color:red;">${escapeHtml(err.message)}</p>`;
      resultContent.style.display = "block";
      resultPlaceholder.style.display = "none";
    }
  });

  /* ===================== DISPLAY RESULTS ===================== */

  function getVal(obj, keys, fallback = "") {
    for (const k of keys) {
      if (obj && obj[k] !== undefined) return obj[k];
    }
    return fallback;
  }

  function displayResults(results) {
    if (!results || results.length === 0) {
      resultContent.innerHTML = "<p>No results returned.</p>";
      resultContent.style.display = "block";
      resultPlaceholder.style.display = "none";
      return;
    }

    resultContent.innerHTML = "";

    results.forEach((r, i) => {
      const sourceTable = getVal(r, ["source_table"], "N/A");
      const targetTable = getVal(r, ["target_table"], "N/A");
      const sourceCount = getVal(r, ["source_count"], "0");
      const targetCount = getVal(r, ["target_count"], "0");
      const sourceQuery = getVal(r, ["source_sql"], "");
      const targetQuery = getVal(r, ["target_sql"], "");

      const card = document.createElement("div");
      card.className = "result-card";

      card.innerHTML = `
        <h3>Result ${i + 1}</h3>
        <p><strong>Source Table:</strong> ${escapeHtml(sourceTable)}</p>
        <p><strong>Target Table:</strong> ${escapeHtml(targetTable)}</p>

        <div class="metrics-grid">
          <div class="metric-card">
            <div class="metric-label">Source Count</div>
            <div class="metric-value">${sourceCount}</div>
          </div>
          <div class="metric-card">
            <div class="metric-label">Target Count</div>
            <div class="metric-value">${targetCount}</div>
          </div>
        </div>

        <details>
          <summary><strong>Show SQL</strong></summary>
          <pre class="sql-box">${escapeHtml(sourceQuery)}</pre>
          <pre class="sql-box">${escapeHtml(targetQuery)}</pre>
        </details>
      `;

      resultContent.appendChild(card);
    });

    resultPlaceholder.style.display = "none";
    resultContent.style.display = "block";
  }

  /* ===================== INIT ===================== */
  loadDatabases();
});
