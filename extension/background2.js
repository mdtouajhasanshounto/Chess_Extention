(() => {
  const API = 'http://127.0.0.1:8765/api/state';

  async function postState(payload) {
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), 2500);
    try {
      const res = await fetch(API, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload || {}),
        signal: controller.signal,
      });
      const text = await res.text();
      let data = null;
      try { data = text ? JSON.parse(text) : null; } catch { data = { raw: text }; }
      return { ok: res.ok, status: res.status, data };
    } catch (err) {
      return { ok: false, status: 0, error: String((err && err.message) || err) };
    } finally {
      clearTimeout(timer);
    }
  }

  // Read-only endpoints the overlay may fetch through the worker, so the
  // request comes from the extension origin instead of the Chess.com page.
  const GET_PATHS = new Set(['/api/fen', '/api/analysis', '/api/health']);

  async function getPython(path) {
    if (!GET_PATHS.has(path)) return { ok: false, status: 0, error: 'path not allowed' };
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), 1500);
    try {
      const res = await fetch('http://127.0.0.1:8765' + path, {
        method: 'GET',
        signal: controller.signal,
      });
      const text = await res.text();
      let data = null;
      try { data = text ? JSON.parse(text) : null; } catch { data = { raw: text }; }
      return { ok: res.ok, status: res.status, data };
    } catch (err) {
      return { ok: false, status: 0, error: String((err && err.message) || err) };
    } finally {
      clearTimeout(timer);
    }
  }

  chrome.runtime.onMessage.addListener((msg, _sender, sendResponse) => {
    if (!msg) return;
    if (msg.type === 'PUSH_STATE') {
      postState(msg.payload)
        .then((result) => sendResponse(result))
        .catch((err) => sendResponse({ ok: false, status: 0, error: String((err && err.message) || err) }));
      return true; // async response
    }
    if (msg.type === 'GET_PYTHON') {
      getPython(msg.path)
        .then((result) => sendResponse(result))
        .catch((err) => sendResponse({ ok: false, status: 0, error: String((err && err.message) || err) }));
      return true; // async response
    }
  });
})();
