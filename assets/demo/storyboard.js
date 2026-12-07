/* Presentation-only navigation for the unchanged native Hiddify interface. */
(function () {
  "use strict";
  const wait = async (test, description) => {
    const deadline = Date.now() + 12000;
    while (Date.now() < deadline) {
      const result = test();
      if (result) return result;
      await new Promise(resolve => setTimeout(resolve, 30));
    }
    throw new Error("Demo scene did not become ready: " + description);
  };
  const text = node => node.textContent.trim();
  const findButton = label => [...document.querySelectorAll("button")].find(node => text(node) === label);
  const click = async label => (await wait(() => {
    const button = findButton(label);
    return button && !button.disabled && button;
  }, label)).click();
  const tab = async label => {
    const button = [...document.querySelectorAll('[role="tab"]')].find(node => text(node) === label);
    if (!button) throw new Error("Unknown demo tab: " + label);
    button.click();
    await wait(() => button.getAttribute("aria-selected") === "true", label);
  };
  const select = async (label, value) => {
    const field = await wait(() => {
      const node = document.querySelector('select[aria-label="' + label + '"]');
      return node && !node.disabled && [...node.options].some(option => option.value === value) && node;
    }, label);
    field.value = value;
    field.dispatchEvent(new Event("change", {bubbles: true}));
  };
  const check = async label => {
    const field = await wait(() => document.querySelector('input[aria-label="' + label + '"]'), label);
    if (!field.checked) field.click();
  };
  window.playHiddifyScene = async function (scene) {
    await wait(() => document.querySelector("[data-latency-timestamp]"), "connection history");
    if (scene === "automatic") {
      await click("Edit");
      await select("Server selection", "automatic");
      const pool = await wait(() => document.querySelector(".hid-editor .hid-pool"), "server pool");
      pool.open = true;
      await wait(() => pool.querySelectorAll(".hid-pool-options label").length > 0, "candidate choices");
    } else if (scene === "subscriptions") {
      await tab("Subscriptions");
      await click("Edit subscription");
      await wait(() => document.querySelector('input[aria-label="Replacement subscription URL"]'), "subscription editor");
    } else if (scene === "diagnostics-running" || scene === "diagnostics") {
      await tab("Diagnostics");
      await select("Test subscription", "demo");
      const previousJob = window.HiddifyDemo.diagnosticJob?.job_id;
      await click("Test servers");
      await wait(() => window.HiddifyDemo.diagnosticJob?.job_id !== previousJob, "new diagnostic job");
      const status = () => [...document.querySelectorAll(".hid-feedback")].map(node => node.textContent).join(" ");
      await wait(() => /Waiting to test servers|Testing servers/.test(status()), "new job shown in the panel");
      if (scene === "diagnostics") window.HiddifyDemo.completeDiagnostics();
      else {
        window.HiddifyDemo.advance(1700);
        window.HiddifyDemo.scene.diagnosticPhase = "running";
      }
      await wait(() => document.querySelectorAll("[data-result]").length >= 6, "diagnostic rows");
      if (scene === "diagnostics") await wait(() => status().includes("HTTPS tests complete."), "finished diagnostic results");
      else await wait(() => status().includes("Testing servers"), "checks in progress");
    } else if (scene === "policies") {
      await tab("Policies");
      await wait(() => document.querySelectorAll("[data-policy]").length >= 4, "native policies");
      const current = window.HiddifyDemo.networks.find(item => item.name === "Office VPN")._id;
      const target = window.HiddifyDemo.networks.find(item => item.name === "Travel VPN")._id;
      await select("Current interface", current);
      await wait(() => document.querySelectorAll("[data-policy]").length === 4, "filtered policies");
      const rows = [...document.querySelectorAll('[data-policy] input[type="checkbox"]')].filter(node => !node.disabled);
      rows.slice(0, 2).forEach(node => { if (!node.checked) node.click(); });
      await select("Destination VPN", target);
      await click("Review changes");
      await wait(() => document.querySelector('[aria-label="Review policy changes"]'), "policy review");
    } else if (scene === "events") {
      await tab("Events");
      await wait(() => document.querySelectorAll(".hid-events li").length >= 4, "event history");
    } else if (scene === "settings") {
      const gear = await wait(() => document.querySelector('button[aria-label="Settings"]'), "settings button");
      gear.click();
      await wait(() => document.querySelector('input[aria-label="Health check URL"]')?.value, "health settings");
    }
    window.scrollTo(0, 0);
    await new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)));
    document.documentElement.dataset.sceneReady = scene;
    return scene;
  };
  const scene = document.body.dataset.demoScene || "connections";
  window.playHiddifyScene(scene).catch(error => {
    document.documentElement.dataset.sceneError = error.message;
    console.error(error);
  });
}());
