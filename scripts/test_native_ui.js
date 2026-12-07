"use strict";
// Exercise the real native module's rendered controls and requests without
// requiring UniFi's private webpack/React bundle or a browser on the gateway.
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

const source = fs.readFileSync(path.join(__dirname, "../web/native-panel.js"), "utf8");
const LAN_A = "111111111111111111111111";
const LAN_B = "6a9c7338-fd46-4c96-b864-e9ae9422dc82";
const copy = value => JSON.parse(JSON.stringify(value));
function fixture() {
  return {
    version: "0.1.0-alpha.5", mode: "client-test", subscriptions: [],
    provision_disabled_supported: true, network_api_available: true,
    client: {state: "stopped", installed: true, proxy_port: 53180},
    slots: [{slot: 1, engine_staged: true, bridge_staged: true}],
    targets: [{id: LAN_A, name: "Home"}, {id: LAN_B, name: "Test LAN"}],
    native_pilot: {state: "not-provisioned", native_profile: "absent", pbr: "absent"},
    native_dataplane: {state: "stopped", traffic_ready: false},
  };
}
function nodes(tree) {
  if (!tree || typeof tree !== "object") return [];
  if (Array.isArray(tree)) return tree.flatMap(nodes);
  return [tree, ...tree.children.flatMap(nodes)];
}
function text(tree) {
  if (tree === null || tree === undefined || typeof tree === "boolean") return "";
  if (Array.isArray(tree)) return tree.map(text).join("");
  return typeof tree === "object" ? tree.children.map(text).join("") : String(tree);
}

async function harness(state = fixture()) {
  const slots = [], requests = [];
  let cursor = 0, pending = [], dirty = true, tree;
  const api = {state, failProvision: false, provisionResult: null, delayPlan: null};
  const React = {
    createElement(type, props, ...children) {
      return {type, props: props || {}, children: children.flat(Infinity)};
    },
    useState(initial) {
      const index = cursor++;
      if (!(index in slots)) slots[index] = typeof initial === "function" ? initial() : initial;
      return [slots[index], value => {
        const next = typeof value === "function" ? value(slots[index]) : value;
        if (!Object.is(slots[index], next)) {slots[index] = next; dirty = true;}
      }];
    },
    useRef(initial) {
      const index = cursor++;
      if (!(index in slots)) slots[index] = {current: initial};
      return slots[index];
    },
    useEffect(callback, deps) {
      const index = cursor++, previous = slots[index];
      if (!previous || deps.some((item, i) => !Object.is(item, previous.deps[i]))) {
        slots[index] = {deps};
        pending.push(callback);
      }
    },
  };
  const exports = {};
  const webpack = id => id === 602086 ? React : {A: id === 997872 ? "button" : "input"};
  webpack.d = (target, getters) => {
    for (const [name, get] of Object.entries(getters)) Object.defineProperty(target, name, {get});
  };
  async function fetch(url, options = {}) {
    const operation = url.replace("/proxy/network/hiddify-native/api/", "");
    if (!options.method || options.method === "GET") {
      assert.equal(operation, "state");
      return {ok: true, headers: {get: () => "test-csrf"}, json: async () => copy(api.state)};
    }
    const body = JSON.parse(options.body);
    requests.push({operation, body});
    let result, ok = true;
    if (operation === "native/plan") {
      if (api.delayPlan) await api.delayPlan;
      result = {steps: ["Create disabled client", "Create disabled PBR"],
        profile_status: "disabled", route_status: "disabled", kill_switch: true};
    } else if (operation === "native/provision-disabled") {
      if (api.failProvision) {
        ok = false; result = {error: "Provision did not complete; inspect native objects"};
      } else if (api.provisionResult) {
        result = api.provisionResult;
      } else {
        api.state.native_pilot = {state: "ready-disabled", native_profile: "disabled-owned", pbr: "disabled-owned"};
        result = {state: "ready-disabled", profile_verified: true, pbr_verified: true};
      }
    } else if (operation === "native/inspect") {
      result = {pilot: api.state.native_pilot};
    } else if (operation === "endpoints") {
      result = {endpoints: [{id: "endpoint-1", name: "Test server", protocol: "vless"}]};
    } else {
      throw new Error("Unexpected request: " + operation);
    }
    return {ok, json: async () => copy(result)};
  }
  vm.runInNewContext(source, {i: webpack, t: exports, fetch}, {filename: "native-panel.js"});
  async function settle() {
    for (let turn = 0; turn < 12; turn++) {
      if (dirty) {dirty = false; cursor = 0; tree = exports.A();}
      const callbacks = pending; pending = [];
      callbacks.forEach(callback => callback());
      await new Promise(resolve => setImmediate(resolve));
    }
  }
  const driver = {
    api, requests, settle,
    text: () => text(tree),
    find: predicate => nodes(tree).find(predicate),
    button: label => nodes(tree).find(node => node.type === "button" && text(node) === label),
    control(label) {
      const field = nodes(tree).find(node => node.props.className === "hid-field" &&
        node.children.some(child => child?.type === "label" && text(child) === label));
      assert.ok(field, "Missing field: " + label);
      return field.children.find(child => child?.type === "input" || child?.type === "select");
    },
    consent() {
      const label = nodes(tree).find(node => node.type === "label" && text(node).includes("I authorize creation"));
      assert.ok(label, "Missing provisioning confirmation");
      return label.children.find(child => child?.type === "input");
    },
    async change(label, value) {
      const control = this.control(label);
      assert.ok(!control.props.disabled, "Disabled field: " + label);
      control.props.onChange({target: {value}});
      await settle();
    },
    async click(label) {
      const button = this.button(label);
      assert.ok(button, "Missing button: " + label);
      assert.ok(!button.props.disabled, "Disabled button: " + label);
      await button.props.onClick();
      await settle();
    },
    async confirm() {this.consent().props.onChange({target: {checked: true}}); await settle();},
  };
  await settle();
  return driver;
}

async function run() {
  let passed = 0;
  async function test(name, fn) {await fn(); passed++; console.log("PASS " + name);}

  await test("opens native integration with explicit LAN selection and visible versions", async () => {
    const ui = await harness();
    assert.equal(ui.button("UniFi Integration").props["aria-selected"], true);
    assert.equal(ui.control("LAN eligible for future PBR").props.value, "");
    assert.equal(ui.button("Preview changes").props.disabled, true);
    assert.match(ui.text(), /UI v0\.1\.0-alpha\.5 · Backend v0\.1\.0-alpha\.5/);
    assert.match(ui.text(), /Files staged · profile not created/);
    assert.equal(ui.requests.length, 0);
  });
  await test("preview uses the chosen UUID LAN and requires fresh confirmation", async () => {
    const ui = await harness();
    await ui.change("LAN eligible for future PBR", LAN_B);
    await ui.click("Preview changes");
    assert.equal(ui.requests.at(-1).body.target_value, LAN_B);
    assert.equal(ui.consent().props.checked, false);
    assert.equal(ui.button("Create disabled VPN Client + PBR").props.disabled, true);
    assert.match(ui.text(), /LANTest LAN/);
  });
  await test("name and LAN changes invalidate a previously approved preview", async () => {
    const ui = await harness();
    await ui.change("LAN eligible for future PBR", LAN_A);
    await ui.click("Preview changes"); await ui.confirm();
    await ui.change("Profile name", "Test VPN");
    assert.equal(ui.button("Create disabled VPN Client + PBR"), undefined);
    await ui.click("Preview changes");
    assert.equal(ui.consent().props.checked, false);
    await ui.confirm(); await ui.change("LAN eligible for future PBR", LAN_B);
    assert.equal(ui.button("Create disabled VPN Client + PBR"), undefined);
    await ui.click("Preview changes");
    assert.equal(ui.consent().props.checked, false);
  });
  await test("another preview clears prior consent", async () => {
    const ui = await harness();
    await ui.change("LAN eligible for future PBR", LAN_A);
    await ui.click("Preview changes"); await ui.confirm(); await ui.click("Preview changes");
    assert.equal(ui.consent().props.checked, false);
  });
  await test("provision submits the reviewed form and displays verified disabled objects", async () => {
    const ui = await harness();
    await ui.change("Profile name", "Pilot VPN");
    await ui.change("LAN eligible for future PBR", LAN_B);
    await ui.click("Preview changes"); await ui.confirm();
    await ui.click("Create disabled VPN Client + PBR");
    assert.deepEqual(ui.requests.map(request => request.operation), ["native/plan", "native/provision-disabled"]);
    assert.deepEqual(ui.requests.at(-1).body, {
      slot: 1, name: "Pilot VPN", target_type: "NETWORK", target_value: LAN_B, confirmed: true,
    });
    assert.match(ui.text(), /Created · disabled/);
    assert.match(ui.text(), /Created and verified UniFi VPN Client and PBR/);
    assert.equal(ui.button("Create disabled VPN Client + PBR"), undefined);
    assert.equal(ui.button("Preview changes").props.disabled, true);
  });
  await test("removed LAN does not fall back and cannot revive an old approval", async () => {
    const ui = await harness();
    await ui.change("LAN eligible for future PBR", LAN_B);
    await ui.click("Preview changes"); await ui.confirm();
    ui.api.state.targets = [{id: LAN_A, name: "Home"}];
    await ui.click("Refresh");
    assert.equal(ui.control("LAN eligible for future PBR").props.value, "");
    assert.equal(ui.button("Create disabled VPN Client + PBR"), undefined);
    ui.api.state.targets.push({id: LAN_B, name: "Test LAN"});
    await ui.click("Refresh");
    assert.equal(ui.button("Create disabled VPN Client + PBR"), undefined);
  });
  await test("stale UI/backend versions block actions while keeping Refresh available", async () => {
    const state = fixture(); state.version = "0.1.0-alpha.4";
    const ui = await harness(state);
    await ui.change("LAN eligible for future PBR", LAN_A);
    assert.equal(ui.button("Preview changes").props.disabled, true);
    assert.equal(ui.button("Refresh").props.disabled, false);
    assert.match(ui.text(), /loaded UI and backend versions differ/);
    await ui.click("Refresh");
    assert.equal(ui.requests.length, 0);
    await ui.button("Preview changes").props.onClick();
    await ui.settle();
    assert.equal(ui.requests.length, 0, "a disabled handler also rejects the request");
  });
  await test("refreshed prerequisites discard approval and cannot revive it on recovery", async () => {
    const invalidStates = [
      ["Core staging removed", {slots: [{slot: 1, engine_staged: false, bridge_staged: true}]}],
      ["bridge staging removed", {slots: [{slot: 1, engine_staged: true, bridge_staged: false}]}],
      ["native capability removed", {provision_disabled_supported: false}],
      ["UniFi API unavailable", {network_api_available: false}],
      ["backend version changed", {version: "0.1.0-alpha.4"}],
      ["backend version missing", {version: undefined}],
      ["native objects need review", {native_pilot: {state: "manual-review", native_profile: "manual-review", pbr: "manual-review"}}],
    ];
    for (const [label, patch] of invalidStates) {
      const ui = await harness();
      await ui.change("LAN eligible for future PBR", LAN_A);
      await ui.click("Preview changes"); await ui.confirm();
      const previous = copy(ui.api.state);
      Object.assign(ui.api.state, patch);
      await ui.click("Refresh");
      assert.equal(ui.button("Create disabled VPN Client + PBR"), undefined, label + " invalidates preview");
      assert.equal(ui.button("Preview changes").props.disabled, true, label + " disables another preview");
      Object.assign(ui.api.state, previous);
      await ui.click("Refresh");
      assert.equal(ui.button("Create disabled VPN Client + PBR"), undefined, label + " recovery cannot revive approval");
      await ui.click("Preview changes");
      assert.equal(ui.consent().props.checked, false, label + " requires fresh consent");
      assert.ok(ui.requests.every(request => request.operation === "native/plan"));
    }
  });
  await test("a successful HTTP response needs both verified native objects", async () => {
    const incompleteResults = [
      {state: "ready-disabled"},
      {state: "ready-disabled", profile_verified: false, pbr_verified: true},
      {state: "ready-disabled", profile_verified: true, pbr_verified: false},
      {state: "ready-disabled", profile_verified: "true", pbr_verified: true},
      {state: "manual-review", profile_verified: true, pbr_verified: true},
    ];
    for (const result of incompleteResults) {
      const ui = await harness(); ui.api.provisionResult = result;
      await ui.change("LAN eligible for future PBR", LAN_A);
      await ui.click("Preview changes"); await ui.confirm();
      await ui.click("Create disabled VPN Client + PBR");
      assert.match(ui.text(), /Native objects need inspection/);
      assert.doesNotMatch(ui.text(), /Created and verified UniFi VPN Client and PBR/);
      assert.equal(ui.button("Create disabled VPN Client + PBR"), undefined);
      assert.equal(ui.button("Inspect native objects").props.disabled, false);
    }
  });
  await test("rollback handler requires its explicit checkbox confirmation", async () => {
    const ui = await harness();
    const rollback = ui.button("Remove disabled native profile + PBR");
    assert.equal(rollback.props.disabled, true);
    await rollback.props.onClick(); await ui.settle();
    assert.match(ui.text(), /Confirm removal of the disabled Hiddify objects first/);
    assert.equal(ui.requests.length, 0);
  });
  await test("Connections names its local proxy and offers native setup", async () => {
    const state = fixture(); state.slots[0] = {slot: 1, engine_staged: false, bridge_staged: false};
    const ui = await harness(state);
    assert.match(ui.text(), /Installation prepares this panel/);
    await ui.click("Connections");
    assert.ok(ui.button("Start local proxy"));
    assert.match(ui.text(), /Native VPN ClientNot created/);
    await ui.click("Set up native VPN Client");
    assert.equal(ui.button("UniFi Integration").props["aria-selected"], true);
  });
  await test("late preview response cannot restore an obsolete form", async () => {
    const ui = await harness();
    await ui.change("LAN eligible for future PBR", LAN_A);
    let release;
    ui.api.delayPlan = new Promise(resolve => {release = resolve;});
    const change = ui.control("LAN eligible for future PBR").props.onChange;
    const outstanding = ui.button("Preview changes").props.onClick();
    change({target: {value: LAN_B}}); // An event queued before the busy render.
    await ui.settle(); release(); await outstanding; await ui.settle();
    assert.equal(ui.button("Create disabled VPN Client + PBR"), undefined);
    assert.equal(ui.control("LAN eligible for future PBR").props.value, LAN_B);
  });
  await test("a failed provision discards approval instead of offering a blind retry", async () => {
    const ui = await harness(); ui.api.failProvision = true;
    await ui.change("LAN eligible for future PBR", LAN_A);
    await ui.click("Preview changes"); await ui.confirm();
    await ui.click("Create disabled VPN Client + PBR");
    assert.equal(ui.button("Create disabled VPN Client + PBR"), undefined);
    assert.match(ui.text(), /Provision did not complete/);
    assert.equal(ui.button("Inspect native objects").props.disabled, false);
  });
  console.log("Native panel behavior: " + passed + " checks passed.");
}
run().catch(error => {console.error(error); process.exitCode = 1;});
