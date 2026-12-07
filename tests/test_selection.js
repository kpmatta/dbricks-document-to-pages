const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const test = require("node:test");
const vm = require("node:vm");

test("the document dropdown replaces and clears a single selection", async () => {
  const elements = new Map();
  function element() {
    return {
      classList: { add() {}, remove() {}, toggle() {} },
      children: [],
      addEventListener(event, callback) { this[event] = callback; },
      setAttribute() {},
      append(...children) { this.children.push(...children); },
      appendChild(child) { this.children.push(child); },
      set innerHTML(value) { this.children = []; },
    };
  }
  const document = {
    getElementById(id) {
      if (!elements.has(id)) elements.set(id, element());
      return elements.get(id);
    },
    createElement: element,
    createDocumentFragment: element,
  };
  const context = vm.createContext({
    document,
    fetch: () => new Promise(() => {}),
  });
  vm.runInContext(
    fs.readFileSync(path.join(__dirname, "../static/app.js"), "utf8"),
    context,
  );
  const first = { name: "first.pdf", path: "/Volumes/c/s/v/first.pdf" };
  const second = { name: "second.pdf", path: "/Volumes/c/s/v/second.pdf" };
  context.first = first;
  context.second = second;

  vm.runInContext("state.documents = [first, second]; renderDocumentOptions()", context);
  elements.get("document-select").change({target: {value: first.path}});
  assert.equal(vm.runInContext("state.selected.path", context), first.path);
  assert.equal(elements.get("page-name").value, "First");
  elements.get("page-name").value = "My edited name";
  elements.get("document-select").change({target: {value: second.path}});
  assert.equal(vm.runInContext("state.selected.path", context), second.path);
  assert.equal(elements.get("page-name").value, "Second");
  assert.equal(elements.get("document-select").value, second.path);
  elements.get("document-select").change({target: {value: ""}});
  assert.equal(vm.runInContext("state.selected", context), null);
  assert.equal(elements.get("page-name").value, "");

  assert.equal(vm.runInContext('pageNameFromFilename("hELLO_world-EXAMPLE.PDF")', context), "Hello World Example");
  assert.equal(vm.runInContext('pageNameFromFilename("éCOLE.pdf")', context), "École");
  assert.equal(vm.runInContext('pageNameFromFilename("quarterly_REPORT.PPTX")', context), "Quarterly Report");
  assert.equal(vm.runInContext('pageNameFromFilename("sample.JPEG")', context), "Sample");

  elements.get("document-select").change({target: {value: first.path}});
  vm.runInContext("state.documents = [second]; renderDocumentOptions()", context);
  assert.equal(elements.get("document-select").value, first.path);
  assert.match(elements.get("document-select").children[1].textContent, /selected from another folder/);
  elements.get("document-select").change({target: {value: ""}});
  assert.equal(elements.get("document-select").children.length, 2);

  vm.runInContext(`
    globalThis.pending = [];
    getJSON = () => new Promise((resolve, reject) => pending.push({resolve, reject}));
    renderCrumbs = () => {};
    browse("/first");
    browse("/second");
    pending[1].resolve({folders: [], files: [second]});
  `, context);
  await Promise.resolve();
  vm.runInContext("pending[0].resolve({folders: [], files: [first]})", context);
  await Promise.resolve();
  assert.equal(vm.runInContext("state.documents[0].path", context), second.path);
  assert.equal(elements.get("document-select").disabled, false);

  vm.runInContext('browse("/empty"); pending[2].resolve({folders: [], files: []})', context);
  await Promise.resolve();
  assert.equal(elements.get("document-select").disabled, true);
  vm.runInContext('browse("/error"); pending[3].reject(new Error("unavailable"))', context);
  await Promise.resolve();
  assert.equal(elements.get("document-select").disabled, true);
  assert.match(elements.get("entries").textContent, /unavailable/);
});

test("the column divider resizes with keyboard and pointer within its limits", () => {
  const elements = new Map();
  function element() {
    const attributes = { "aria-valuenow": "50" };
    return {
      classList: { add() {}, remove() {}, toggle() {} },
      addEventListener(event, callback) { this[event] = callback; },
      getAttribute(name) { return attributes[name]; },
      setAttribute(name, value) { attributes[name] = String(value); },
      setPointerCapture() {},
      set innerHTML(value) {},
    };
  }
  const grid = {
    style: { setProperty(name, value) { this[name] = value; } },
    getBoundingClientRect() { return { left: 100, width: 1000 }; },
  };
  const document = {
    getElementById(id) {
      if (!elements.has(id)) elements.set(id, element());
      return elements.get(id);
    },
    querySelector() { return grid; },
    createElement: element,
  };
  const context = vm.createContext({
    document,
    fetch: () => new Promise(() => {}),
  });
  vm.runInContext(fs.readFileSync(path.join(__dirname, "../static/app.js"), "utf8"), context);
  const divider = elements.get("column-resizer");
  divider.keydown({ key: "ArrowRight", preventDefault() {} });
  assert.equal(grid.style["--setup-width"], "52%");
  divider.pointerdown({ button: 0, pointerId: 1 });
  divider.pointermove({ clientX: 1000 });
  assert.equal(divider.getAttribute("aria-valuenow"), "65");
  divider.pointermove({ clientX: 100 });
  assert.equal(grid.style["--setup-width"], "28%");
  divider.pointerup();
  divider.pointermove({ clientX: 600 });
  assert.equal(grid.style["--setup-width"], "28%");
});

test("dependent controls follow PDF page count, errors, and selection changes", async () => {
  const elements = new Map();
  function element() {
    return {
      classList: { add() {}, remove() {}, toggle() {} },
      addEventListener(event, callback) { this[event] = callback; },
      appendChild() {},
      set innerHTML(value) {},
    };
  }
  const document = {
    getElementById(id) {
      if (!elements.has(id)) elements.set(id, element());
      return elements.get(id);
    },
    createElement: element,
  };
  const context = vm.createContext({ document, fetch: () => new Promise(() => {}) });
  vm.runInContext(fs.readFileSync(path.join(__dirname, "../static/app.js"), "utf8"), context);
  assert.equal(elements.get("page-name").disabled, true);
  assert.equal(elements.get("page-range").disabled, true);
  assert.equal(elements.get("convert-btn").disabled, true);

  vm.runInContext(`
    $("domain-select").value = "domains/test";
    globalThis.pending = [];
    getJSON = () => new Promise((resolve, reject) => pending.push({resolve, reject}));
    selectFile({name: "first.pdf", path: "/first.pdf"});
  `, context);
  assert.equal(elements.get("page-name").disabled, false);
  assert.equal(elements.get("page-name").value, "First");
  assert.equal(elements.get("page-range").disabled, true);
  assert.equal(elements.get("convert-btn").disabled, true);
  vm.runInContext("pending[0].resolve({page_count: 7})", context);
  await Promise.resolve();
  assert.equal(elements.get("page-range").disabled, false);
  assert.equal(elements.get("convert-btn").disabled, false);
  elements.get("page-range").value = "2-3";

  vm.runInContext('selectFile({name: "second.pdf", path: "/second.pdf"})', context);
  assert.equal(elements.get("page-range").value, "");
  assert.equal(elements.get("page-range").disabled, true);
  assert.equal(elements.get("convert-btn").disabled, true);
  vm.runInContext('pending[1].reject(new Error("unavailable"))', context);
  await Promise.resolve();
  assert.match(elements.get("page-count").textContent, /unavailable/);
  assert.equal(elements.get("page-range").disabled, true);
  assert.equal(elements.get("convert-btn").disabled, true);

  vm.runInContext('selectFile({name: "slides.pptx", path: "/slides.pptx"})', context);
  assert.equal(elements.get("page-count").textContent, "The whole document will be converted.");
  assert.equal(elements.get("page-range").disabled, true);
  assert.equal(elements.get("convert-btn").disabled, false);
  assert.equal(elements.get("page-name").value, "Slides");
  assert.equal(vm.runInContext("pending.length", context), 2);

  vm.runInContext("selectFile(null)", context);
  assert.equal(elements.get("page-count").textContent, "");
  assert.equal(elements.get("page-name").value, "");
  assert.equal(elements.get("page-name").disabled, true);
  assert.equal(elements.get("page-range").disabled, true);
});
