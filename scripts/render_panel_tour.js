"use strict";
// Render the shipped native component in an isolated, fully offline demo host.
const fs = require("node:fs"), path = require("node:path"), vm = require("node:vm"), {pathToFileURL} = require("node:url");
const {chromium} = require("playwright");
const root = path.resolve(__dirname, "..");
const output = path.resolve(process.env.PANEL_TOUR_DIR || path.join(root, "dist/panel-tour"));
const read = file => fs.readFileSync(path.join(root, file), "utf8");
const packageAsset = (name, file) => fs.readFileSync(path.join(path.dirname(require.resolve(name + "/package.json")), file), "utf8");
const inline = source => "<script>\n" + source.replace(/<\/script/gi, "<\\/script") + "\n</script>";
const scenes = [
  {id: "connections", title: "Connections, latency and availability", duration: 4500},
  {id: "automatic", title: "Automatic selection and candidate pool", duration: 4000},
  {id: "subscriptions", title: "Subscription management", duration: 3500},
  {id: "diagnostics-running", title: "Candidate checks in progress", duration: 2000},
  {id: "diagnostics", title: "Protocols, transports and ranked latency", duration: 5000},
  {id: "policies", title: "Bulk policy reassignment and review", duration: 4500},
  {id: "events", title: "Connection and recovery events", duration: 3500},
  {id: "settings", title: "Health settings and versions", duration: 4000},
];
let template = read("assets/demo/unifi-shell.html")
  .replace('<script src="/fixture/react.js"></script>', () => inline(packageAsset("react", "umd/react.production.min.js")))
  .replace('<script src="/fixture/react-dom.js"></script>', () => inline(packageAsset("react-dom", "umd/react-dom.production.min.js")))
  .replace('<script src="/fixture/native-panel.js"></script>', () =>
    inline('if (!location.hash.includes("/settings/vpn/hiddify")) location.hash = "/default/settings/vpn/hiddify";\n' + read("assets/demo/mock-api.js")) + "\n" + inline(read("web/native-panel.js")))
  .replace("</body>", () => inline(read("assets/demo/storyboard.js")) + "\n</body>");
// Inline code is inserted through callbacks: replacement-string $ tokens must
// never rewrite JavaScript. Parse the actual embedded scripts before capture.
for (const [index, script] of [...template.matchAll(/<script>([\s\S]*?)<\/script>/g)].entries())
  new vm.Script(script[1], {filename: "demo-inline-" + index + ".js"});
fs.mkdirSync(path.join(output, "screenshots"), {recursive: true});
fs.mkdirSync(path.join(output, "html"), {recursive: true});
fs.writeFileSync(path.join(output, "index.html"), template);
fs.writeFileSync(path.join(output, "README.txt"), "Hiddify UniFi product tour\n\nOpen index.html in a browser to explore the interface. All data and API responses are illustrative and stay in this document. No gateway, subscription or external service is contacted.\n\nThe html directory contains a ready-to-open mockup for each GIF scene. The screenshots directory contains the original 1440 x 1000 PNG captures.\n");
async function main() {
  const browser = await chromium.launch({headless: true});
  try {
    for (const [index, scene] of scenes.entries()) {
      const file = String(index + 1).padStart(2, "0") + "-" + scene.id;
      const htmlPath = path.join(output, "html", file + ".html");
      fs.writeFileSync(htmlPath, template.replace("<body>", '<body data-demo-scene="' + scene.id + '">'));
      const context = await browser.newContext({viewport: {width: 1440, height: 1000}, deviceScaleFactor: 1, locale: "en-GB", timezoneId: "UTC", reducedMotion: "reduce", colorScheme: "light"});
      const page = await context.newPage(), errors = [];
      page.setDefaultTimeout(15000);
      page.on("pageerror", error => errors.push(error.message));
      await page.route(/^https?:/, route => { errors.push("Unexpected network request: " + new URL(route.request().url()).origin); return route.abort(); });
      await page.goto(pathToFileURL(htmlPath).href);
      await page.waitForFunction(() => document.documentElement.dataset.sceneReady || document.documentElement.dataset.sceneError);
      const sceneError = await page.evaluate(() => document.documentElement.dataset.sceneError);
      if (sceneError || errors.length) throw new Error(scene.id + ": " + [sceneError, ...errors].filter(Boolean).join("; "));
      await page.mouse.move(1435, 995);
      await page.evaluate(() => { if (document.activeElement?.blur) document.activeElement.blur(); window.scrollTo(0, 0); });
      const geometry = await page.evaluate(() => {
        const panel = document.querySelector("[data-hid-panel]");
        const bottom = Math.max(...[...panel.querySelectorAll(".hid-history, .hid-editor, .hid-section, .hid-events, .hid-table")].map(node => node.getBoundingClientRect().bottom), panel.getBoundingClientRect().bottom);
        return {width: document.documentElement.scrollWidth, bottom: Math.ceil(bottom)};
      });
      const screenshot = path.join("screenshots", file + ".png");
      await page.screenshot({path: path.join(output, screenshot), fullPage: false, animations: "disabled"});
      Object.assign(scene, {file: screenshot, html: "html/" + file + ".html", geometry});
      fs.writeFileSync(path.join(output, "manifest.json"), JSON.stringify({width: 1440, height: 1000, scenes}, null, 2) + "\n");
      if (geometry.width > 1440 || geometry.bottom > 1000) throw new Error(scene.id + " does not fit the capture: " + JSON.stringify(geometry));
      console.log("Captured " + scene.id + " at 1440 x 1000");
      await context.close();
    }
    fs.copyFileSync(path.join(output, scenes[0].file), path.join(output, "panel.png"));
    fs.writeFileSync(path.join(output, "manifest.json"), JSON.stringify({width: 1440, height: 1000, scenes}, null, 2) + "\n");
  } finally { await browser.close(); }
}
main().catch(error => { console.error(error); process.exitCode = 1; });
