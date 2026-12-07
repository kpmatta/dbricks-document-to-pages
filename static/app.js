// Document → Discover Pages frontend logic

const CHUNK_SIZE = 50; // pages converted per request (API max is 100)

const state = {
  volumePath: "",
  currentPath: "",
  selected: null, // {name, path}
  documents: [],
  browseRequest: 0,
  seenTitles: new Set(), // dedupe pages across chunks
  createdCount: 0,
  totalUnits: 0, // for the progress bar
  doneUnits: 0,
};

const $ = (id) => document.getElementById(id);
let activeConversion = null;

// ---------- helpers ----------

async function getJSON(url) {
  const resp = await fetch(url);
  const body = await resp.json().catch(() => ({}));
  if (!resp.ok) throw new Error(body.error || `Request failed (HTTP ${resp.status})`);
  return body;
}

async function postJSON(url, data, { signal } = {}) {
  const resp = await fetch(url, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(data),
    signal,
  });
  const body = await resp.json().catch(() => ({}));
  if (!resp.ok) throw new Error(body.error || `Request failed (HTTP ${resp.status})`);
  return body;
}

function throwIfCanceled(signal) {
  if (signal?.aborted) {
    const error = new Error("Conversion canceled");
    error.name = "AbortError";
    throw error;
  }
}

function fmtSize(bytes) {
  if (!bytes) return "";
  if (bytes > 1024 * 1024) return (bytes / (1024 * 1024)).toFixed(1) + " MB";
  if (bytes > 1024) return (bytes / 1024).toFixed(0) + " KB";
  return bytes + " B";
}

// ---------- Markdown → HTML for published-style page previews ----------

function escapeHtml(s) {
  return String(s).replace(/[&<>"']/g, (c) => (
    { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]
  ));
}

// Inline markdown on already-escaped text: links, bold, italic, code.
function inlineMd(s) {
  const escaped = [];
  const protectedText = s.replace(/\\([\\`*_{}\[\]|#.+\-])|\\(&(?:lt|gt);)/g, (_, char, entity) => {
    escaped.push(char || entity);
    return `\u0000${escaped.length - 1}\u0000`;
  });
  const parts = protectedText
    .replace(/\[([^\]]+)\]\((https?:\/\/[^)\s]+)\)/g, '<a href="$2" target="_blank" rel="noopener">$1</a>')
    .split(/(\*\*.+?\*\*)/g);
  const html = parts.map((part, index) => {
    const text = part.replace(/`([^`]+)`/g, "<code>$1</code>");
    if (index % 2) return `<strong>${text.slice(2, -2)}</strong>`;
    return text.replace(/(^|[^*])\*([^*\n]+)\*/g, "$1<em>$2</em>");
  }).join("");
  return html.replace(/&lt;(\/?)(sub|sup)&gt;/g, "<$1$2>")
    .replace(/\u0000(\d+)\u0000/g, (_, index) => escaped[Number(index)]);
}

// Minimal, injection-safe markdown renderer for page bodies: headings,
// bullet/numbered lists, tables, paragraphs and $$...$$ math blocks
// (math is left for KaTeX auto-render; raw LaTeX shows if KaTeX is blocked).
function renderMarkdown(md) {
  const lines = escapeHtml(md || "").split(/\r?\n/);
  const out = [];
  let para = [];
  let list = null; // "ul" | "ol" while inside a list
  let table = []; // buffered table rows
  let math = null; // buffered $$...$$ block

  const flushPara = () => {
    if (para.length) {
      out.push(`<p>${para.map(inlineMd).join("<br>")}</p>`);
      para = [];
    }
  };
  const flushList = () => {
    if (list) {
      out.push(`</${list}>`);
      list = null;
    }
  };
  const flushTable = () => {
    if (!table.length) return;
    const rows = table.filter(
      (r) => !r.every((c) => /^:?-+:?$/.test(c.trim()))
    );
    if (rows.length >= 2) {
      let html = "<table><thead><tr>";
      html += rows[0].map((c) => `<th>${inlineMd(c.trim()).replace(/&lt;br&gt;/g, "<br>")}</th>`).join("");
      html += "</tr></thead><tbody>";
      for (let i = 1; i < rows.length; i++) {
        html += "<tr>" + rows[i].map((c) => `<td>${inlineMd(c.trim()).replace(/&lt;br&gt;/g, "<br>")}</td>`).join("") + "</tr>";
      }
      out.push(html + "</tbody></table>");
    } else {
      out.push(`<p>${inlineMd(table.map((r) => r.join(" | ")).join("<br>"))}</p>`);
    }
    table = [];
  };
  const flushAll = () => {
    flushPara();
    flushList();
    flushTable();
  };

  for (const raw of lines) {
    const line = raw.trim();

    if (math !== null) {
      math.push(raw);
      if (raw.includes("$$")) {
        out.push(`<p><strong class="math">${math.join("\n")}</strong></p>`);
        math = null;
      }
      continue;
    }
    if (/^\|.*\|$/.test(line)) {
      flushPara();
      flushList();
      table.push(line.replace(/^\|/, "").replace(/\|$/, "").split(/(?<!\\)\|/));
      continue;
    }
    flushTable();
    if (!line) {
      flushPara();
      flushList();
      continue;
    }
    const h = line.match(/^(#{1,4})\s+(.*)$/);
    if (h) {
      flushPara();
      flushList();
      const lvl = Math.min(h[1].length + 1, 5);
      out.push(`<h${lvl}>${inlineMd(h[2])}</h${lvl}>`);
      continue;
    }
    if (line === "$$") {
      flushAll();
      math = [raw];
      continue;
    }
    if (/^\$\$.*\$\$$/.test(line)) {
      flushAll();
      out.push(`<p><strong class="math">${line}</strong></p>`);
      continue;
    }
    const li = line.match(/^(?:[-*+]|\d+[.)])\s+(.*)$/);
    if (li) {
      flushPara();
      const kind = /^\d/.test(line) ? "ol" : "ul";
      if (list !== kind) {
        flushList();
        out.push(`<${kind}>`);
        list = kind;
      }
      out.push(`<li>${inlineMd(li[1])}</li>`);
      continue;
    }
    flushList();
    para.push(line);
  }
  flushAll();
  return out.join("\n");
}

function showBanner(msg, kind = "warn") {
  const b = $("banner");
  b.textContent = msg;
  b.className = `banner ${kind}`;
}

function hideBanner() {
  $("banner").className = "banner hidden";
}

function logProgress(text, kind = "") {
  const li = document.createElement("li");
  if (kind) li.className = kind;
  li.textContent = text;
  $("progress-log").appendChild(li);
  li.scrollIntoView({ block: "nearest" });
  return li;
}

function bumpProgress(done, total) {
  const pct = total ? Math.round((done / total) * 100) : 0;
  $("progress-fill").style.width = pct + "%";
}

// ---------- Volumes & file browser ----------

async function loadVolumes() {
  const sel = $("volume-select");
  const previousVolume = sel.value || state.volumePath;
  const refresh = $("refresh-volumes");
  refresh.disabled = true;
  sel.disabled = true;
  ++state.browseRequest;
  $("document-select").disabled = true;
  sel.innerHTML = '<option value="">Loading volumes…</option>';
  try {
    const { volumes, warning } = await getJSON("/api/volumes");
    if (warning) showBanner(warning);
    sel.innerHTML = "";
    if (!volumes.length) {
      sel.innerHTML = '<option value="">(no volumes found)</option>';
      state.volumePath = "";
      state.currentPath = "";
      state.documents = [];
      selectFile(null);
      $("browser").classList.add("hidden");
      $("browser-empty").classList.remove("hidden");
      if (!warning) showBanner("No volumes found — click ⟳ to retry, or ask your admin for volume access.");
      return;
    }
    for (const v of volumes) {
      const opt = document.createElement("option");
      opt.value = v.path;
      opt.textContent = v.full_name + (v.comment ? ` — ${v.comment.slice(0, 60)}` : "");
      sel.appendChild(opt);
    }
    if (volumes.some((volume) => volume.path === previousVolume)) sel.value = previousVolume;
    sel.disabled = false;
    sel.onchange = () => {
      state.volumePath = sel.value;
      if (state.selected && !state.selected.path.startsWith(sel.value + "/")) selectFile(null);
      if (sel.value) browse(sel.value);
    };
    state.volumePath = sel.value;
    if (state.selected && !state.selected.path.startsWith(sel.value + "/")) selectFile(null);
    if (sel.value) browse(sel.value);
  } catch (err) {
    sel.innerHTML = `<option value="">(unavailable)</option>`;
    $("entries").classList.add("hidden");
    renderDocumentOptions();
    $("document-select").disabled = !state.documents.length && !state.selected;
    showBanner(`Couldn't list volumes: ${err.message} — click ⟳ to retry.`);
  } finally {
    refresh.disabled = false;
  }
}

async function browse(path) {
  if (!path) return;
  hideBanner();
  state.currentPath = path;
  $("browser").classList.remove("hidden");
  const emptyHint = $("browser-empty");
  if (emptyHint) emptyHint.classList.add("hidden");
  renderCrumbs(path);
  const entries = $("entries");
  const documentSelect = $("document-select");
  const request = ++state.browseRequest;
  documentSelect.disabled = true;
  entries.classList.remove("hidden", "error");
  entries.innerHTML = '<div class="spinner"></div>';
  try {
    const { folders, files } = await getJSON(`/api/browse?path=${encodeURIComponent(path)}`);
    if (request !== state.browseRequest) return;
    state.documents = files;
    const frag = document.createDocumentFragment();
    for (const f of folders) {
      const a = document.createElement("button");
      a.className = "entry folder";
      a.innerHTML = '<span class="ico"><svg viewBox="0 0 24 24" width="15" height="15" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round"><path d="M3 7V5.5A1.5 1.5 0 0 1 4.5 4h4l2 2.5h7A1.5 1.5 0 0 1 19 8v1"/><path d="M3.4 8h17.2a1 1 0 0 1 1 1.08l-.86 9A1.5 1.5 0 0 1 19.24 19.5H4.76a1.5 1.5 0 0 1-1.5-1.42l-.86-9A1 1 0 0 1 3.4 8z"/></svg></span>';
      const label = document.createElement("span");
      label.className = "lbl";
      label.textContent = f.name;
      a.appendChild(label);
      a.addEventListener("click", () => browse(f.path));
      frag.appendChild(a);
    }
    entries.innerHTML = "";
    entries.appendChild(frag);
    entries.classList.toggle("hidden", folders.length === 0);
    renderDocumentOptions();
  } catch (err) {
    if (request !== state.browseRequest) return;
    state.documents = [];
    entries.textContent = `Could not browse this folder: ${err.message}`;
    entries.classList.remove("hidden");
    entries.classList.add("error");
    renderDocumentOptions();
  } finally {
    if (request === state.browseRequest) documentSelect.disabled = !state.documents.length && !state.selected;
  }
}

function renderDocumentOptions() {
  const select = $("document-select");
  select.innerHTML = "";
  const placeholder = document.createElement("option");
  placeholder.value = "";
  placeholder.textContent = !state.currentPath ? "Select a volume first"
    : state.documents.length ? "Select a document" : "No supported documents in this folder";
  select.appendChild(placeholder);
  if (state.selected && !state.documents.some((p) => p.path === state.selected.path)) {
    const option = document.createElement("option");
    option.value = state.selected.path;
    option.textContent = `${state.selected.name} (selected from another folder)`;
    option.title = state.selected.path;
    select.appendChild(option);
  }
  for (const file of state.documents) {
    const option = document.createElement("option");
    option.value = file.path;
    option.textContent = file.name + (file.file_size ? ` — ${fmtSize(file.file_size)}` : "");
    option.title = file.path;
    select.appendChild(option);
  }
  select.value = state.selected?.path || "";
}

function renderCrumbs(path) {
  const parts = path.split("/").filter(Boolean);
  const crumbs = $("crumbs");
  crumbs.innerHTML = "";
  let acc = "";
  parts.forEach((part, i) => {
    acc += "/" + part;
    if (i < 3) {
      crumbs.append((i ? " / " : "") + part);
    } else {
      const crumbPath = acc;
      const a = document.createElement("a");
      a.href = "#";
      a.textContent = (crumbs.textContent ? " / " : "") + part;
      a.addEventListener("click", (e) => {
        e.preventDefault();
        browse(crumbPath);
      });
      crumbs.appendChild(a);
    }
  });
}

function pageNameFromFilename(name) {
  return name.replace(/\.(pdf|docx?|pptx?|jpe?g|png|tiff?)$/i, "").replace(/[_-]+/g, " ").trim().toLowerCase()
    .replace(/(^|[^\p{L}\p{N}])(\p{L})/gu, (_, separator, letter) => separator + letter.toUpperCase());
}

function isPdf(file) {
  return /\.pdf$/i.test(file.path);
}

function selectFile(p) {
  state.selected = p ? { name: p.name, path: p.path, pageCount: null } : null;
  $("page-range").value = "";
  $("page-name").value = p ? pageNameFromFilename(p.name) : "";
  renderSelected();
  renderDocumentOptions();
  if (!state.documents.length && !state.selected) $("document-select").disabled = true;
  if (state.selected && isPdf(state.selected)) loadPdfInfo(state.selected);
  else if (state.selected) $("page-count").textContent = "The whole document will be converted.";
}

async function loadPdfInfo(file) {
  $("page-count").textContent = "Reading PDF page count…";
  try {
    const info = await getJSON(`/api/pdf-info?file_path=${encodeURIComponent(file.path)}`);
    if (!Number.isSafeInteger(info.page_count) || info.page_count < 1) {
      throw new Error("Invalid page count returned by the server");
    }
    if (state.selected !== file) return;
    file.pageCount = info.page_count;
    $("page-count").textContent = `Total pages: ${file.pageCount}`;
    updateControls();
  } catch (err) {
    if (state.selected !== file) return;
    file.pageCountError = err.message;
    $("page-count").textContent = `Could not read page count: ${err.message}. Reselect the PDF to retry.`;
    updateControls();
  }
}

function renderSelected() {
  if (!state.selected) $("page-count").textContent = "";
  updateControls();
}

function updateControls() {
  $("page-name").disabled = !state.selected;
  $("page-name").placeholder = state.selected ? "Page name" : "Select a document first";
  $("page-range").disabled = !state.selected || !isPdf(state.selected) || !state.selected.pageCount;
  $("convert-btn").disabled = !!activeConversion || !state.selected
    || (isPdf(state.selected) && !state.selected.pageCount) || !$("domain-select").value;
}

// ---------- Domains ----------

async function loadDomains() {
  const sel = $("domain-select");
  sel.disabled = true;
  sel.innerHTML = '<option value="">Loading domains…</option>';
  try {
    const { domains, warning } = await getJSON("/api/domains");
    if (warning) showBanner(warning);
    sel.innerHTML = "";
    if (!domains.length) {
      sel.innerHTML = '<option value="">(no domains accessible)</option>';
      return;
    }
    for (const d of domains) {
      const opt = document.createElement("option");
      opt.value = d.name;
      opt.textContent = d.label;
      opt.title = d.subtitle || d.label; // hover shows the domain's subtitle
      sel.appendChild(opt);
    }
    sel.disabled = false;
  } catch (err) {
    sel.innerHTML = `<option value="">(unavailable)</option>`;
    showBanner(`Domains unavailable: ${err.message}`);
  } finally {
    updateControls();
  }
}

// ---------- Convert ----------

function convertOptions() {
  return {
    domain: $("domain-select").value,
    publish: $("publish").checked,
  };
}

function parsePageRange(value, total) {
  const text = value.trim();
  if (!text) return { start: 1, end: total, explicit: false };
  const match = /^([1-9]\d*)(?:\s*-\s*([1-9]\d*))?$/.exec(text);
  if (!match) throw new Error("Enter a page number or range such as 1-10.");
  const start = Number(match[1]);
  const end = match[2] ? Number(match[2]) : start;
  if (!Number.isSafeInteger(start) || !Number.isSafeInteger(end) || end < start || end > total) {
    throw new Error(`Choose pages between 1 and ${total}, with the start no greater than the end.`);
  }
  return { start, end, explicit: true };
}

async function convert() {
  if (activeConversion) return;
  const { domain, publish } = convertOptions();
  const btn = $("convert-btn");
  const cancelBtn = $("cancel-btn");

  if (!state.selected) {
    showBanner("Pick a document first.");
    return;
  }
  if (isPdf(state.selected) && !state.selected.pageCount) {
    showBanner(state.selected.pageCountError
      ? `Cannot convert: ${state.selected.pageCountError}. Reselect the PDF to retry.`
      : "Wait for the PDF page count before creating a page.", "error");
    return;
  }
  const displayName = $("page-name").value.trim();
  if (!displayName || Array.from(displayName).length > 200) {
    showBanner("Enter a page name of 1 to 200 characters.", "error");
    return;
  }
  let selection = null;
  try {
    if (isPdf(state.selected)) selection = parsePageRange($("page-range").value, state.selected.pageCount);
  } catch (err) {
    showBanner(err.message, "error");
    return;
  }
  if (!domain || domain.startsWith("(")) {
    const msg = "No Discover domain is available — see the notice above for how to fix this.";
    showBanner(msg, "error");
    $("progress").classList.remove("hidden");
    logProgress(msg, "error");
    return;
  }
  hideBanner();

  const file = state.selected;
  const rangeValue = $("page-range").value;
  const overwriteEnabled = $("overwrite").checked;
  const run = { controller: new AbortController(), cancellable: true };
  activeConversion = run;
  btn.disabled = true;
  btn.classList.add("busy");
  btn.textContent = "Working…";
  cancelBtn.disabled = false;
  try {
    let overwrite;
    if (overwriteEnabled) {
      let result;
      try {
        result = await postJSON("/api/page-match", { domain, display_name: displayName }, { signal: run.controller.signal });
        throwIfCanceled(run.controller.signal);
        if (!Object.prototype.hasOwnProperty.call(result, "match")) {
          throw new Error("Invalid page lookup response");
        }
      } catch (err) {
        if (run.controller.signal.aborted) throw err;
        showBanner(`Could not check for matching pages: ${err.message}`, "error");
        return;
      }
      if (state.selected !== file || $("domain-select").value !== domain ||
          $("page-name").value.trim() !== displayName || $("page-range").value !== rangeValue ||
          $("publish").checked !== publish || $("overwrite").checked !== overwriteEnabled) {
        showBanner("The selection changed while checking for matching pages. Please try again.", "error");
        return;
      }
      if (result.match && !window.confirm(
        `Overwrite "${result.match.display_name}" (${result.match.state}) in ${domain}?\n\n` +
        `Page: ${result.match.name}\nIts body, description, and synonyms will be replaced. ` +
        "Its publication status will be preserved."
      )) return;
      overwrite = { match: result.match };
    }

    throwIfCanceled(run.controller.signal);
    $("progress").classList.remove("hidden");
    $("progress-log").innerHTML = "";
    $("progress-fill").style.width = "0%";
    $("results").classList.remove("hidden");
    $("results-list").innerHTML = "";
    state.seenTitles = new Set();
    state.createdCount = 0;
    state.totalUnits = 1;
    state.doneUnits = 0;

    await convertFile(file, {
      domain, publish, display_name: displayName,
      ...(overwrite ? { overwrite } : {}),
    }, selection, {
      signal: run.controller.signal,
      onCreating: () => {
        run.cancellable = false;
        cancelBtn.disabled = true;
        btn.textContent = "Creating…";
        logProgress("Creating page; cancellation is no longer available.");
      },
    });
    state.doneUnits++;
    bumpProgress(state.doneUnits, state.totalUnits);

    if (state.createdCount) {
      logProgress(`Done — ${state.createdCount} page(s) processed.`, "ok");
    } else {
      logProgress("Page creation or update was not confirmed.", "error");
      showBanner("Page creation or update was not confirmed — see the errors in the log.", "error");
    }
  } catch (err) {
    if (run.controller.signal.aborted) {
      showBanner("Conversion canceled. Databricks may continue processing the current request; no page was created or updated.");
    } else {
      showBanner(`Conversion failed: ${err.message}`, "error");
    }
  } finally {
    activeConversion = null;
    cancelBtn.disabled = true;
    updateControls();
    btn.classList.remove("busy");
    btn.textContent = "Create Page";
  }
}

// Combine the per-chunk extractions of one PDF into the single page it becomes.
function mergePieces(pieces) {
  const title = (pieces.find((p) => p.display_name) || {}).display_name || "Untitled document";
  const description = (pieces.find((p) => p.description) || {}).description || "";
  const synonyms = [];
  for (const p of pieces) {
    for (const s of p.synonyms || []) {
      const k = String(s).toLowerCase();
      if (k && !synonyms.some((x) => x.toLowerCase() === k)) synonyms.push(s);
    }
  }
  const body = pieces.map((p) => (p.body || "").trim()).filter(Boolean).join("\n\n");
  return { display_name: title, description, synonyms: synonyms.slice(0, 50), body };
}

async function convertFile(file, opts, selection, { signal, onCreating = () => {} } = {}) {
  const item = logProgress(`${file.name}: starting…`);
  let stage = "preparing";
  const t0 = Date.now();
  // Keep the user informed the whole time — parsing can take minutes.
  const ticker = setInterval(() => {
    const secs = Math.round((Date.now() - t0) / 1000);
    item.textContent = `${file.name}: ${stage}… (${secs}s elapsed)`;
  }, 3000);
  try {
    throwIfCanceled(signal);
    const selectedPages = selection ? selection.end - selection.start + 1 : null;
    const range = !selection ? null : selection.start === selection.end
      ? String(selection.start)
      : `${selection.start}-${selection.end}`;
    let first;
    if (!selection || selectedPages <= 100) {
      first = await postJSON("/api/convert", {
        file_path: file.path,
        ...opts,
        defer_create: true,
        ...(range ? { page_range: range } : {}),
      }, { signal });
      throwIfCanceled(signal);
      for (const warning of first.warnings || []) logProgress(warning, "error");
    }

    const pieces = [];
    if (!first || first.too_large) {
      if (!selection) {
        throw new Error("This document exceeds the parser's page limit; non-PDF files cannot be split into ranges.");
      }
      if (selectedPages <= CHUNK_SIZE) {
        throw new Error("The document parser could not process the selected pages.");
      }
      const chunks = [];
      for (let s = selection.start; s <= selection.end; s += CHUNK_SIZE) {
        chunks.push(`${s}-${Math.min(s + CHUNK_SIZE - 1, selection.end)}`);
      }
      stage = `converting ${selectedPages} pages in ${chunks.length} chunks`;
      state.totalUnits = chunks.length + 1;

      for (let i = 0; i < chunks.length; i++) {
        throwIfCanceled(signal);
        const range = chunks[i];
        stage = `converting pages ${range} (chunk ${i + 1} of ${chunks.length})`;
        const out = await postJSON("/api/convert", {
          file_path: file.path,
          ...opts,
          page_range: range,
          defer_create: true,
        }, { signal });
        throwIfCanceled(signal);
        for (const warning of out.warnings || []) logProgress(warning, "error");
        if (out.too_large || !out.pages?.length) {
          throw new Error(`Could not extract pages ${range}.`);
        }
        pieces.push(...out.pages);
        state.doneUnits++;
        bumpProgress(state.doneUnits, state.totalUnits);
      }
    } else {
      if (!first.pages?.length) throw new Error("No content could be extracted from the document.");
      pieces.push(...first.pages);
    }
    throwIfCanceled(signal);
    const page = pieces.length === 1 ? pieces[0] : mergePieces(pieces);
    stage = "creating page";
    onCreating();
    const created = await postJSON("/api/create-page", {
      domain: opts.domain,
      publish: opts.publish,
      ...page,
      ...(opts.display_name ? { display_name: opts.display_name } : {}),
      ...(opts.overwrite ? { overwrite: opts.overwrite } : {}),
    });
    collectPages(file, created);
    item.textContent = `✓ ${file.name}: finished.`;
    item.classList.add("ok");
  } catch (err) {
    if (signal?.aborted) {
      item.textContent = "Canceled — no page was created or updated.";
      throw err;
    }
    item.textContent = `✗ ${file.name}: ${err.message}`;
    item.classList.add("error");
    logProgress(`✗ ${file.name} failed: ${err.message}`, "error");
    if (/domain|Discover|Manage Pages/i.test(err.message)) {
      showBanner(err.message, "error");
    }
  } finally {
    clearInterval(ticker);
  }
}

function collectPages(file, out) {
  const list = $("results-list");
  for (const p of out.pages || []) {
    if (p.status !== "created" && p.status !== "updated") {
      const d = document.createElement("div");
      d.className = "page-card error";
      d.textContent = `${p.display_name || "(untitled)"} — ${p.error || p.status}`;
      list.appendChild(d);
      continue;
    }
    const key = p.display_name.toLowerCase();
    if (state.seenTitles.has(key)) continue; // duplicate across chunks
    state.seenTitles.add(key);
    state.createdCount++;

    // Preview card styled like the published Discover page.
    const card = document.createElement("article");
    card.className = "page-card";

    const head = document.createElement("div");
    head.className = "pc-head";
    const title = document.createElement(p.url ? "a" : "span");
    title.className = "page-title";
    if (p.url) {
      title.href = p.url;
      title.target = "_blank";
      title.title = "Open the page in Discover";
    }
    title.textContent = p.display_name;
    const badge = document.createElement("span");
    badge.className = "badge" + (p.state === "PUBLISHED" ? " pub" : "");
    badge.textContent = p.state || "DRAFT";
    head.append(title, badge);
    card.appendChild(head);

    if (p.description) {
      const desc = document.createElement("p");
      desc.className = "page-desc";
      desc.textContent = p.description;
      card.appendChild(desc);
    }

    const syns = Array.isArray(p.synonyms) ? p.synonyms.filter(Boolean) : [];
    if (syns.length) {
      const chips = document.createElement("div");
      chips.className = "syns";
      for (const s of syns) {
        const chip = document.createElement("span");
        chip.className = "chip";
        chip.textContent = s;
        chips.appendChild(chip);
      }
      card.appendChild(chips);
    }

    const body = document.createElement("div");
    body.className = "page-body";
    body.innerHTML = renderMarkdown(p.body || "");
    card.appendChild(body);

    list.appendChild(card);

    // Render $$...$$ formulas with KaTeX when it loaded from the CDN.
    if (window.renderMathInElement) {
      try {
        window.renderMathInElement(body, {
          delimiters: [{ left: "$$", right: "$$", display: false }],
          throwOnError: false,
        });
      } catch (e) {
        /* leave raw LaTeX visible */
      }
    }
  }
}

// ---------- Boot ----------

const resizer = $("column-resizer");
let resizingColumn = false;

function setSetupWidth(percent) {
  const width = Math.min(65, Math.max(28, Math.round(percent)));
  document.querySelector(".setup-tiles").style.setProperty("--setup-width", `${width}%`);
  resizer.setAttribute("aria-valuenow", width);
  resizer.setAttribute("aria-valuetext", `${width}% width`);
}

resizer.addEventListener("pointerdown", (event) => {
  if (event.button !== 0) return;
  resizingColumn = true;
  resizer.setPointerCapture(event.pointerId);
});
resizer.addEventListener("pointermove", (event) => {
  if (!resizingColumn) return;
  const bounds = document.querySelector(".setup-tiles").getBoundingClientRect();
  setSetupWidth((event.clientX - bounds.left) / bounds.width * 100);
});
resizer.addEventListener("pointerup", () => { resizingColumn = false; });
resizer.addEventListener("pointercancel", () => { resizingColumn = false; });
resizer.addEventListener("lostpointercapture", () => { resizingColumn = false; });
resizer.addEventListener("keydown", (event) => {
  const current = Number(resizer.getAttribute("aria-valuenow"));
  const next = {
    ArrowLeft: current - 2,
    ArrowRight: current + 2,
    Home: 28,
    End: 65,
  }[event.key];
  if (next === undefined) return;
  event.preventDefault();
  setSetupWidth(next);
});

renderSelected();
$("document-select").addEventListener("change", (event) => {
  const path = event.target.value;
  selectFile(state.documents.find((file) => file.path === path) || (state.selected?.path === path ? state.selected : null));
});
$("convert-btn").addEventListener("click", convert);
$("cancel-btn").addEventListener("click", () => {
  if (!activeConversion?.cancellable) return;
  activeConversion.cancellable = false;
  $("cancel-btn").disabled = true;
  activeConversion.controller.abort();
});
$("refresh-volumes").addEventListener("click", loadVolumes);

loadVolumes();
loadDomains();
