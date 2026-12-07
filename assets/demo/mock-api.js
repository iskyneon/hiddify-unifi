/* Illustrative offline data for the unmodified Hiddify UniFi 0.3.4 panel.
 * This adapter never calls a network implementation or stores submitted URLs.
 * It is documentation/demo code, never installed on a gateway.
 */
(function () {
  "use strict";
  const clone = value => JSON.parse(JSON.stringify(value));
  const TOKEN = "hiddify-demo-only-not-a-credential";
  const API = "/proxy/network/hiddify-native/api/";
  const ACTIVE = new Set(["queued", "running", "cancelling"]);
  let serial = 40, offset = 0, model, diagnosticStarted = 0, diagnosticFrozen = false, selectionStarted = 0, selectionPayload = null;
  const now = () => Math.floor((Date.now() + offset) / 1000);
  const millis = () => Date.now() + offset;
  const id = () => (++serial).toString(16).padStart(32, "0");
  const server = (number, name, protocol, transport, security, latency) => ({
    id: number.toString(16).padStart(16, "0"), endpoint_id: number.toString(16).padStart(16, "0"),
    name, protocol, transport, security, compatible: true, reason: "", demo_latency: latency,
  });
  function initial() {
    const servers = {
      demo: [
        server(1, "Amsterdam · WebSocket", "vless", "ws", "tls", 28),
        server(2, "Frankfurt · XHTTP", "vless", "xhttp", "tls", 34),
        server(3, "Helsinki · Reality", "vless", "tcp", "reality", 43),
        server(4, "Paris · WebSocket", "vless", "ws", "tls", 49),
        server(5, "Stockholm · XHTTP", "vless", "xhttp", "tls", 57),
        server(6, "Vienna · Reality", "vless", "tcp", "reality", 63),
        server(7, "London · VMess", "vmess", "ws", "tls", 72),
      ],
      backup: [
        server(8, "Zurich · Trojan", "trojan", "tcp", "tls", 66),
        server(9, "Copenhagen · Shadowsocks", "shadowsocks", "default", "none", 78),
        server(10, "Madrid · XHTTP", "vless", "xhttp", "tls", 91),
      ],
    };
    const network1 = "100000000000000000000001", network2 = "100000000000000000000002";
    const connection = (slot, name, alias, endpoint, patch) => ({
      slot, connection_id: String(slot).repeat(32), name, alias,
      endpoint_id: endpoint.id, endpoint_name: endpoint.name, protocol: endpoint.protocol,
      network_id: slot === 1 ? network1 : network2, enabled: true, native_enabled: true,
      state: "online", message: "", public_ip: "203.0.113." + (20 + slot), latency_ms: slot === 1 ? 31 : 68,
      native_verified: true, native_handshake: true, native_handshake_state: "fresh",
      health_checked: true, healthy: true, policies_available: true, policies: [],
      selection_mode: "automatic", candidate_ids: [], failover_state: "idle", ...patch,
    });
    const networks = [
      {_id: network1, name: "Office VPN", purpose: "vpn-client", enabled: true},
      {_id: network2, name: "Travel VPN", purpose: "vpn-client", enabled: true},
      {_id: "lan-office", name: "Office LAN", purpose: "corporate", enabled: true},
      {_id: "lan-guest", name: "Guest Wi-Fi", purpose: "corporate", enabled: true},
      {_id: "lan-studio", name: "Design studio", purpose: "corporate", enabled: true},
      {_id: "lan-iot", name: "Smart devices", purpose: "corporate", enabled: true},
      {_id: "wan-demo", name: "Primary WAN", purpose: "wan", enabled: true},
    ];
    const route = (n, description, network_id, targets, extra = {}) => ({
      _id: "policy-" + n, description, network_id, enabled: true, kill_switch_enabled: true,
      matching_target: "INTERNET", target_devices: targets, ...extra,
    });
    const routes = [
      route(1, "Office workstations", network1, [{type: "NETWORK", network_id: "lan-office"}]),
      route(2, "Design studio", network1, [{type: "NETWORK", network_id: "lan-studio"}]),
      route(3, "Work laptop", network1, [{type: "CLIENT", client_mac: "02:00:00:00:00:11", name: "Work laptop"}]),
      route(4, "Guest Wi-Fi", network2, [{type: "NETWORK", network_id: "lan-guest"}]),
      route(5, "Living room media", network2, [{type: "CLIENT", client_mac: "02:00:00:00:00:22", name: "Media player"}], {kill_switch_enabled: false}),
      route(6, "Travel tablet", network2, [{type: "CLIENT", client_mac: "02:00:00:00:00:33", name: "Travel tablet"}]),
      route(7, "Demo service domain", network1, [{type: "NETWORK", network_id: "lan-office"}], {matching_target: "DOMAIN", domains: ["workspace.example.net"]}),
      route(8, "Smart device updates", "wan-demo", [{type: "NETWORK", network_id: "lan-iot"}], {enabled: false, kill_switch_enabled: false}),
    ];
    const stamp = now();
    return {
      state: {
        version: "0.3.4", site: "default", mode: "native-connections", activation_supported: true,
        network_api_available: true, native_ui: {state: "current", compositor: "hiddify"}, connection_operation: null,
        subscriptions: [
          {alias: "demo", name: "Demo servers", count: 7, revision: "demo-1", used_by: [], updated_utc: new Date((stamp - 1200) * 1000).toISOString()},
          {alias: "backup", name: "Backup servers", count: 3, revision: "backup-1", used_by: [], updated_utc: new Date((stamp - 3600) * 1000).toISOString()},
        ],
        connections: [
          connection(1, "Office VPN", "demo", servers.demo[0]),
        ],
      },
      servers, networks, routes, diagnosticJob: null,
      settings: {version: "0.3.4", channel: "Release", core_version: "v6.0.0", revision: "settings-1", settings: {
        health_url: "https://example.net/health", health_interval: 10, health_timeout: 8,
        failure_threshold: 3, failover_cooldown: 60, candidate_concurrency: 2,
      }},
      events: [
        {id: 8, timestamp: stamp - 85, name: "Travel VPN", kind: "failover", message: "Switched to Zurich · Trojan. HTTPS checks succeeded."},
        {id: 7, timestamp: stamp - 108, name: "Travel VPN", kind: "health", message: "Three checks failed. Searching the selected backup pool."},
        {id: 6, timestamp: stamp - 720, name: "Office VPN", kind: "health", message: "Connection healthy. Median HTTPS response: 31 ms."},
        {id: 5, timestamp: stamp - 1200, name: "Demo servers", kind: "subscription", message: "Subscription refreshed. Seven candidate servers available."},
        {id: 4, timestamp: stamp - 2700, name: "Hiddify", kind: "policies", message: "Office workstations and Design studio assigned to Office VPN."},
        {id: 3, timestamp: stamp - 4200, name: "Office VPN", kind: "selection", message: "Automatic selection chose Amsterdam · WebSocket."},
        {id: 2, timestamp: stamp - 4400, name: "Hiddify", kind: "diagnostics", message: "Server check completed. Seven candidates measured."},
        {id: 1, timestamp: stamp - 8100, name: "Hiddify", kind: "settings", message: "Health-check interval set to 10 seconds."},
      ],
    };
  }
  function sync() {
    for (const row of model.state.connections) {
      row.policies = model.routes.filter(route => route.network_id === row.network_id).map(route => ({id: route._id, name: route.description, enabled: route.enabled, kill_switch_enabled: route.kill_switch_enabled}));
      const network = model.networks.find(item => item._id === row.network_id);
      if (network) Object.assign(network, {name: row.name, enabled: row.enabled});
    }
    for (const item of model.state.subscriptions) {
      item.count = (model.servers[item.alias] || []).length;
      item.used_by = model.state.connections.filter(row => row.alias === item.alias).map(row => ({slot: row.slot, connection_id: row.connection_id, name: row.name}));
    }
  }
  function event(name, message, kind = "demo") {
    model.events.unshift({id: id(), timestamp: now(), name, kind, message});
    model.events = model.events.slice(0, 100);
  }
  function history(hours = 24) {
    const end = now(), start = end - (hours === 1 ? 1 : 24) * 3600;
    return {start, end, updated: end, connections: model.state.connections.map(row => {
      const raw = row.slot === 2 ? [
        {start, end: end - 7200, state: "online"},
        {start: end - 7200, end: end - 7080, state: "offline"},
        {start: end - 7080, end: end - 6990, state: "failover"},
        {start: end - 6990, end: end - 110, state: "online"},
        {start: end - 110, end: end - 85, state: "offline"},
        {start: end - 85, end, state: row.enabled ? "failover" : "disabled"},
      ] : [
        {start, end: end - 17200, state: "online"},
        {start: end - 17160, end: end - 7300, state: "online"},
        {start: end - 7300, end: end - 7240, state: "offline"},
        {start: end - 7240, end: end - 7120, state: "failover"},
        {start: end - 7120, end: end - 240, state: "online"},
        {start: end - 240, end, state: row.enabled ? "online" : "disabled"},
      ];
      const segments = raw.map(item => ({...item, start: Math.max(start, item.start), end: Math.min(end, item.end)})).filter(item => item.end > item.start);
      const points = Array.from({length: 30}, (_, n) => ({timestamp: end - 290 + n * 10,
        latency_ms: row.enabled ? Math.round((row.slot === 2 ? 68 : 31) + Math.sin(n * .7 + row.slot) * 5 + Math.cos(n * .29) * 3 + (row.slot === 2 && n === 20 ? 18 : 0)) : null}));
      return {connection_id: row.connection_id, slot: row.slot, name: row.name, segments,
        availability: row.slot === 2 ? 99.8 : hours === 1 ? 100 : 99.9, observed_seconds: end - start - (row.slot === 2 || hours === 1 ? 0 : 40),
        latency: {start: end - 300, end, gap_seconds: 25, points}};
    })};
  }
  function endpointRows(alias) {
    return (model.servers[alias] || []).map(({demo_latency, ...entry}) => clone(entry));
  }
  function startDiagnostics(alias = "demo", candidateIds = []) {
    const subscription = model.state.subscriptions.find(item => item.alias === alias);
    if (!subscription) throw Error("Choose an existing demo subscription.");
    const candidates = endpointRows(alias).filter(item => !candidateIds.length || candidateIds.includes(item.id));
    if (!candidates.length) throw Error("Select at least one demo server.");
    diagnosticStarted = millis(); diagnosticFrozen = false;
    model.diagnosticJob = {job_id: id(), alias, subscription_revision: subscription.revision, candidate_ids: clone(candidateIds),
      state: "queued", created_at: now(), started_at: null, finished_at: null, updated_at: now(), error_code: null,
      results: candidates.map(item => ({...item, state: "queued", healthy: false, success_count: 0, sample_count: 0,
        requested_samples: 3, latency_ms: null, checked_at: null, public_ip: null, error_code: null}))};
    return model.diagnosticJob;
  }
  function completeResult(row) {
    const item = Object.values(model.servers).flat().find(entry => entry.id === row.id);
    Object.assign(row, {state: "healthy", healthy: true, success_count: 3, sample_count: 3,
      latency_ms: item?.demo_latency || 48, checked_at: now(), public_ip: "203.0.113.80", error_code: null});
  }
  function completeDiagnostics() {
    if (!model.diagnosticJob) startDiagnostics();
    diagnosticFrozen = false;
    model.diagnosticJob.results.forEach(completeResult);
    Object.assign(model.diagnosticJob, {state: "completed", started_at: model.diagnosticJob.started_at || now() - 5, finished_at: now(), updated_at: now()});
    return model.diagnosticJob;
  }
  function applyConnection(payload, existing) {
    const alias = payload.alias || existing?.alias;
    const pool = model.servers[alias] || [];
    const candidates = payload.candidate_ids || existing?.candidate_ids || [];
    const automatic = (payload.selection_mode || existing?.selection_mode) === "automatic";
    const selected = automatic ? pool.filter(item => !candidates.length || candidates.includes(item.id)).sort((a, b) => a.demo_latency - b.demo_latency)[0]
      : pool.find(item => item.id === payload.endpoint_id) || pool.find(item => item.id === existing?.endpoint_id)
        || pool.find(item => !candidates.length || candidates.includes(item.id));
    if (!selected) throw Error("Choose an existing demo server.");
    const slot = existing?.slot || [1, 2, 3, 4].find(value => !model.state.connections.some(row => row.slot === value));
    if (!slot) throw Error("This demo supports at most four connections.");
    const row = existing || {slot, connection_id: id(), network_id: "demo-vpn-" + slot, policies: []};
    const enabled = payload.enabled ?? row.enabled ?? true;
    Object.assign(row, {name: payload.name || row.name || "New VPN", alias, endpoint_id: selected.id,
      endpoint_name: selected.name, protocol: selected.protocol, enabled, native_enabled: enabled, native_verified: true,
      state: enabled ? "online" : "disabled", healthy: enabled, health_checked: enabled, policies_available: true,
      latency_ms: enabled ? selected.demo_latency : null, public_ip: enabled ? "203.0.113." + (20 + slot) : null,
      selection_mode: payload.selection_mode || row.selection_mode || "manual", candidate_ids: clone(candidates), failover_state: "idle", message: ""});
    if (!existing) {model.state.connections.push(row); model.networks.push({_id: row.network_id, name: row.name, purpose: "vpn-client", enabled});}
    sync(); return row;
  }
  function completeSelection() {
    const job = model.state.connection_operation;
    if (!job || !ACTIVE.has(job.state)) return job;
    const existing = model.state.connections.find(row => row.connection_id === job.connection_id);
    const row = applyConnection(selectionPayload, existing);
    Object.assign(job, {state: "completed", phase: "finished", tested: job.total, healthy: job.total,
      cancellable: false, message: "Fastest healthy demo server selected.", result: {slot: row.slot, connection_id: row.connection_id}});
    event(row.name, "Automatic server selection completed.", "selection"); return job;
  }
  function tick() {
    const job = model.diagnosticJob;
    if (job && ACTIVE.has(job.state)) {
      const elapsed = millis() - diagnosticStarted;
      if (job.state === "cancelling") {
        Object.assign(job, {state: "cancelled", finished_at: now(), error_code: "cancelled"});
        job.results.filter(row => row.state !== "healthy").forEach(row => Object.assign(row, {state: "cancelled", healthy: false, error_code: "cancelled"}));
      } else if (!diagnosticFrozen) {
        job.state = elapsed < 300 ? "queued" : "running";
        if (job.state === "running") job.started_at = job.started_at || now();
        job.results.forEach((row, n) => {
          const progress = elapsed - Math.floor(n / 2) * 950;
          if (progress >= 1300) completeResult(row);
          else if (progress >= 300) Object.assign(row, {state: "checking", sample_count: Math.min(2, Math.floor(progress / 430)), success_count: Math.min(2, Math.floor(progress / 430))});
        });
        if (job.results.every(row => row.state === "healthy")) completeDiagnostics();
      }
      job.updated_at = now();
    }
    const selection = model.state.connection_operation;
    if (selection && ACTIVE.has(selection.state)) {
      if (selection.state === "cancelling") Object.assign(selection, {state: "cancelled", phase: "finished", cancellable: false, message: "Server selection cancelled."});
      else if (millis() - selectionStarted > 4500) completeSelection();
      else Object.assign(selection, {state: "running", phase: "selecting", tested: Math.min(selection.total, Math.floor((millis() - selectionStarted) / 700)), message: "Measuring demo servers…"});
    }
    sync();
  }
  function response(body, status = 200) {
    return new Response(JSON.stringify(body), {status, headers: {"Content-Type": "application/json", "X-CSRF-Token": TOKEN, "Cache-Control": "no-store"}});
  }
  function wait(signal) {
    return new Promise((resolve, reject) => {
      const abort = () => {clearTimeout(timer); reject(new DOMException("Demo request cancelled", "AbortError"));};
      const timer = setTimeout(() => {signal?.removeEventListener("abort", abort); resolve();}, 55);
      if (signal?.aborted) abort(); else signal?.addEventListener("abort", abort, {once: true});
    });
  }
  const requests = [], blocked = [];
  async function fetchOffline(input, options = {}) {
    const value = typeof input === "string" ? input : input?.url;
    let url;
    try {url = new URL(value, window.location.href);} catch {return response({error: "Invalid offline demo request."}, 400);}
    if (url.origin !== window.location.origin) {blocked.push({reason: "external-request"}); return response({error: "Offline demo: external requests are disabled."}, 403);}
    const path = url.pathname, method = (options.method || "GET").toUpperCase();
    const routes = /^\/proxy\/network\/v2\/api\/site\/default\/trafficroutes(?:\/([A-Za-z0-9_-]+))?$/.exec(path);
    const networks = path === "/proxy/network/api/s/default/rest/networkconf";
    const panel = path.startsWith(API) ? path.slice(API.length) : null;
    if (!panel && !routes && !networks) {blocked.push({reason: "unknown-request"}); return response({error: "Offline demo: this API route is not implemented."}, 404);}
    requests.push({path, method, timestamp: now()});
    await wait(options.signal); tick();
    try {
      const payload = options.body ? JSON.parse(options.body) : {};
      if (routes) {
        if (method === "GET") return response({data: clone(model.routes)});
        if (method !== "PUT" || !routes[1] || payload._id !== routes[1]) throw Error("Use an existing demo policy.");
        const index = model.routes.findIndex(row => row._id === routes[1]);
        if (index < 0) throw Error("Demo policy no longer exists.");
        model.routes[index] = clone(payload); sync(); event("Policies", "Updated " + (payload.description || "demo policy") + ".", "policies");
        return response({data: [clone(payload)]});
      }
      if (networks) return method === "GET" ? response({data: clone(model.networks)}) : response({error: "Demo networks are read-only."}, 405);
      if (panel === "state") return response(model.state);
      if (panel === "endpoints") return response({endpoints: endpointRows(payload.alias)});
      if (panel === "history") return response(history(payload.hours));
      if (panel === "events/list") return response({events: model.events.slice(0, payload.limit || 100), updated: now()});
      if (panel === "settings/get") return response(model.settings);
      if (panel === "settings/update") {
        if (payload.revision !== model.settings.revision) throw Error("Settings changed. Reload before saving.");
        model.settings.settings = clone(payload.settings); model.settings.revision = id(); event("Hiddify", "Monitoring settings updated.", "settings"); return response(model.settings);
      }
      if (panel === "diagnostics/status") {
        if (payload.job_id && payload.job_id !== model.diagnosticJob?.job_id) throw Error("This demo check was replaced. Reopen Diagnostics.");
        return response(model.diagnosticJob);
      }
      if (panel === "diagnostics/start") {
        if (ACTIVE.has(model.diagnosticJob?.state)) throw Error("A demo server check is already running.");
        return response(startDiagnostics(payload.alias, payload.candidate_ids || []));
      }
      if (panel === "diagnostics/cancel") {
        if (payload.job_id !== model.diagnosticJob?.job_id) throw Error("Choose the current demo check.");
        model.diagnosticJob.state = "cancelling"; return response(model.diagnosticJob);
      }
      if (panel.startsWith("subscription/")) {
        const item = model.state.subscriptions.find(row => row.alias === payload.alias);
        if (panel === "subscription/add") {
          if (item) throw Error("This demo subscription alias already exists.");
          model.servers[payload.alias] = clone(model.servers.demo || initial().servers.demo);
          model.state.subscriptions.push({alias: payload.alias, name: payload.name || payload.alias, count: model.servers[payload.alias].length, revision: id(), used_by: [], updated: now()});
          sync(); return response({alias: payload.alias, count: model.servers[payload.alias].length});
        }
        if (!item) throw Error("Demo subscription no longer exists.");
        if (panel === "subscription/refresh") {item.revision = id(); item.updated_utc = new Date(now() * 1000).toISOString(); event(item.name, "Demo servers refreshed.", "subscription"); return response(item);}
        if (payload.revision !== item.revision) throw Error("Subscription changed. Refresh before retrying.");
        if (panel === "subscription/update") {item.name = payload.name; item.revision = id(); return response(item);}
        if (panel === "subscription/delete") {
          if (item.used_by.length) throw Error("Remove this subscription's demo connections first.");
          model.state.subscriptions = model.state.subscriptions.filter(row => row !== item); delete model.servers[payload.alias]; return response({deleted: true});
        }
      }
      if (panel === "connections/operation/status") return response(model.state.connection_operation);
      if (panel === "connections/operation/cancel") {
        const job = model.state.connection_operation;
        if (job?.job_id !== payload.job_id || !job.cancellable) throw Error("Choose a cancellable demo operation.");
        Object.assign(job, {state: "cancelling", cancellable: false}); return response(job);
      }
      if (["connections/create", "connections/update", "connections/enable", "connections/delete"].includes(panel)) {
        const existing = model.state.connections.find(row => row.slot === payload.slot);
        if (panel !== "connections/create" && (!existing || existing.connection_id !== payload.connection_id)) throw Error("The demo connection changed. Refresh and retry.");
        if (panel === "connections/delete") {
          if (existing.policies.length) throw Error("Reassign this connection's demo policies before deleting it.");
          model.state.connections = model.state.connections.filter(row => row !== existing); model.networks = model.networks.filter(row => row._id !== existing.network_id); sync(); return response({deleted: true});
        }
        if (payload.enabled === false && model.state.connection_operation?.connection_id === existing?.connection_id && ACTIVE.has(model.state.connection_operation?.state)) Object.assign(model.state.connection_operation, {state: "cancelled", phase: "finished", cancellable: false});
        if (payload.enabled && (payload.selection_mode || existing?.selection_mode) === "automatic") {
          if (ACTIVE.has(model.state.connection_operation?.state)) throw Error("Automatic demo selection is already running.");
          selectionPayload = clone(payload); selectionStarted = millis();
          model.state.connection_operation = {job_id: id(), request_id: payload.request_id || id(), kind: panel.split("/")[1], slot: existing?.slot ?? null, connection_id: existing?.connection_id ?? null,
            name: payload.name || existing?.name, state: "queued", phase: "queued", tested: 0, total: (model.servers[payload.alias || existing?.alias] || []).length, healthy: 0,
            cancellable: true, message: "Server selection queued.", error_code: null, result: null};
          return response({operation: model.state.connection_operation});
        }
        const row = applyConnection(payload, existing); event(row.name, row.enabled ? "Demo connection is online." : "Demo connection stopped.", "connection"); return response(row);
      }
      return response({error: "Offline demo: this operation is not implemented."}, 404);
    } catch (error) {return response({error: error.message || "Offline demo operation failed."}, 409);}
  }
  function reset() {
    model = initial(); selectionPayload = null; sync(); startDiagnostics("demo"); completeDiagnostics();
    return model.state;
  }
  reset();
  window.fetch = fetchOffline;
  window.HiddifyDemo = {
    get state() {return model.state;}, get servers() {return model.servers;}, get networks() {return model.networks;},
    get routes() {return model.routes;}, get events() {return model.events;}, get settings() {return model.settings;},
    get diagnosticJob() {return model.diagnosticJob;},
    get diagnosticPhase() {return model.diagnosticJob?.state || "idle";},
    set diagnosticPhase(value) {
      if (value === "completed") completeDiagnostics();
      else if (value === "queued" || value === "running") {
        // A scene changes the current job's presentation. Creating a new ID
        // here would invalidate the ID already held by the panel's poller.
        if (!model.diagnosticJob) startDiagnostics("demo");
        const job = model.diagnosticJob;
        const previouslyActive = ACTIVE.has(job.state);
        if (!previouslyActive) {
          diagnosticStarted = millis();
          job.results.forEach(row => Object.assign(row, {state: "queued", healthy: false,
            success_count: 0, sample_count: 0, latency_ms: null, checked_at: null,
            public_ip: null, error_code: null}));
        }
        Object.assign(job, {state: value, finished_at: null, updated_at: now(), error_code: null});
        if (value === "queued") diagnosticStarted = millis();
        else {
          job.started_at = job.started_at || now();
          job.results.filter(row => row.state === "queued").slice(0, 2).forEach(row =>
            Object.assign(row, {state: "checking", sample_count: 1, success_count: 1}));
        }
      }
      else if (value === "cancelled" && model.diagnosticJob) {model.diagnosticJob.state = "cancelling"; tick();}
    },
    requests, blockedRequests: blocked, networkRequests: 0, fetch: fetchOffline, history,
    startDiagnostics, completeDiagnostics, restartDiagnostics: () => startDiagnostics(model.diagnosticJob?.alias || "demo"),
    completeSelection, tick, sync, reset, advance: ms => {offset += Number(ms) || 0; tick();},
  };
  window.HiddifyDemo.scene = {
    get diagnosticPhase() {return window.HiddifyDemo.diagnosticPhase;},
    set diagnosticPhase(value) {window.HiddifyDemo.diagnosticPhase = value; diagnosticFrozen = value === "running" || value === "queued";},
  };
})();
