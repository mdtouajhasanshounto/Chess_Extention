const canvas = document.getElementById('boardCanvas');
const ctx = canvas.getContext('2d');

const statusText = document.getElementById('statusText');
const liveDot = document.getElementById('liveDot');
const metaInfo = document.getElementById('metaInfo');
const refreshBtn = document.getElementById('refreshBtn');
const liveToggle = document.getElementById('liveToggle');
const coordsToggle = document.getElementById('coordsToggle');
const namesToggle = document.getElementById('namesToggle');
const flipBtn = document.getElementById('flipBtn');
const themeSelect = document.getElementById('themeSelect');
const sizeSelect = document.getElementById('sizeSelect');
const saveBtn = document.getElementById('saveBtn');
const openAppBtn = document.getElementById('openAppBtn');

const THEMES = {
  green: { light: '#eeeed2', dark: '#769656', coordLight: '#769656', coordDark: '#eeeed2' },
  brown: { light: '#f0d9b5', dark: '#b58863', coordLight: '#b58863', coordDark: '#f0d9b5' },
  blue:  { light: '#dee3e6', dark: '#8ca2ad', coordLight: '#8ca2ad', coordDark: '#dee3e6' },
  gray:  { light: '#e5e5e5', dark: '#a0a0a0', coordLight: '#888888', coordDark: '#d5d5d5' },
};

let currentBoard = {
  ok: false,
  pieces: [],
  orientation: 'white',
  whiteName: '',
  blackName: '',
  pieceCount: 0,
  url: '',
};
let viewOrientation = 'white';
let autoLive = true;
let pollTimer = null;
let lastSignature = '';
let lastDrawKey = '';
let drawQueued = false;

// Smooth rendering: redraw the canvas only when something actually
// changed (position/settings), at most once per animation frame.
// Polling every second no longer repaints an identical board.
function scheduleDraw(board, { force = false } = {}) {
  const key = [
    boardSignature(board), viewOrientation, themeSelect.value,
    sizeSelect.value, coordsToggle.checked, namesToggle.checked,
  ].join('|');
  if (!force && key === lastDrawKey) return;
  lastDrawKey = key;
  if (drawQueued) return;
  drawQueued = true;
  requestAnimationFrame(() => {
    drawQueued = false;
    drawBoard(board && board.ok ? board : (currentBoard.ok ? currentBoard : { ok: false, pieces: [] }));
    const frame = document.getElementById('boardFrame');
    if (frame) {
      frame.classList.remove('updated');
      void frame.offsetWidth; // restart the fade
      frame.classList.add('updated');
    }
  });
}

function setStatus(text, mode) {
  statusText.textContent = text;
  liveDot.classList.remove('live', 'error');
  if (mode === 'live') liveDot.classList.add('live');
  if (mode === 'error') liveDot.classList.add('error');
}

function boardSignature(board) {
  if (!board || !board.ok) return 'none';
  const pieces = (board.pieces || [])
    .map((p) => `${p.color}${p.type}${p.file}${p.rank}`)
    .sort()
    .join('|');
  return `${board.orientation}|${pieces}|${board.whiteName}|${board.blackName}`;
}

async function getActiveTab() {
  const tabs = await chrome.tabs.query({ active: true, currentWindow: true });
  return tabs[0] || null;
}

function requestBoardFromTab(tabId) {
  return new Promise((resolve) => {
    chrome.tabs.sendMessage(tabId, { type: 'GET_BOARD' }, (response) => {
      if (chrome.runtime.lastError) {
        resolve({ ok: false, error: chrome.runtime.lastError.message || 'No response' });
        return;
      }
      resolve(response || { ok: false, error: 'Empty response' });
    });
  });
}

async function requestBoardViaScripting(tabId) {
  try {
    const results = await chrome.scripting.executeScript({
      target: { tabId },
      func: () => {
        function findBoard() {
          return (
            document.querySelector('wc-chess-board') ||
            document.querySelector('chess-board') ||
            document.querySelector('#board-play-computer') ||
            document.querySelector('.board')
          );
        }
        function deepQueryAll(root, selector) {
          const out = [];
          const walk = (node) => {
            if (!node || !node.querySelectorAll) return;
            node.querySelectorAll(selector).forEach((el) => out.push(el));
            node.querySelectorAll('*').forEach((el) => {
              if (el.shadowRoot) walk(el.shadowRoot);
            });
          };
          walk(root);
          if (root.shadowRoot) walk(root.shadowRoot);
          return out;
        }
        function getOrientation(board) {
          if (!board) return 'white';
          if (board.classList.contains('flipped')) return 'black';
          const flipped = board.getAttribute('data-flipped');
          if (flipped === 'true' || flipped === '1') return 'black';
          if (board.closest && board.closest('.flipped')) return 'black';
          const declared = (board.getAttribute('data-orientation') ||
            board.getAttribute('orientation') || '').toLowerCase();
          if (declared === 'black' || declared === 'white') return declared;
          // Chess.com's current board often has no 'flipped' class (the
          // same gap fixed in content.js): the side whose home-rank
          // pieces sit lower on screen is the side at the bottom.
          try {
            const home = { w: [], b: [] };
            const all = { w: [], b: [] };
            deepQueryAll(board, '.piece, [data-piece]').forEach((el) => {
              const classes = Array.from(el.classList || []);
              let pieceClass = classes.find((c) => /^[wb][prnbqk]$/.test(c));
              if (!pieceClass) {
                const dp = (el.getAttribute('data-piece') || '').toLowerCase();
                if (/^[wb][prnbqk]$/.test(dp)) pieceClass = dp;
              }
              if (!pieceClass) return;
              let y = null;
              const r = el.getBoundingClientRect && el.getBoundingClientRect();
              if (r && r.height > 0) y = r.top + r.height / 2;
              if (y === null) {
                const m = (el.getAttribute('style') || '')
                  .match(/translate\((-?\d+(?:\.\d+)?)%\s*,\s*(-?\d+(?:\.\d+)?)%\)/);
                if (m) y = parseFloat(m[2]);
              }
              if (y === null) return;
              const color = pieceClass[0];
              all[color].push(y);
              const squareClass = classes.find((c) => /^square-\d\d$/.test(c));
              const ds = el.getAttribute('data-square');
              let rank = null;
              if (squareClass) rank = parseInt(squareClass[8], 10);
              else if (ds && /^[a-h][1-8]$/.test(ds)) rank = parseInt(ds[1], 10);
              if (rank !== null && ((color === 'w' && rank <= 2) || (color === 'b' && rank >= 7))) {
                home[color].push(y);
              }
            });
            const avg = (a) => a.reduce((s, v) => s + v, 0) / a.length;
            const pick = (home.w.length && home.b.length) ? home : all;
            if (pick.w.length && pick.b.length) {
              const diff = avg(pick.w) - avg(pick.b);
              if (Math.abs(diff) > 1) return diff > 0 ? 'white' : 'black';
            }
          } catch {}
          return 'white';
        }
        const board = findBoard();
        if (!board) return { ok: false, error: 'No chess board found on this page.' };
        const orientation = getOrientation(board);
        const pieces = [];
        const seen = new Set();
        deepQueryAll(board, '.piece').forEach((el) => {
          const classes = Array.from(el.classList);
          const pieceClass = classes.find((c) => /^[wb][prnbqk]$/.test(c));
          const squareClass = classes.find((c) => /^square-\d\d$/.test(c));
          if (!pieceClass || !squareClass) return;
          const file = parseInt(squareClass[7], 10);
          const rank = parseInt(squareClass[8], 10);
          const key = `${file}${rank}`;
          if (seen.has(key)) return;
          seen.add(key);
          pieces.push({ color: pieceClass[0], type: pieceClass[1], file, rank });
        });
        return { ok: true, orientation, pieces, pieceCount: pieces.length, whiteName: '', blackName: '', url: location.href, ts: Date.now() };
      },
    });
    if (results && results[0] && results[0].result) return results[0].result;
    return { ok: false, error: 'Could not read board via scripting.' };
  } catch (e) {
    return { ok: false, error: String((e && e.message) || e) };
  }
}

async function fetchBoard() {
  const tab = await getActiveTab();
  if (!tab || !tab.id) {
    return { ok: false, error: 'No active tab found.' };
  }
  const url = tab.url || '';
  if (!/https:\/\/www\.chess\.com\//.test(url)) {
    return { ok: false, error: 'Open a Chess.com game page to use this extension.' };
  }

  let res = await requestBoardFromTab(tab.id);
  if (!res.ok && /Receiving end does not exist|Could not establish connection/i.test(res.error || '')) {
    // Content script not ready (page loaded before install). Fallback to scripting.
    res = await requestBoardViaScripting(tab.id);
  }
  return res;
}

function getBoardPixelSize() {
  return parseInt(sizeSelect.value, 10) || 640;
}

function drawBoard(board) {
  const size = getBoardPixelSize();
  const showCoords = coordsToggle.checked;
  const showNames = namesToggle.checked && board && board.ok && (board.whiteName || board.blackName);
  const padding = Math.round(size * 0.03);
  const nameBarH = showNames ? Math.round(size * 0.06) : 0;
  const coordMargin = showCoords ? Math.round(size * 0.035) : 0;

  const boardSize = size;
  const totalWidth = coordMargin + boardSize + padding * 2;
  const totalHeight = padding + nameBarH + boardSize + nameBarH + coordMargin + padding;

  canvas.width = totalWidth;
  canvas.height = totalHeight;
  const maxDisplayWidth = 220; // compact no-scroll popup; export size unchanged
  const displayWidth = Math.min(totalWidth, maxDisplayWidth);
  canvas.style.width = displayWidth + 'px';
  canvas.style.height = 'auto';

  // Background
  ctx.clearRect(0, 0, totalWidth, totalHeight);
  ctx.fillStyle = '#1a1614';
  ctx.fillRect(0, 0, totalWidth, totalHeight);

  const theme = THEMES[themeSelect.value] || THEMES.green;
  const orientation = viewOrientation || 'white';
  const boardX = padding + coordMargin;
  const boardY = padding + nameBarH;
  const sq = boardSize / 8;

  // Names
  if (showNames) {
    const topName = orientation === 'white' ? (board.blackName || 'Black') : (board.whiteName || 'White');
    const bottomName = orientation === 'white' ? (board.whiteName || 'White') : (board.blackName || 'Black');
    ctx.font = `600 ${Math.round(size * 0.028)}px -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, Arial`;
    ctx.fillStyle = '#e8e1da';
    ctx.textBaseline = 'middle';
    ctx.textAlign = 'left';
    ctx.fillText(topName, boardX, padding + nameBarH / 2);
    ctx.fillText(bottomName, boardX, boardY + boardSize + nameBarH / 2);
  }

  // Squares
  for (let r = 0; r < 8; r++) {
    for (let f = 0; f < 8; f++) {
      const file = orientation === 'white' ? f + 1 : 8 - f;
      const rank = orientation === 'white' ? 8 - r : r + 1;
      const isLight = (file + rank) % 2 !== 0;
      ctx.fillStyle = isLight ? theme.light : theme.dark;
      ctx.fillRect(boardX + f * sq, boardY + r * sq, sq, sq);
    }
  }

  // Coordinates
  if (showCoords) {
    ctx.font = `600 ${Math.round(sq * 0.18)}px -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, Arial`;
    ctx.textBaseline = 'alphabetic';
    for (let f = 0; f < 8; f++) {
      const file = orientation === 'white' ? f + 1 : 8 - f;
      const rankForColor = orientation === 'white' ? 1 : 8;
      const isLight = (file + rankForColor) % 2 !== 0;
      const label = String.fromCharCode(96 + file);
      ctx.fillStyle = isLight ? theme.coordLight : theme.coordDark;
      ctx.textAlign = 'center';
      ctx.fillText(label, boardX + f * sq + sq / 2, boardY + boardSize + coordMargin * 0.75);
    }
    ctx.textBaseline = 'middle';
    ctx.textAlign = 'right';
    for (let r = 0; r < 8; r++) {
      const rank = orientation === 'white' ? 8 - r : r + 1;
      const fileForColor = orientation === 'white' ? 1 : 8;
      const isLight = (fileForColor + rank) % 2 !== 0;
      ctx.fillStyle = isLight ? theme.coordLight : theme.coordDark;
      ctx.fillText(String(rank), boardX - coordMargin * 0.25, boardY + r * sq + sq / 2);
    }
  }

  // Pieces
  const pieces = (board && board.ok && Array.isArray(board.pieces)) ? board.pieces : [];
  for (const p of pieces) {
    if (!p || !p.color || !p.type || !p.file || !p.rank) continue;
    const key = `${p.color}${p.type.toUpperCase()}`;
    const img = PIECE_IMAGES[key];
    if (!img) continue;
    const fIndex = orientation === 'white' ? p.file - 1 : 8 - p.file;
    const rIndex = orientation === 'white' ? 8 - p.rank : p.rank - 1;
    const x = boardX + fIndex * sq;
    const y = boardY + rIndex * sq;
    // slight padding for nicer look
    const pad = sq * 0.03;
    ctx.drawImage(img, x + pad, y + pad, sq - pad * 2, sq - pad * 2);
  }

  // Border
  ctx.strokeStyle = '#00000055';
  ctx.lineWidth = 1;
  ctx.strokeRect(boardX + 0.5, boardY + 0.5, boardSize - 1, boardSize - 1);

  // Watermark / small label
  ctx.font = `500 ${Math.max(10, Math.round(size * 0.018))}px -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, Arial`;
  ctx.fillStyle = 'rgba(232,225,218,0.35)';
  ctx.textAlign = 'right';
  ctx.textBaseline = 'bottom';
  ctx.fillText('chess.com', boardX + boardSize - 6, boardY + boardSize - 4);
}

function updateMeta(board) {
  if (!board || !board.ok) {
    metaInfo.textContent = board && board.error ? board.error : 'No board loaded.';
    return;
  }
  const count = board.pieceCount ?? (board.pieces ? board.pieces.length : 0);
  const side = viewOrientation === 'white' ? 'White' : 'Black';
  metaInfo.textContent = `${count} pieces detected • View: ${side} at bottom • ${new Date(board.ts || Date.now()).toLocaleTimeString()}`;
}

async function refreshBoard({ silent = false } = {}) {
  if (!silent) setStatus('Refreshing...', 'live');
  const board = await fetchBoard();
  if (board.ok) {
    currentBoard = board;
    // Keep user's manual flip preference per orientation change? 
    // On first load, sync viewOrientation with board orientation.
    if (!refreshBoard._initialized) {
      viewOrientation = board.orientation || 'white';
      refreshBoard._initialized = true;
    }
    const sig = boardSignature(board);
    lastSignature = sig;
    await PIECE_IMAGE_READY;
    scheduleDraw(currentBoard);
    updateMeta(currentBoard);
    setStatus(autoLive ? 'Live' : 'Updated', 'live');
  } else {
    await PIECE_IMAGE_READY;
    // Keep last good board if we had one, but show error status
    if (currentBoard && currentBoard.ok) {
      scheduleDraw(currentBoard);
      updateMeta(currentBoard);
      setStatus(board.error || 'Not connected', 'error');
    } else {
      scheduleDraw({ ok: false, pieces: [] });
      metaInfo.textContent = board.error || 'No board found.';
      setStatus(board.error || 'Not connected', 'error');
    }
  }
}

function startPolling() {
  stopPolling();
  if (autoLive) {
    pollTimer = setInterval(() => {
      refreshBoard({ silent: true }).catch(() => {});
    }, 1000);
  }
}

function stopPolling() {
  if (pollTimer) {
    clearInterval(pollTimer);
    pollTimer = null;
  }
}

function downloadPng() {
  const board = currentBoard && currentBoard.ok ? currentBoard : { ok: false, pieces: [] };
  // Render at chosen size for export (already rendered)
  drawBoard(board);
  const link = document.createElement('a');
  const ts = new Date();
  const pad = (n) => String(n).padStart(2, '0');
  const name = `chess-board-${ts.getFullYear()}${pad(ts.getMonth() + 1)}${pad(ts.getDate())}-${pad(ts.getHours())}${pad(ts.getMinutes())}${pad(ts.getSeconds())}.png`;
  link.download = name;
  link.href = canvas.toDataURL('image/png');
  link.click();
}

refreshBtn.addEventListener('click', () => {
  refreshBoard({ silent: false }).catch((e) => setStatus(String(e), 'error'));
});

liveToggle.addEventListener('change', () => {
  autoLive = liveToggle.checked;
  if (autoLive) {
    setStatus('Live', 'live');
    startPolling();
    refreshBoard({ silent: true }).catch(() => {});
  } else {
    setStatus('Paused', 'error');
    stopPolling();
  }
});

coordsToggle.addEventListener('change', async () => {
  await PIECE_IMAGE_READY;
  scheduleDraw(currentBoard.ok ? currentBoard : { ok: false, pieces: [] });
});

namesToggle.addEventListener('change', async () => {
  await PIECE_IMAGE_READY;
  scheduleDraw(currentBoard.ok ? currentBoard : { ok: false, pieces: [] });
});

flipBtn.addEventListener('click', async () => {
  viewOrientation = viewOrientation === 'white' ? 'black' : 'white';
  await PIECE_IMAGE_READY;
  scheduleDraw(currentBoard.ok ? currentBoard : { ok: false, pieces: [] });
  updateMeta(currentBoard);
});

themeSelect.addEventListener('change', async () => {
  await PIECE_IMAGE_READY;
  scheduleDraw(currentBoard.ok ? currentBoard : { ok: false, pieces: [] });
  await chrome.storage?.local?.set({ theme: themeSelect.value }).catch(() => {});
});

sizeSelect.addEventListener('change', async () => {
  await PIECE_IMAGE_READY;
  scheduleDraw(currentBoard.ok ? currentBoard : { ok: false, pieces: [] });
  await chrome.storage?.local?.set({ size: sizeSelect.value }).catch(() => {});
});

saveBtn.addEventListener('click', downloadPng);

// SHANTO CHESS AI dashboard — one click, no chrome-extension:// URL to type.
openAppBtn?.addEventListener('click', async () => {
  const url = chrome.runtime.getURL('app.html');
  try {
    await chrome.tabs.create({ url });
  } catch {
    window.open(url, '_blank');
  }
  window.close();
});

// Segmented controls (theme swatches / sizes) drive the hidden selects,
// so all existing settings logic stays exactly the same.
function syncSegmented(containerId, attr, value) {
  document.querySelectorAll(`#${containerId} button`).forEach((btn) => {
    btn.classList.toggle('active', btn.dataset[attr] === String(value));
  });
}
document.querySelectorAll('#themeSegmented button').forEach((btn) => {
  btn.addEventListener('click', () => {
    if (themeSelect.value === btn.dataset.theme) return;
    themeSelect.value = btn.dataset.theme;
    syncSegmented('themeSegmented', 'theme', btn.dataset.theme);
    themeSelect.dispatchEvent(new Event('change'));
  });
});
document.querySelectorAll('#sizeSegmented button').forEach((btn) => {
  btn.addEventListener('click', () => {
    if (sizeSelect.value === btn.dataset.size) return;
    sizeSelect.value = btn.dataset.size;
    syncSegmented('sizeSegmented', 'size', btn.dataset.size);
    sizeSelect.dispatchEvent(new Event('change'));
  });
});

async function restoreSettings() {
  try {
    const stored = await chrome.storage.local.get(['theme', 'size']);
    if (stored.theme && THEMES[stored.theme]) themeSelect.value = stored.theme;
    if (stored.size) sizeSelect.value = stored.size;
    syncSegmented('themeSegmented', 'theme', themeSelect.value);
    syncSegmented('sizeSegmented', 'size', sizeSelect.value);
  } catch {
    // ignore
  }
}

(async function init() {
  await restoreSettings();
  await PIECE_IMAGE_READY;
  scheduleDraw({ ok: false, pieces: [] }, { force: true });
  await refreshBoard({ silent: false });
  startPolling();
})();
