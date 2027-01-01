// Control-flow regression tests for the real JXA source, not a replacement
// implementation. These stubs do not validate macOS Accessibility/JXA APIs.
const assert = require("assert");
const fs = require("fs");
const vm = require("vm");
const source = fs.readFileSync(process.argv[2], "utf8").replace(/^#![^\n]*\n/, "");

function fail() {
  throw new Error("window disappeared or attribute unavailable");
}

function windowWithTitle(title, isMain = false) {
  return {
    attributes: {
      byName: (name) => ({
        value: () => name === "AXMain" ? isMain : title,
      }),
    },
  };
}

// The two Foundation calls that read Safari's localized strings
function foundation(languages) {
  const ObjC = { import: () => {}, deepUnwrap: (x) => x, unwrap: (x) => x };
  const $ = {
    NSFileManager: { defaultManager: {
      contentsOfDirectoryAtPathError: () => Object.keys(languages),
    } },
    NSDictionary: { dictionaryWithContentsOfFile: (path) => {
      const format = languages[path.split("/").at(-2)];
      return { isNil: () => format === null, objectForKey: () => format };
    } },
  };
  return { ObjC, $ };
}

const safariLanguages = {
  "en.lproj": "%@, Private Browsing",
  "th.lproj": "ส่วนตัว%[tt]@",
  "Base.lproj": null,
};

function capture(appName, app = {}, windows = () => [], languages = safariLanguages) {
  const proc = { displayedName: () => appName, windows };
  const result = vm.runInNewContext(source, {
    ...foundation(languages),
    Application: (name) => name === "System Events"
      ? { processes: { whose: () => [proc] } }
      : app,
  }, { timeout: 1000 });
  return JSON.parse(result);
}

let cases = 0;
function check(name, actual, expected) {
  assert.deepStrictEqual(actual, expected, name);
  cases++;
}

const page = { documents: [{ url: () => "https://example.com", name: () => "Example" }] };
const main = (title) => () => [windowWithTitle(title, true)];
check("Safari document", capture("Safari", page, main("Example")),
  { app: "Safari", title: "Example", url: "https://example.com" });

const unread = { get documents() { throw new Error("private page was asked for"); } };
for (const title of ["Secret, Private Browsing", "ส่วนตัวSecret"]) {
  check(`Safari private window: ${title}`, capture("Safari", unread, main(title)),
    { app: "Safari", title: "", incognito: true });
}

const titles = ["Example", "Secret, Private Browsing"];
check("Safari window changes while the page is read", capture("Safari", page,
  () => [windowWithTitle(titles.shift(), true)]),
{ app: "Safari", title: "", incognito: true });

check("Safari without localized formats", capture("Safari", page, main("Example"), {}),
  { app: "Safari", title: "" });

check("Safari no document", capture("Safari", { documents: [] },
  () => [windowWithTitle("DevTools", true)]),
{ app: "Safari", title: "DevTools" });

check("Safari no windows", capture("Safari", { documents: [] }),
  { app: "Safari", title: "No window" });

check("Safari title read fails after URL", capture("Safari", {
  documents: [{ url: () => "https://stale.example", name: fail }],
}, () => [windowWithTitle("Fallback", true)]),
{ app: "Safari", title: "Fallback" });

for (const appName of ["Google Chrome", "Google Chrome Canary", "Chromium", "Brave Browser"]) {
  check(`${appName} normal`, capture(appName, { windows: [{
    activeTab: () => ({ url: () => "https://example.com", name: () => "Example" }),
    mode: () => "normal",
  }] }), { app: appName, title: "Example", url: "https://example.com", incognito: false });
  check(`${appName} incognito`, capture(appName, { windows: [{
    activeTab: () => ({ url: () => "https://private.example", name: () => "Private" }),
    mode: () => "incognito",
  }] }), { app: appName, title: "", incognito: true });
  check(`${appName} incognito tab is not read`, capture(appName, { windows: [{
    activeTab: fail,
    mode: () => "incognito",
  }] }, () => [windowWithTitle("Private", true)]),
  { app: appName, title: "", incognito: true });
  check(`${appName} no windows`, capture(appName, { windows: [] }),
    { app: appName, title: "No window" });
  check(`${appName} title read fails after URL`, capture(appName, { windows: [{
    activeTab: () => ({ url: () => "https://stale.example", name: fail }),
    mode: () => "normal",
  }] }, () => [windowWithTitle("Fallback", true)]),
  { app: appName, title: "Fallback" });
  check(`${appName} mode read fails`, capture(appName, { windows: [{
    activeTab: () => ({ url: () => "https://stale.example", name: () => "Stale" }),
    mode: fail,
  }] }, () => [windowWithTitle("Fallback", true)]),
  { app: appName, title: "Fallback" });
}

for (const appName of ["Firefox", "Firefox Developer Edition"]) {
  check(`${appName} normal`, capture(appName, { windows: [{ name: () => "Example" }] }),
    { app: appName, title: "Example" });
  check(`${appName} no windows`, capture(appName, { windows: [] }),
    { app: appName, title: "No window" });
}

check("unscriptable app", capture("ElectronApp", {}, fail),
  { app: "ElectronApp", title: "No window" });
check("throwing attributes", capture("ElectronApp", {}, () => [{ attributes: { byName: fail } }]),
  { app: "ElectronApp", title: "No window" });
check("main window preferred", capture("Terminal", {}, () => [
  windowWithTitle("zsh"), windowWithTitle("vim", true),
]), { app: "Terminal", title: "vim" });
check("first window fallback", capture("Finder", {}, () => [windowWithTitle("Desktop")]),
  { app: "Finder", title: "Desktop" });
check("empty title preserved", capture("Terminal", {}, () => [windowWithTitle("", true)]),
  { app: "Terminal", title: "" });

console.log(`${cases} JXA control-flow cases passed`);
