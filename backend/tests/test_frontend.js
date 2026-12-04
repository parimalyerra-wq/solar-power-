const fs = require("fs");
const path = require("path");
const vm = require("vm");
const assert = require("assert");

const rootDir = path.resolve(__dirname, "..", "..");
const frontendDir = path.join(rootDir, "frontend");

// 1. Check JS syntax in all 5 HTML pages and verify /static/ links
const htmlFiles = [
    "index.html",
    "prediction.html",
    "deviations.html",
    "investigations.html",
    "research.html",
];

for (const file of htmlFiles) {
    const html = fs.readFileSync(path.join(frontendDir, file), "utf8");
    const scripts = [...html.matchAll(/<script(?![^>]*src=)[^>]*>([\s\S]*?)<\/script>/gi)];
    assert(scripts.length > 0, `${file} missing inline script`);
    scripts.forEach((m, idx) => {
        new vm.Script(m[1], { filename: `${file}#script${idx}` });
    });

    const links = [...html.matchAll(/href="\/static\/([^"]+)"/g)].map(m => m[1]);
    for (const rel of links) {
        assert(fs.existsSync(path.join(frontendDir, rel)), `${file} broken link: /static/${rel}`);
    }
    console.log(`Syntax & links OK: ${file}`);
}

const apiCode = fs.readFileSync(path.join(frontendDir, "services", "api.js"), "utf8");
new vm.Script(apiCode, { filename: "frontend/services/api.js" });
console.log("Syntax OK: frontend/services/api.js");

// 2. Test api.js resilience in a VM sandbox (remote Render origin)
(async () => {
    let fetchCalls = [];
    const fakeBadge = { textContent: "", className: "", style: {}, title: "", addEventListener: () => {} };
    const fakeBanner = { id: "", className: "", style: {}, innerHTML: "" };
    const fakeHeader = { insertAdjacentElement: () => {} };

    const sandbox = {
        console,
        AbortController,
        setTimeout,
        clearTimeout,
        URLSearchParams,
        window: {
            location: { hostname: "solar-app.vercel.app", origin: "https://solar-app.vercel.app" },
        },
        document: {
            getElementById: (id) =>
                id === "system-status-badge"
                    ? fakeBadge
                    : id === "system-connection-banner"
                    ? fakeBanner
                    : null,
            querySelector: (sel) => (sel === "header.site-header" ? fakeHeader : null),
            createElement: () => ({ style: {}, className: "", innerHTML: "", appendChild: () => {}, remove: () => {} }),
            body: { appendChild: () => {} },
            addEventListener: () => {},
        },
        requestAnimationFrame: (fn) => fn(),
        fetch: async (url, opts) => {
            fetchCalls.push({ url, method: opts.method });
            if (url.includes("/post-fail")) {
                throw new TypeError("Failed to fetch");
            }
            if (url.includes("/bad-502")) {
                return {
                    ok: false,
                    status: 502,
                    statusText: "Bad Gateway",
                    text: async () => "<html>502 Bad Gateway</html>",
                };
            }
            if (url.includes("/slow-timeout")) {
                return await new Promise((_, reject) => {
                    opts.signal.addEventListener("abort", () => {
                        const e = new Error("Aborted");
                        e.name = "AbortError";
                        reject(e);
                    });
                });
            }
            if (url.includes("/api/health")) {
                await new Promise(r => setTimeout(r, 30));
                return {
                    ok: true,
                    status: 200,
                    text: async () =>
                        JSON.stringify({
                            status: "degraded",
                            ml_model: { available: true },
                            datasets: { daytime_available: true, plant2_inverter_available: true },
                            database: { mysql_connected: false },
                            records_count: 4,
                        }),
                };
            }
            return { ok: true, status: 200, text: async () => "{}" };
        },
    };

    vm.createContext(sandbox);
    vm.runInContext(apiCode, sandbox);

    assert.strictEqual(vm.runInContext("API_BASE", sandbox), "https://solar-power-zkpg.onrender.com");

    // Verify POST never auto-retries
    fetchCalls = [];
    let postErr = null;
    try {
        await sandbox.apiFetch("/post-fail", { method: "POST", body: "{}" });
    } catch (e) {
        postErr = e;
    }
    assert(postErr && postErr.isNetworkError && postErr.isColdStartLikely);
    assert.strictEqual(fetchCalls.length, 1, "POST must not auto-retry");
    console.log("Verified: POST never auto-retries (1 call)");

    // Verify 502 HTML cold-start response handled cleanly
    let bad502Err = null;
    try {
        await sandbox.apiFetch("/bad-502");
    } catch (e) {
        bad502Err = e;
    }
    assert(bad502Err && bad502Err.status === 502 && bad502Err.isColdStartLikely);
    console.log("Verified: 502 HTML cold-start response handled cleanly");

    // Verify AbortController timeout
    let timeoutErr = null;
    try {
        await sandbox.apiFetch("/slow-timeout", { timeoutMs: 25 });
    } catch (e) {
        timeoutErr = e;
    }
    assert(timeoutErr && timeoutErr.isTimeout && timeoutErr.isColdStartLikely);
    console.log("Verified: AbortController timeout handled cleanly");

    // Verify overlapping health checks are skipped
    fetchCalls = [];
    const p1 = sandbox.updateSystemStatusBadge();
    const p2 = sandbox.updateSystemStatusBadge();
    await Promise.all([p1, p2]);
    assert.strictEqual(fetchCalls.length, 1, "Overlapping health checks must be skipped");
    assert.strictEqual(fakeBadge.textContent, "JSON fallback (temp) · 4 logs");
    console.log("Verified: Overlapping health checks prevented & badge updated");
})().catch((err) => {
    console.error(err);
    process.exit(1);
});
