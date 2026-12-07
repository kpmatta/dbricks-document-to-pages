const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const test = require("node:test");
const vm = require("node:vm");

function makeContext() {
  const elements = new Map();
  function element() {
    return {
      classList: { add() {}, remove() {} },
      style: {},
      addEventListener(event, callback) { this[event] = callback; },
      appendChild() {},
      scrollIntoView() {},
      focus() {},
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
  const context = vm.createContext({
    document,
    window: { confirm: () => false },
    AbortController,
    setInterval: () => 1,
    clearInterval: () => {},
    fetch: () => new Promise(() => {}),
  });
  vm.runInContext(fs.readFileSync(path.join(__dirname, "../static/app.js"), "utf8"), context);
  return context;
}

test("page ranges default to all and reject invalid bounds", () => {
  const context = makeContext();
  const parse = (input) => {
    context.input = input;
    return vm.runInContext("parsePageRange(input, 150)", context);
  };
  assert.equal(parse("").start, 1);
  assert.equal(parse("").end, 150);
  assert.equal(parse("7").start, 7);
  assert.equal(parse("7").end, 7);
  assert.equal(parse("10 - 100").end, 100);
  for (const value of ["0", "10-9", "1-151", "1,3", "abc"]) {
    assert.throws(() => parse(value));
  }
});

test("inline bold formulas remain readable without turning multiplication into italics", () => {
  const context = makeContext();
  const html = vm.runInContext(
    'renderMarkdown("The value is **P = (1 + r)^n** and **x * y * z**.")',
    context,
  );
  assert.equal(html, "<p>The value is <strong>P = (1 + r)^n</strong> and <strong>x * y * z</strong>.</p>");
  assert.equal(vm.runInContext('renderMarkdown("A *simple* example with **bold** text.")', context),
    "<p>A <em>simple</em> example with <strong>bold</strong> text.</p>");
});

test("preview preserves escaped source text, formulas, and table cells", () => {
  const context = makeContext();
  assert.equal(vm.runInContext(String.raw`renderMarkdown("Value **C\\_t** and \\*literal\\*.\nNext line.")`, context),
    "<p>Value <strong>C_t</strong> and *literal*.<br>Next line.</p>");
  assert.equal(vm.runInContext(String.raw`renderMarkdown("| A | B |\n| --- | --- |\n| x\\|y | first<br>second |")`, context),
    "<table><thead><tr><th>A</th><th>B</th></tr></thead><tbody><tr><td>x|y</td><td>first<br>second</td></tr></tbody></table>");
  assert.equal(vm.runInContext('renderMarkdown("**S<sub>T</sub> + x<sup>2</sup>**")', context),
    "<p><strong>S<sub>T</sub> + x<sup>2</sup></strong></p>");
  assert.equal(vm.runInContext(String.raw`renderMarkdown("Literal \\<sub\\>")`, context),
    "<p>Literal &lt;sub&gt;</p>");
});

test("page count responses for an earlier selection are ignored", async () => {
  const context = makeContext();
  vm.runInContext(`
    globalThis.pending = [];
    getJSON = () => new Promise(resolve => pending.push(resolve));
    renderSelected = () => {};
    browse = () => {};
    selectFile({name: "first.pdf", path: "/first.pdf"});
    selectFile({name: "second.pdf", path: "/second.pdf"});
    pending[1]({page_count: 7});
  `, context);
  await Promise.resolve();
  vm.runInContext("pending[0]({page_count: 50})", context);
  await Promise.resolve();
  assert.equal(vm.runInContext("state.selected.pageCount", context), 7);
  assert.equal(vm.runInContext('$("page-count").textContent', context), "Total pages: 7");
});

test("single-page selection is sent as a page range", async () => {
  const context = makeContext();
  vm.runInContext(`
    globalThis.calls = [];
    postJSON = async (url, body) => {
      calls.push({url, body});
      return url === "/api/convert"
        ? {pages: [{display_name: "Title", body: "Content"}]}
        : {pages: [{status: "created"}]};
    };
    collectPages = () => {};
    logProgress = () => ({classList: {add() {}}});
  `, context);
  await vm.runInContext(
    `convertFile({name: "a.pdf", path: "/Volumes/a/b/c/a.pdf"},
      {domain: "domains/test", publish: false, display_name: "Custom name"}, {start: 7, end: 7, explicit: true})`,
    context,
  );
  assert.equal(context.calls.length, 2);
  assert.equal(context.calls[0].body.page_range, "7");
  assert.equal(context.calls[0].body.display_name, "Custom name");
  assert.equal(context.calls[0].body.defer_create, true);
  assert.equal(context.calls[1].url, "/api/create-page");
  assert.equal(context.calls[1].body.display_name, "Custom name");
  assert.equal(context.calls[1].body.body, "Content");
});

test("all selected pages are sent explicitly for parser validation", async () => {
  const context = makeContext();
  vm.runInContext(`
    globalThis.calls = [];
    postJSON = async (url, body) => {
      calls.push({url, body});
      return url === "/api/convert" ? {pages: [{display_name: "Title", body: "Content"}]} : {pages: []};
    };
    collectPages = () => {};
    logProgress = () => ({classList: {add() {}}});
  `, context);
  await vm.runInContext(
    `convertFile({name: "a.pdf", path: "/Volumes/a/b/c/a.pdf"},
      {domain: "domains/test"}, {start: 1, end: 7, explicit: false})`, context,
  );
  assert.equal(context.calls[0].body.page_range, "1-7");
});

test("non-PDF documents are converted whole without a PDF page range", async () => {
  const context = makeContext();
  vm.runInContext(`
    globalThis.calls = [];
    postJSON = async (url, body) => {
      calls.push({url, body});
      return url === "/api/convert" ? {pages: [{display_name: "Title", body: "Content"}]} : {pages: []};
    };
    collectPages = () => {};
    logProgress = () => ({classList: {add() {}}});
  `, context);
  await vm.runInContext(
    `convertFile({name: "slides.pptx", path: "/Volumes/a/b/c/slides.pptx"},
      {domain: "domains/test"}, null)`, context,
  );
  assert.equal(context.calls.length, 2);
  assert.equal(context.calls[0].body.defer_create, true);
  assert.equal(Object.hasOwn(context.calls[0].body, "page_range"), false);
  assert.equal(context.calls[1].body.body, "Content");
});

test("the conversion workflow starts a whole non-PDF document without a page count", async () => {
  const context = makeContext();
  vm.runInContext(`
    state.selected = {name: "letter.docx", path: "/Volumes/a/b/c/letter.docx", pageCount: null};
    $("domain-select").value = "domains/test";
    $("page-name").value = "Letter";
    $("page-range").value = "";
    $("overwrite").checked = false;
    globalThis.selectionPassed = "not called";
    convertFile = async (file, options, selection) => { selectionPassed = selection; state.createdCount = 1; };
    logProgress = () => {};
  `, context);
  await vm.runInContext("convert()", context);
  assert.equal(context.selectionPassed, null);
});

test("canceling a non-PDF extraction prevents page creation", async () => {
  const context = makeContext();
  vm.runInContext(`
    globalThis.controller = new AbortController();
    globalThis.calls = [];
    postJSON = (url) => {
      calls.push(url);
      return new Promise(resolve => { globalThis.finish = resolve; });
    };
    logProgress = () => ({classList: {add() {}}});
  `, context);
  const pending = vm.runInContext(
    `convertFile({name: "letter.docx", path: "/Volumes/a/b/c/letter.docx"},
      {domain: "domains/test"}, null, {signal: controller.signal})`, context,
  );
  vm.runInContext('controller.abort(); finish({pages: [{display_name: "Title", body: "Content"}]})', context);
  await assert.rejects(pending, { name: "AbortError" });
  assert.deepEqual(Array.from(context.calls), ["/api/convert"]);
});

test("oversized non-PDF files do not create incomplete pages", async () => {
  const context = makeContext();
  vm.runInContext(`
    globalThis.calls = [];
    postJSON = async (url) => { calls.push(url); return {too_large: true}; };
    logProgress = () => ({classList: {add() {}}});
  `, context);
  await vm.runInContext(
    `convertFile({name: "slides.pptx", path: "/Volumes/a/b/c/slides.pptx"},
      {domain: "domains/test"}, null)`, context,
  );
  assert.deepEqual(Array.from(context.calls), ["/api/convert"]);
});

test("warnings are logged and page creation continues automatically", async () => {
  const context = makeContext();
  vm.runInContext(`
    globalThis.messages = [];
    globalThis.calls = [];
    postJSON = async (url, body) => {
      calls.push({url, body});
      return url === "/api/convert"
        ? {pages: [{display_name: "Title", body: "Content"}], warnings: ["Check equation positions."]}
        : {pages: []};
    };
    collectPages = () => {};
    logProgress = (message) => { messages.push(message); return {classList: {add() {}}}; };
  `, context);
  await vm.runInContext(
    `convertFile({name: "a.pdf", path: "/Volumes/a/b/c/a.pdf"},
      {domain: "domains/test"}, {start: 1, end: 1, explicit: false})`, context,
  );
  assert.ok(context.messages.includes("Check equation positions."));
  assert.equal(context.calls.length, 2);
  assert.equal(context.calls[1].url, "/api/create-page");
  assert.equal(context.calls[1].body.body, "Content");
});

test("only selected pages are chunked and merged into one page", async () => {
  const context = makeContext();
  vm.runInContext(`
    globalThis.calls = [];
    postJSON = async (url, body) => {
      calls.push({url, body});
      return url === "/api/create-page"
        ? {pages: [{status: "created"}]}
        : {pages: [{display_name: "Title", body: body.page_range, synonyms: []}]};
    };
    collectPages = () => {};
    logProgress = () => ({classList: {add() {}}});
  `, context);
  await vm.runInContext(
    `convertFile({name: "a.pdf", path: "/Volumes/a/b/c/a.pdf"},
      {domain: "domains/test", publish: false, display_name: "Custom name",
       overwrite: {match: {name: "pages/123"}}}, {start: 20, end: 140, explicit: true})`,
    context,
  );
  assert.deepEqual(
    Array.from(context.calls.slice(0, 3), (call) => call.body.page_range),
    ["20-69", "70-119", "120-140"],
  );
  assert.ok(context.calls.slice(0, 3).every((call) => call.body.defer_create));
  assert.equal(context.calls[3].url, "/api/create-page");
  assert.equal(context.calls[3].body.display_name, "Custom name");
  assert.equal(context.calls[3].body.overwrite.match.name, "pages/123");
  assert.equal(context.calls[3].body.body, "20-69\n\n70-119\n\n120-140");
});

test("overwrite requires confirmation and passes the checked match to conversion", async () => {
  const context = makeContext();
  vm.runInContext(`
    state.selected = {name: "a.pdf", path: "/Volumes/a/b/c/a.pdf", pageCount: 1};
    $("domain-select").value = "domains/test";
    $("page-name").value = "Title";
    $("page-range").value = "";
    $("publish").checked = false;
    $("overwrite").checked = true;
    globalThis.calls = [];
    globalThis.match = {name: "pages/123", display_name: "Title", state: "DRAFT", update_time: "today"};
    postJSON = async () => ({match});
    convertFile = async (file, options) => { calls.push(options); state.createdCount = 1; };
    logProgress = () => {};
  `, context);
  await vm.runInContext("convert()", context);
  assert.equal(context.calls.length, 0);
  vm.runInContext("window.confirm = () => true", context);
  await vm.runInContext("convert()", context);
  assert.equal(context.calls.length, 1);
  assert.equal(context.calls[0].overwrite.match.name, "pages/123");
  vm.runInContext("postJSON = async () => ({match: null})", context);
  await vm.runInContext("convert()", context);
  assert.equal(context.calls.length, 2);
  assert.equal(context.calls[1].overwrite.match, null);
});

test("conversion rejects a blank page name", async () => {
  const context = makeContext();
  vm.runInContext(`
    state.selected = {name: "a.pdf", path: "/Volumes/a/b/c/a.pdf", pageCount: 1};
    $("domain-select").value = "domains/test";
    $("page-name").value = "   ";
    globalThis.calls = 0;
    convertFile = async () => { calls++; };
  `, context);
  await vm.runInContext("convert()", context);
  assert.match(vm.runInContext('$("banner").textContent', context), /Enter a page name/);
  assert.equal(context.calls, 0);
});

test("canceling an in-flight extraction never creates a page", async () => {
  for (const end of [1, 120]) {
    const context = makeContext();
    vm.runInContext(`
      globalThis.controller = new AbortController();
      globalThis.calls = [];
      postJSON = (url, body) => {
        calls.push({url, body});
        return new Promise(resolve => { globalThis.finish = resolve; });
      };
      logProgress = () => ({classList: {add() {}}});
    `, context);
    const pending = vm.runInContext(
      `convertFile({name: "a.pdf", path: "/Volumes/a/b/c/a.pdf"},
        {domain: "domains/test"}, {start: 1, end: ${end}, explicit: true},
        {signal: controller.signal})`,
      context,
    );
    vm.runInContext('controller.abort(); finish({pages: [{display_name: "Title", body: "Content"}]})', context);
    await assert.rejects(pending, { name: "AbortError" });
    assert.equal(context.calls.length, 1);
    assert.equal(context.calls[0].body.defer_create, true);
  }
});

test("canceling page lookup stops the workflow even if the request completes", async () => {
  const context = makeContext();
  vm.runInContext(`
    state.selected = {name: "a.pdf", path: "/Volumes/a/b/c/a.pdf", pageCount: 1};
    $("domain-select").value = "domains/test";
    $("page-name").value = "Title";
    $("page-range").value = "";
    $("publish").checked = false;
    $("overwrite").checked = true;
    globalThis.calls = 0;
    postJSON = () => new Promise(resolve => { globalThis.finish = resolve; });
    convertFile = async () => { calls++; };
  `, context);
  const pending = vm.runInContext("convert()", context);
  vm.runInContext('$("cancel-btn").click(); finish({match: null})', context);
  await pending;
  assert.equal(context.calls, 0);
  assert.match(vm.runInContext('$("banner").textContent', context), /Conversion canceled/);
  assert.equal(vm.runInContext("activeConversion", context), null);
  assert.equal(vm.runInContext('$("cancel-btn").disabled', context), true);
});

test("cancel is disabled once the final page creation starts", async () => {
  const context = makeContext();
  vm.runInContext(`
    state.selected = {name: "a.pdf", path: "/Volumes/a/b/c/a.pdf", pageCount: 1};
    $("domain-select").value = "domains/test";
    $("page-name").value = "Title";
    $("page-range").value = "";
    $("publish").checked = false;
    $("overwrite").checked = false;
    postJSON = async (url) => url === "/api/convert"
      ? {pages: [{display_name: "Title", body: "Content"}]}
      : await new Promise(resolve => { globalThis.finish = resolve; });
    collectPages = () => { state.createdCount = 1; };
    logProgress = () => ({classList: {add() {}}});
  `, context);
  const pending = vm.runInContext("convert()", context);
  await Promise.resolve();
  await Promise.resolve();
  assert.equal(vm.runInContext('$("cancel-btn").disabled', context), true);
  vm.runInContext('$("cancel-btn").click()', context);
  assert.equal(vm.runInContext("activeConversion.controller.signal.aborted", context), false);
  vm.runInContext("finish({pages: [{status: 'created'}]})", context);
  await pending;
});

test("a failed chunk does not create an incomplete page", async () => {
  const context = makeContext();
  vm.runInContext(`
    globalThis.calls = [];
    postJSON = async (url, body) => {
      calls.push({url, body});
      if (calls.length === 2) throw new Error("chunk failed");
      return {pages: [{display_name: "Title", body: "text", synonyms: []}]};
    };
    logProgress = () => ({classList: {add() {}}});
  `, context);
  await vm.runInContext(
    `convertFile({name: "a.pdf", path: "/Volumes/a/b/c/a.pdf"},
      {domain: "domains/test", publish: false}, {start: 1, end: 120, explicit: true})`,
    context,
  );
  assert.equal(context.calls.length, 2);
  assert.ok(context.calls.every((call) => call.url === "/api/convert"));
});
