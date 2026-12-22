'use strict';
/* SHANTO CHESS AI — web app shell (Phase 1).
   Python (127.0.0.1:8765) is the brain: game archive + stats come from
   its local API, so this page works offline while the Python app runs. */

const API = 'http://127.0.0.1:8765';
const $ = (id) => document.getElementById(id);
const els = {
  title: $('pageTitle'), banner: $('banner'), py: $('pyStatus'),
  stTotal: $('stTotal'), stWinRate: $('stWinRate'), stWdl: $('stWdl'),
  stAcc: $('stAcc'), stWins: $('stWins'), trend: $('trend'),
  trendEmpty: $('trendEmpty'), recent: $('recentList'),
  search: $('search'), gamesBody: $('gamesBody'), gamesEmpty: $('gamesEmpty'),
  importPgn: $('importPgn'), importBtn: $('importBtn'), importMsg: $('importMsg'),
};
const state = { page: 'dashboard', result: '', color: '', q: '', games: [],
  theme: '', openingColor: 'white', openings: null, progressRange: '10',
  puzzles: [], puzzleIdx: 0, selectedSq: null, hintStage: 0,
  attempted: new Set(), puzzleDone: false, puzzleFen: '' };
const TITLES = { dashboard: 'Dashboard', games: 'Games', weaknesses: 'My Weaknesses',
  training: 'Training', openings: 'Openings', opponents: 'Opponents',
  progress: 'Progress', settings: 'Settings' };

function esc(s) {
  return String(s ?? '').replace(/&/g, '&amp;').replace(/</g, '&lt;')
    .replace(/>/g, '&gt;').replace(/"/g, '&quot;').replace(/'/g, '&#39;');
}
async function api(path, body) {
  const opts = body === undefined
    ? { method: 'GET' }
    : { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) };
  const res = await fetch(API + path, opts);
  if (!res.ok) throw new Error('HTTP ' + res.status);
  return res.json();
}
function showBanner(html, kind) {
  els.banner.innerHTML = html;
  els.banner.className = 'banner ' + (kind || '');
}
function hideBanner() { els.banner.className = 'banner hidden'; els.banner.innerHTML = ''; }
function pythonOff() {
  els.py.textContent = '● Python বন্ধ';
  els.py.className = 'pill bad';
  showBanner('⚠ Python app চালু নেই — আগে <b>LAUNCH_LIVE_ANALYZER.bat</b> চালাও, তারপর আবার চেষ্টা করো।' +
    '<button class="btn" type="button" id="retryBtn">আবার চেষ্টা করো</button>', 'error');
  const b = $('retryBtn');
  if (b) b.addEventListener('click', loadAll);
}
function resultKind(g) {
  if (!g || !g.result || g.result === '*') return '';
  if (g.result === '1/2-1/2') return 'draw';
  const userWon = (g.result === '1-0' && g.userSide === 'W') ||
    (g.result === '0-1' && g.userSide === 'B');
  return userWon ? 'win' : 'loss';
}
function resultHtml(g) {
  const k = resultKind(g);
  const label = { win: '✓ জয়', loss: '✕ হার', draw: '½ ড্র' }[k] || esc(g.result || '—');
  return `<span class="res ${k}">${label}</span>`;
}
function accHtml(g) {
  const a = g.accuracy;
  if (typeof a !== 'number' || !Number.isFinite(a)) return '<span class="acc acc-none">—</span>';
  const cls = a >= 85 ? 'acc-hi' : a >= 70 ? 'acc-mid' : 'acc-lo';
  return `<span class="acc ${cls}">${a.toFixed(1)}%</span>`;
}
function fmtDate(d) {
  if (!d) return '—';
  const t = new Date(d);
  return Number.isNaN(t.getTime()) ? esc(d)
    : t.toLocaleDateString('en-GB', { day: '2-digit', month: 'short', year: 'numeric' });
}
function openReview(id) {
  const rel = 'review.html?game=' + encodeURIComponent(id);
  let url = rel;
  try { url = new URL(rel, window.location.href).href; } catch {}
  window.__lastReviewUrl = url;
  // Brave/Chrome extension page: tabs.create is most reliable; fall back to
  // same-tab navigation if the API is unavailable or fails.
  try {
    if (typeof chrome !== 'undefined' && chrome.tabs && chrome.tabs.create) {
      const r = chrome.tabs.create({ url });
      if (r && typeof r.catch === 'function') r.catch(() => { window.location.href = url; });
      return;
    }
  } catch {}
  window.location.href = url;
}

/* ---------------- pages ---------------- */
function setPage(page) {
  state.page = page;
  document.querySelectorAll('#nav button').forEach((b) =>
    b.classList.toggle('active', b.dataset.page === page));
  els.title.textContent = TITLES[page] || page;
  ['dashboard', 'games', 'weaknesses', 'training', 'openings', 'opponents',
    'progress', 'settings'].forEach((p) =>
    $('page-' + p).classList.toggle('hidden', page !== p));
  if (page === 'weaknesses') loadWeaknesses();
  if (page === 'training') loadTraining();
  if (page === 'openings') loadOpenings();
  if (page === 'opponents') loadOpponents();
  if (page === 'progress') loadProgress();
}
document.querySelectorAll('#nav button').forEach((b) =>
  b.addEventListener('click', () => setPage(b.dataset.page)));

/* ---------------- dashboard ---------------- */
function renderStats(stats) {
  const s = stats || {};
  els.stTotal.textContent = s.total ?? 0;
  els.stWins.textContent = s.wins ?? 0;
  els.stWdl.textContent = `${s.wins ?? 0} জয় · ${s.draws ?? 0} ড্র · ${s.losses ?? 0} হার`;
  els.stWinRate.textContent = (typeof s.winRate === 'number') ? s.winRate.toFixed(1) + '%' : '—';
  els.stAcc.textContent = (typeof s.avgAccuracy === 'number') ? s.avgAccuracy.toFixed(1) + '%' : '—';
}
function drawTrend(games) {
  const pts = games.filter((g) => typeof g.accuracy === 'number').slice().reverse();
  const ctx = els.trend.getContext && els.trend.getContext('2d');
  els.trendEmpty.classList.toggle('hidden', pts.length > 0);
  if (!ctx) return;
  const W = els.trend.width, H = els.trend.height, pad = 26;
  ctx.clearRect(0, 0, W, H);
  ctx.strokeStyle = 'rgba(242,231,211,.28)'; ctx.lineWidth = 1;
  [0, 50, 100].forEach((v) => {
    const y = H - pad - (v / 100) * (H - pad * 2);
    ctx.beginPath(); ctx.moveTo(pad, y); ctx.lineTo(W - 8, y); ctx.stroke();
    ctx.fillStyle = '#b7a68c'; ctx.font = '11px system-ui'; ctx.fillText(String(v), 2, y + 4);
  });
  if (!pts.length) return;
  const x = (i) => pad + (pts.length === 1 ? (W - pad - 8) / 2 : i * (W - pad - 16) / (pts.length - 1));
  const y = (v) => H - pad - (Math.max(0, Math.min(100, v)) / 100) * (H - pad * 2);
  ctx.beginPath();
  pts.forEach((g, i) => { i ? ctx.lineTo(x(i), y(g.accuracy)) : ctx.moveTo(x(i), y(g.accuracy)); });
  ctx.strokeStyle = '#ff5a26'; ctx.lineWidth = 2.5; ctx.stroke();
  ctx.lineTo(x(pts.length - 1), H - pad); ctx.lineTo(x(0), H - pad); ctx.closePath();
  ctx.fillStyle = 'rgba(255,90,38,.18)'; ctx.fill();
  pts.forEach((g, i) => {
    ctx.beginPath(); ctx.arc(x(i), y(g.accuracy), 3.5, 0, Math.PI * 2);
    ctx.fillStyle = '#ff5a26'; ctx.fill();
  });
}
function renderRecent(games) {
  if (!games.length) {
    els.recent.innerHTML = '<p class="muted">এখনো কোনো game নেই — game শেষ হলেই এখানে আসবে।</p>';
    return;
  }
  els.recent.innerHTML = games.slice(0, 10).map((g) => `
    <div class="recent" data-id="${esc(g.id)}" role="button" tabindex="0">
      <div class="recent-top"><b>vs ${esc(g.opponent || 'Unknown')}</b>
      <span class="recent-badges">${resultHtml(g)} ${accHtml(g)}</span></div>
      <small>${esc(g.opening || g.eco || '')} · ${fmtDate(g.date)}</small>
      <button type="button" class="btn gold review-btn recent-review" data-review="${esc(g.id)}">▶ Review</button>
    </div>`).join('');
  els.recent.querySelectorAll('.recent').forEach((el) =>
    el.addEventListener('click', (ev) => { if (!ev.target.closest('button')) openReview(el.dataset.id); }));
  els.recent.querySelectorAll('[data-review]').forEach((btn) =>
    btn.addEventListener('click', (ev) => { ev.stopPropagation(); openReview(btn.dataset.review); }));
}


/* ---------------- Phase 2: dashboard extras + weaknesses ---------------- */
const QUALITY = [
  ['Brilliant', '#26c6da'], ['Great', '#4a90d9'], ['Best', '#7ac74f'],
  ['Excellent', '#9ccc65'], ['Good', '#c0ca33'], ['Book', '#b7a68c'],
  ['Inaccuracy', '#f2c94c'], ['Mistake', '#f08c2e'], ['Miss', '#e57373'],
  ['Blunder', '#e5484d'],
];
function drawDonut(counts) {
  const c = $('qualityDonut'), legend = $('qualityLegend');
  const rows = QUALITY.map(([k, col]) => [k, col, Number((counts || {})[k] || 0)])
    .filter((r) => r[2] > 0);
  const total = rows.reduce((a, r) => a + r[2], 0);
  const ctx = c.getContext && c.getContext('2d');
  if (ctx) {
    ctx.clearRect(0, 0, c.width, c.height);
    if (!total) {
      ctx.beginPath(); ctx.arc(95, 95, 78, 0, Math.PI * 2);
      ctx.strokeStyle = '#3a2f24'; ctx.lineWidth = 30; ctx.stroke();
    } else {
      let a = -Math.PI / 2;
      rows.forEach(([, col, n]) => {
        const sweep = (n / total) * Math.PI * 2;
        ctx.beginPath(); ctx.arc(95, 95, 78, a, a + sweep);
        ctx.strokeStyle = col; ctx.lineWidth = 30; ctx.stroke();
        a += sweep;
      });
    }
    ctx.fillStyle = '#f2e7d3'; ctx.font = '900 26px system-ui';
    ctx.textAlign = 'center'; ctx.fillText(String(total), 95, 92);
    ctx.font = '700 12px system-ui'; ctx.fillStyle = '#b7a68c';
    ctx.fillText('চাল', 95, 112);
  }
  legend.innerHTML = total
    ? rows.map(([k, col, n]) =>
      `<div><i style="background:${col}"></i>${esc(k)}<b>${n} (${Math.round(n / total * 100)}%)</b></div>`).join('')
    : '<p class="muted">এখনো analyzed game নেই — game analyze হলেই move quality এখানে আসবে।</p>';
}
async function loadDashboardExtras() {
  const msg = $('dashExtraMsg');
  try {
    const d = await api('/api/dashboard');
    if (!d.ok) throw new Error(d.error || 'Dashboard হিসাব পাওয়া গেল না');
    if (d.stats) renderStats(d.stats);
    drawDonut(d.qualityCounts);
    $('coachInsight').textContent = d.coachInsight ||
      'কয়েকটা game analyze হলেই coach তোমার সবচেয়ে বড় দুর্বলতা বলে দেবে।';
    const tw = d.topWeakness;
    const chip = $('topWeakness');
    if (tw && (tw.label || tw.key)) {
      chip.textContent = `🎯 সবচেয়ে বড় দুর্বলতা: ${tw.label || tw.key}` +
        (tw.count ? ` (${tw.count} বার)` : '') + ' →';
      chip.classList.remove('hidden');
      chip.onclick = () => setPage('weaknesses');
    } else chip.classList.add('hidden');
    msg.innerHTML = '';
  } catch (e) {
    drawDonut({});
    $('coachInsight').textContent = '⚠ Coach insight আনা গেল না: ' + e.message;
    msg.innerHTML = '<div class="retry-row"><button class="btn" type="button" id="dashRetry">↻ আবার চেষ্টা করো</button></div>';
    $('dashRetry').addEventListener('click', loadDashboardExtras);
  }
}
function numOf(v) {
  if (typeof v === 'number') return v;
  if (v && typeof v === 'object') return Number(v.count ?? v.mistakes ?? v.total ?? 0) || 0;
  return Number(v) || 0;
}
function barHtml(label, n, max, sub) {
  const pct = max > 0 ? Math.max(2, Math.round(n / max * 100)) : 0;
  return `<div class="phase-row"><div class="bar-head"><span>${esc(label)}</span>
    <small>${esc(sub || (n + ' বার'))}</small></div>
    <div class="bar-track"><div class="bar-fill" style="width:${pct}%"></div></div></div>`;
}
function renderWeakExamples(cat) {
  const box = $('weakExamples');
  const ex = (cat && cat.examples) || [];
  box.innerHTML = `<h3 class="examples-title">📌 ${esc(cat.label || cat.key)} — উদাহরণ (click করলে Review খুলবে)</h3>` +
    (ex.length ? ex.map((e) => `
      <button type="button" class="example" data-game="${esc(e.gameId)}">
        <span><b>vs ${esc(e.opponent || 'Unknown')}</b> · চাল ${esc(e.moveNo ?? '—')}. ${esc(e.san || '')}
        <small>${esc(e.quality || '')} · ${fmtDate(e.date)}</small></span>
        <span class="cp">-${esc(e.cpLoss ?? '—')} cp</span>
      </button>`).join('')
      : '<p class="muted">এই category-র উদাহরণ এখনো নেই।</p>');
  box.querySelectorAll('[data-game]').forEach((b) =>
    b.addEventListener('click', () => openReview(b.dataset.game)));
}
async function loadWeaknesses() {
  const msg = $('weakMsg');
  $('weakCoach').textContent = '⏳ হিসাব আসছে…';
  msg.innerHTML = '';
  try {
    const d = await api('/api/weaknesses');
    if (!d.ok) throw new Error(d.error || 'Weakness হিসাব পাওয়া গেল না');
    $('weakCoach').textContent = d.coachInsight ||
      'কয়েকটা game analyze হলেই coach তোমার সবচেয়ে বড় দুর্বলতা বলে দেবে।';
    $('weakMeta').textContent =
      `মোট ${d.totalGames ?? 0} game-এর মধ্যে ${d.analyzedGames ?? 0}টা analyze করা হয়েছে।`;
    const cats = (d.categories || []).slice().sort((a, b) => (b.count || 0) - (a.count || 0));
    const empty = !cats.length || !(d.analyzedGames > 0);
    $('weakEmpty').classList.toggle('hidden', !empty);
    $('weakBody').classList.toggle('hidden', empty);
    if (empty) return;
    const max = Math.max(...cats.map((c) => c.count || 0), 1);
    $('weakCats').innerHTML = cats.map((c, i) => `
      <button type="button" class="bar-row${i === 0 ? ' selected' : ''}" data-cat="${i}">
        <span class="bar-head"><span>${esc(c.label || c.key)}</span>
        <small>${c.count ?? 0} বার · ${c.games ?? 0} game-এ · গড় ক্ষতি ${Math.round(c.avgCpLoss || 0)} cp</small></span>
        <span class="bar-track" style="display:block"><span class="bar-fill" style="display:block;width:${Math.max(2, Math.round((c.count || 0) / max * 100))}%"></span></span>
      </button>`).join('');
    $('weakCats').querySelectorAll('[data-cat]').forEach((b) =>
      b.addEventListener('click', () => {
        $('weakCats').querySelectorAll('.bar-row').forEach((x) => x.classList.remove('selected'));
        b.classList.add('selected');
        renderWeakExamples(cats[Number(b.dataset.cat)]);
      }));
    renderWeakExamples(cats[0]);
    const ph = d.phases || {};
    const phRows = [['🌱 Opening', numOf(ph.opening)], ['⚔ Middlegame', numOf(ph.middlegame)],
      ['🏁 Endgame', numOf(ph.endgame)]];
    const phMax = Math.max(...phRows.map((r) => r[1]), 1);
    $('weakPhases').innerHTML = phRows.map(([l, n]) => barHtml(l, n, phMax)).join('');
    const bc = d.byColor || {};
    const cRows = [['⚪ সাদা হিসেবে ভুল', numOf(bc.W)], ['⚫ কালো হিসেবে ভুল', numOf(bc.B)]];
    const cMax = Math.max(...cRows.map((r) => r[1]), 1);
    $('weakColors').innerHTML = cRows.map(([l, n]) => barHtml(l, n, cMax)).join('');
  } catch (e) {
    $('weakCoach').textContent = '⚠ Weakness হিসাব আনা গেল না: ' + e.message +
      ' — Python app চালু আছে তো?';
    $('weakBody').classList.add('hidden');
    $('weakEmpty').classList.add('hidden');
    msg.innerHTML = '<div class="retry-row"><button class="btn gold" type="button" id="weakRetry">↻ আবার চেষ্টা করো</button></div>';
    $('weakRetry').addEventListener('click', loadWeaknesses);
  }
}

/* ---------------- Training / Openings / Opponents / Progress ---------------- */
function retryHtml(id) {
  return `<div class="retry-row"><button class="btn gold" type="button" id="${id}">↻ আবার চেষ্টা করো</button></div>`;
}
function pct1(v) { return (typeof v === 'number' && Number.isFinite(v)) ? v.toFixed(1) + '%' : '—'; }
function num1(v) { return (typeof v === 'number' && Number.isFinite(v)) ? v.toFixed(1) : '—'; }
function beep(ok) {
  try {
    if ($('setSound') && !$('setSound').checked) return;
    const AC = window.AudioContext || window.webkitAudioContext;
    if (!AC) return;
    const ctx = beep._ctx || (beep._ctx = new AC());
    const o = ctx.createOscillator(), g = ctx.createGain();
    o.frequency.value = ok ? 880 : 220; o.type = 'sine';
    g.gain.setValueAtTime(0.12, ctx.currentTime);
    g.gain.exponentialRampToValueAtTime(0.001, ctx.currentTime + 0.25);
    o.connect(g); g.connect(ctx.destination);
    o.start(); o.stop(ctx.currentTime + 0.26);
  } catch {}
}

/* ----- puzzle board ----- */
const PIECE_BN = { K: 'রাজা', Q: 'মন্ত্রী', R: 'নৌকা', B: 'হাতি', N: 'ঘোড়া', P: 'বোড়ে' };
const PIECE_GLYPH = { wK: '♔', wQ: '♕', wR: '♖', wB: '♗', wN: '♘', wP: '♙',
  bK: '♚', bQ: '♛', bR: '♜', bB: '♝', bN: '♞', bP: '♟' };
function parseFen(fen) {
  const parts = String(fen || '').trim().split(/\s+/);
  const board = {};
  (parts[0] || '').split('/').forEach((row, ri) => {
    let file = 0;
    for (const ch of row) {
      if (/\d/.test(ch)) file += Number(ch);
      else {
        const sq = 'abcdefgh'[file] + (8 - ri);
        board[sq] = (ch === ch.toUpperCase() ? 'w' : 'b') + ch.toUpperCase();
        file++;
      }
    }
  });
  return { board, turn: parts[1] === 'b' ? 'b' : 'w' };
}
function sqXY(sq, flipped) {
  const f = 'abcdefgh'.indexOf(sq[0]), r = Number(sq[1]) - 1;
  return flipped ? [7 - f, r] : [f, 7 - r];
}
function currentPuzzle() { return state.puzzles[state.puzzleIdx] || null; }
function drawPuzzleArrow(uci, color, dashed) {
  const svg = $('puzzleArrow');
  if (!uci || uci.length < 4) { svg.innerHTML = ''; return; }
  const p = currentPuzzle();
  const flipped = parseFen(state.puzzleFen || (p && p.fen)).turn === 'b';
  const [x1, y1] = sqXY(uci.slice(0, 2), flipped).map((v) => v + 0.5);
  const [x2, y2] = sqXY(uci.slice(2, 4), flipped).map((v) => v + 0.5);
  const ang = Math.atan2(y2 - y1, x2 - x1);
  const hx = x2 - Math.cos(ang) * 0.42, hy = y2 - Math.sin(ang) * 0.42;
  const px = Math.cos(ang + Math.PI / 2) * 0.18, py = Math.sin(ang + Math.PI / 2) * 0.18;
  svg.innerHTML =
    `<line x1="${x1}" y1="${y1}" x2="${hx}" y2="${hy}" stroke="${color}" stroke-width="0.16"
      stroke-linecap="round" ${dashed ? 'stroke-dasharray="0.22 0.14"' : ''} opacity="0.9"/>
     <polygon points="${x2},${y2} ${hx + px},${hy + py} ${hx - px},${hy - py}" fill="${color}" opacity="0.95"/>`;
}
function renderPuzzleBoard(lastUci) {
  const p = currentPuzzle();
  const fen = state.puzzleFen || (p && p.fen) || '';
  const { board, turn } = parseFen(fen);
  const flipped = turn === 'b';
  const files = flipped ? 'hgfedcba' : 'abcdefgh';
  const ranks = flipped ? '12345678' : '87654321';
  let html = '';
  for (const rank of ranks) for (const file of files) {
    const sq = file + rank;
    const light = ('abcdefgh'.indexOf(file) + Number(rank)) % 2 === 1;
    const piece = board[sq];
    let inner = '';
    if (piece) {
      const svg = (typeof PIECE_SVGS !== 'undefined') && PIECE_SVGS[piece];
      inner = svg && typeof svgToDataUrl === 'function'
        ? `<img class="piece" draggable="false" alt="${piece}" src="${svgToDataUrl(svg)}">`
        : `<span style="font-size:34px">${PIECE_GLYPH[piece] || ''}</span>`;
    }
    const coord = (file === files[0] ? `<span class="coord rank">${rank}</span>` : '') +
      (rank === ranks[7] ? `<span class="coord file">${file}</span>` : '');
    const cls = ['sq', light ? 'light' : 'dark',
      state.selectedSq === sq ? 'selected' : '',
      lastUci && (lastUci.slice(0, 2) === sq || lastUci.slice(2, 4) === sq) ? 'last' : ''].join(' ');
    html += `<div class="${cls}" data-sq="${sq}">${coord}${inner}</div>`;
  }
  $('puzzleBoard').innerHTML = html;
  $('puzzleTurn').textContent = turn === 'w' ? '⚪ সাদার চাল — সঠিক চালটা দাও' : '⚫ কালোর চাল — সঠিক চালটা দাও';
}
function applyUciToFen(fen, uci) {
  const { board, turn } = parseFen(fen);
  const from = uci.slice(0, 2), to = uci.slice(2, 4);
  const piece = board[from];
  if (!piece) return fen;
  // en passant capture
  if (piece[1] === 'P' && from[0] !== to[0] && !board[to]) delete board[to[0] + from[1]];
  delete board[from];
  board[to] = uci[4] ? piece[0] + uci[4].toUpperCase() : piece;
  // castling rook
  if (piece[1] === 'K' && Math.abs('abcdefgh'.indexOf(to[0]) - 'abcdefgh'.indexOf(from[0])) === 2) {
    const rank = from[1];
    if (to[0] === 'g') { board['f' + rank] = board['h' + rank]; delete board['h' + rank]; }
    if (to[0] === 'c') { board['d' + rank] = board['a' + rank]; delete board['a' + rank]; }
  }
  let out = '';
  for (let r = 8; r >= 1; r--) {
    let empty = 0;
    for (const f of 'abcdefgh') {
      const pc = board[f + r];
      if (!pc) empty++;
      else {
        if (empty) { out += empty; empty = 0; }
        out += pc[0] === 'w' ? pc[1] : pc[1].toLowerCase();
      }
    }
    if (empty) out += empty;
    if (r > 1) out += '/';
  }
  return out + ' ' + (turn === 'w' ? 'b' : 'w') + ' - - 0 1';
}
async function postAttempt(p, correct) {
  if (!p || state.attempted.has(p.id)) return;
  state.attempted.add(p.id);
  try {
    const d = await api('/api/training/attempt', { puzzleId: p.id, correct: !!correct });
    if (d && d.ok && typeof d.streak === 'number')
      $('puzzleProgress').textContent += ` · 🔥 Streak ${d.streak}`;
  } catch {}
}
function puzzleSquareClick(sq) {
  const p = currentPuzzle();
  if (!p || state.puzzleDone) return;
  const { board, turn } = parseFen(state.puzzleFen || p.fen);
  if (!state.selectedSq) {
    if (board[sq] && board[sq][0] === turn) {
      state.selectedSq = sq; renderPuzzleBoard();
    }
    return;
  }
  if (sq === state.selectedSq) { state.selectedSq = null; renderPuzzleBoard(); return; }
  if (board[sq] && board[sq][0] === turn) {
    state.selectedSq = sq; renderPuzzleBoard(); return;
  }
  const from = state.selectedSq;
  state.selectedSq = null;
  attemptPuzzleMove(from, sq);
}
function attemptPuzzleMove(from, sq) {
  const p = currentPuzzle();
  if (!p || state.puzzleDone || !from || !sq || from === sq) { renderPuzzleBoard(); return; }
  state.selectedSq = null;
  const sol = String(p.solutionUci || '');
  const tried = from + sq;
  const correct = sol.slice(0, 4) === tried; // promotion: first 4 match = auto-queen accepted
  const fb = $('puzzleFeedback');
  if (correct) {
    state.puzzleDone = true;
    const uci = sol.length >= 5 ? sol : tried;
    state.puzzleFen = applyUciToFen(state.puzzleFen || p.fen, uci);
    renderPuzzleBoard(uci);
    drawPuzzleArrow(uci, '#7ac74f', false);
    fb.textContent = `✅ ঠিক চাল! ${p.solutionSan || uci} — এই চালটাই সেদিন দরকার ছিল।`;
    fb.className = 'feedback good';
    beep(true);
    postAttempt(p, true);
  } else {
    renderPuzzleBoard();
    fb.textContent = '❌ এটা নয় — আরেকবার ভাবো। Hint নিতে পারো।';
    fb.className = 'feedback bad';
    beep(false);
    postAttempt(p, false);
  }
}

/* Training drag-and-drop (pointer) + click-click */
let puzzleDrag = null;
function puzzleSquareFromEvent(e) {
  const boardEl = $('puzzleBoard');
  const rect = boardEl.getBoundingClientRect();
  const x = Math.floor(((e.clientX - rect.left) / rect.width) * 8);
  const y = Math.floor(((e.clientY - rect.top) / rect.height) * 8);
  if (x < 0 || x > 7 || y < 0 || y > 7) return null;
  const p = currentPuzzle();
  const flipped = parseFen(state.puzzleFen || (p && p.fen)).turn === 'b';
  const files = flipped ? 'hgfedcba' : 'abcdefgh';
  const ranks = flipped ? '12345678' : '87654321';
  return files[x] + ranks[y];
}
function endPuzzleDrag() {
  if (puzzleDrag && puzzleDrag.ghost) puzzleDrag.ghost.remove();
  puzzleDrag = null;
}
(function bindPuzzleDrag() {
  const boardEl = $('puzzleBoard'), wrap = $('puzzleWrap');
  if (!boardEl || !wrap) return;
  boardEl.addEventListener('dragstart', (e) => e.preventDefault());
  boardEl.addEventListener('pointerdown', (e) => {
    const p = currentPuzzle();
    if (!p || state.puzzleDone) return;
    const sq = puzzleSquareFromEvent(e);
    if (!sq) return;
    e.preventDefault();
    const { board, turn } = parseFen(state.puzzleFen || p.fen);
    const own = board[sq] && board[sq][0] === turn;
    // click-click: second click on a target square completes the move
    if (state.selectedSq && sq !== state.selectedSq && !own) {
      const from = state.selectedSq;
      state.selectedSq = null;
      attemptPuzzleMove(from, sq);
      return;
    }
    if (!own) { state.selectedSq = null; renderPuzzleBoard(); return; }
    const wasSelected = state.selectedSq === sq;
    state.selectedSq = sq;
    renderPuzzleBoard();
    const img = boardEl.querySelector(`.sq[data-sq="${sq}"] img.piece`);
    let ghost = null;
    if (img) {
      ghost = img.cloneNode(true);
      ghost.className = 'drag-ghost';
      ghost.removeAttribute('style');
      wrap.appendChild(ghost);
      img.style.opacity = '0.3';
      const rect = wrap.getBoundingClientRect();
      ghost.style.left = (e.clientX - rect.left) + 'px';
      ghost.style.top = (e.clientY - rect.top) + 'px';
    }
    puzzleDrag = { from: sq, ghost, startX: e.clientX, startY: e.clientY,
      moved: false, wasSelected };
    try { boardEl.setPointerCapture(e.pointerId); } catch {}
  });
  boardEl.addEventListener('pointermove', (e) => {
    if (!puzzleDrag) return;
    e.preventDefault();
    const dx = e.clientX - puzzleDrag.startX, dy = e.clientY - puzzleDrag.startY;
    if (!puzzleDrag.moved && Math.hypot(dx, dy) < 6) return;
    puzzleDrag.moved = true;
    if (puzzleDrag.ghost) {
      const rect = wrap.getBoundingClientRect();
      puzzleDrag.ghost.style.left = (e.clientX - rect.left) + 'px';
      puzzleDrag.ghost.style.top = (e.clientY - rect.top) + 'px';
    }
  });
  boardEl.addEventListener('pointerup', (e) => {
    if (!puzzleDrag) return;
    const { from, moved, wasSelected } = puzzleDrag;
    endPuzzleDrag();
    if (!moved) { // plain click: toggle selection off if it was already selected
      if (wasSelected) state.selectedSq = null;
      renderPuzzleBoard();
      return;
    }
    const target = puzzleSquareFromEvent(e);
    const p = currentPuzzle();
    const { board, turn } = parseFen(state.puzzleFen || (p && p.fen));
    if (!target || target === from || (board[target] && board[target][0] === turn)) {
      renderPuzzleBoard(); // illegal drop: piece returns, selection stays
      return;
    }
    attemptPuzzleMove(from, target);
  });
  boardEl.addEventListener('pointercancel', () => { endPuzzleDrag(); renderPuzzleBoard(); });
})();

function showPuzzle() {
  const p = currentPuzzle();
  const empty = !p;
  $('trainEmpty').classList.toggle('hidden', !empty);
  $('trainBody').classList.toggle('hidden', empty);
  if (empty) return;
  state.selectedSq = null; state.hintStage = 0; state.puzzleDone = false;
  state.puzzleFen = p.fen;
  $('puzzleMeta').innerHTML =
    `<b>${esc(p.label || p.category || 'Puzzle')}</b>` +
    `<small>vs ${esc(p.opponent || 'Unknown')} · ${fmtDate(p.date)} · চাল ${esc(p.moveNo ?? '—')}` +
    `${p.san ? ' · তুমি দিয়েছিলে ' + esc(p.san) : ''}${p.quality ? ' (' + esc(p.quality) + ')' : ''}</small>` +
    `<small>আগে ${p.attempts ?? 0} বার চেষ্টা · ${p.correct ?? 0} বার ঠিক${p.streak ? ' · 🔥 ' + p.streak : ''}</small>`;
  const fb = $('puzzleFeedback');
  fb.textContent = 'সঠিক চালটা খুঁজে বের করো — piece drag করে ঘরে ছাড়ো, অথবা click-click করো।';
  fb.className = 'feedback';
  $('puzzleHint').textContent = '';
  $('puzzleProgress').textContent = `Puzzle ${state.puzzleIdx + 1} / ${state.puzzles.length}`;
  drawPuzzleArrow('');
  renderPuzzleBoard();
}
async function loadTraining() {
  const msg = $('trainMsg');
  msg.innerHTML = '<p class="muted">⏳ Puzzle আসছে…</p>';
  try {
    const q = state.theme ? '?theme=' + encodeURIComponent(state.theme) : '';
    const d = await api('/api/training' + q);
    if (!d.ok) throw new Error(d.error || 'Puzzle পাওয়া গেল না');
    const s = d.stats || {};
    $('trDue').textContent = s.dueToday ?? 0;
    $('trSolved').textContent = s.solved ?? 0;
    $('trAcc').textContent = pct1(s.accuracy);
    $('trAttempts').textContent = `মোট ${s.total ?? 0} puzzle · ${s.attempts ?? 0} attempts`;
    const themes = d.themes || [];
    $('themeChips').innerHTML =
      `<button type="button" class="chip${!state.theme ? ' active' : ''}" data-theme="">সব</button>` +
      themes.map((t) => `<button type="button" class="chip${state.theme === t.key ? ' active' : ''}"
        data-theme="${esc(t.key)}">${esc(t.label || t.key)} (${t.count ?? 0})</button>`).join('');
    $('themeChips').querySelectorAll('[data-theme]').forEach((c) =>
      c.addEventListener('click', () => { state.theme = c.dataset.theme; loadTraining(); }));
    state.puzzles = d.puzzles || [];
    state.puzzleIdx = 0;
    msg.innerHTML = '';
    showPuzzle();
  } catch (e) {
    msg.innerHTML = '<p class="muted">⚠ Puzzle আনা গেল না: ' + esc(e.message) +
      ' — Python app চালু আছে তো?</p>' + retryHtml('trainRetry');
    $('trainRetry').addEventListener('click', loadTraining);
    $('trainEmpty').classList.add('hidden');
    $('trainBody').classList.add('hidden');
  }
}
$('hintBtn').addEventListener('click', () => {
  const p = currentPuzzle();
  if (!p || state.puzzleDone) return;
  state.hintStage++;
  if (state.hintStage === 1) {
    const { board } = parseFen(p.fen);
    const piece = board[String(p.solutionUci || '').slice(0, 2)];
    $('puzzleHint').textContent = '💡 ' + (p.label || 'ভুলটা মনে করো') +
      (piece ? ` — ${PIECE_BN[piece[1]] || ''} দিয়ে চাল দাও।` : '');
  } else {
    $('puzzleHint').textContent = '💡 হলুদ তীরের চালটা দেখো — এবার নিজে দাও।';
    drawPuzzleArrow(p.solutionUci, '#f2c94c', true);
  }
});
$('solutionBtn').addEventListener('click', () => {
  const p = currentPuzzle();
  if (!p || state.puzzleDone) return;
  state.puzzleDone = true;
  postAttempt(p, false);
  drawPuzzleArrow(p.solutionUci, '#7ac74f', false);
  const fb = $('puzzleFeedback');
  fb.textContent = `👁 সঠিক চাল: ${p.solutionSan || p.solutionUci}`;
  fb.className = 'feedback';
  setTimeout(() => {
    if (currentPuzzle() !== p) return;
    state.puzzleFen = applyUciToFen(p.fen, p.solutionUci);
    renderPuzzleBoard(p.solutionUci);
  }, 900);
});
$('nextPuzzleBtn').addEventListener('click', () => {
  if (state.puzzleIdx + 1 < state.puzzles.length) {
    state.puzzleIdx++; showPuzzle();
  } else {
    $('puzzleFeedback').textContent = '🎉 আজকের সব puzzle শেষ! আবার load করছি…';
    loadTraining();
  }
});

/* ----- openings ----- */
function wdlHtml(w, d, l) {
  const total = (w || 0) + (d || 0) + (l || 0);
  const pc = (n) => total ? (n / total * 100) : 0;
  return `<div class="wdl"><i class="w" style="width:${pc(w)}%"></i><i class="d" style="width:${pc(d)}%"></i><i class="l" style="width:${pc(l)}%"></i></div>
    <div class="wdl-label">✓ ${w ?? 0} জয় · ½ ${d ?? 0} ড্র · ✕ ${l ?? 0} হার</div>`;
}
function renderOpenings() {
  const rows = (state.openings && state.openings[state.openingColor]) || [];
  $('openingsEmpty').classList.toggle('hidden', rows.length > 0);
  $('openingsBody').innerHTML = rows.map((o) => `<tr>
    <td><b>${esc(o.opening || 'Unknown')}</b>${o.eco ? `<br><small class="muted">${esc(o.eco)}</small>` : ''}</td>
    <td>${o.games ?? 0}</td><td>${wdlHtml(o.wins, o.draws, o.losses)}</td>
    <td>${accHtml({ accuracy: o.avgAccuracy })}</td></tr>`).join('');
}
async function loadOpenings() {
  const msg = $('openingsMsg');
  msg.innerHTML = '<p class="muted">⏳ Opening হিসাব আসছে…</p>';
  try {
    const d = await api('/api/openings');
    if (!d.ok) throw new Error(d.error || 'Opening হিসাব পাওয়া গেল না');
    state.openings = d;
    msg.innerHTML = '';
    renderOpenings();
  } catch (e) {
    msg.innerHTML = '<p class="muted">⚠ Opening হিসাব আনা গেল না: ' + esc(e.message) +
      ' — Python app চালু আছে তো?</p>' + retryHtml('openingsRetry');
    $('openingsRetry').addEventListener('click', loadOpenings);
  }
}
document.querySelectorAll('#openingColorChips .chip').forEach((c) =>
  c.addEventListener('click', () => {
    document.querySelectorAll('#openingColorChips .chip').forEach((x) => x.classList.remove('active'));
    c.classList.add('active');
    state.openingColor = c.dataset.opcolor;
    if (state.openings) renderOpenings(); else loadOpenings();
  }));

/* ----- opponents ----- */
async function loadOpponents() {
  const msg = $('opponentsMsg');
  msg.innerHTML = '<p class="muted">⏳ প্রতিপক্ষের হিসাব আসছে…</p>';
  try {
    const d = await api('/api/opponents');
    if (!d.ok) throw new Error(d.error || 'প্রতিপক্ষের হিসাব পাওয়া গেল না');
    const rows = d.opponents || [];
    $('opponentsEmpty').classList.toggle('hidden', rows.length > 0);
    $('opponentsList').innerHTML = rows.map((o) => `<div class="opp-card">
      <h3>vs ${esc(o.name || 'Unknown')}</h3>
      <small>${o.games ?? 0} game · শেষ খেলা ${fmtDate(o.lastPlayed)} · গড় accuracy ${pct1(o.avgAccuracy)}</small>
      ${wdlHtml(o.wins, o.draws, o.losses)}
      ${(o.openings && o.openings.length)
        ? `<small>📖 ${o.openings.map((x) => esc(typeof x === 'string' ? x : (x.opening || x.name || ''))).filter(Boolean).join(', ')}</small>` : ''}
    </div>`).join('');
    msg.innerHTML = '';
  } catch (e) {
    msg.innerHTML = '<p class="muted">⚠ প্রতিপক্ষের হিসাব আনা গেল না: ' + esc(e.message) +
      ' — Python app চালু আছে তো?</p>' + retryHtml('opponentsRetry');
    $('opponentsRetry').addEventListener('click', loadOpponents);
  }
}

/* ----- progress ----- */
function drawProgressCharts(games) {
  const acc = games.filter((g) => typeof g.accuracy === 'number');
  $('progressEmpty').classList.toggle('hidden', games.length > 0);
  const c1 = $('progressTrend'), ctx = c1.getContext && c1.getContext('2d');
  if (ctx) {
    const W = c1.width, H = c1.height, pad = 28;
    ctx.clearRect(0, 0, W, H);
    ctx.strokeStyle = 'rgba(242,231,211,.28)'; ctx.lineWidth = 1;
    [0, 50, 100].forEach((v) => {
      const y = H - pad - (v / 100) * (H - pad * 2);
      ctx.beginPath(); ctx.moveTo(pad, y); ctx.lineTo(W - 8, y); ctx.stroke();
      ctx.fillStyle = '#b7a68c'; ctx.font = '11px system-ui'; ctx.fillText(String(v), 2, y + 4);
    });
    if (acc.length) {
      const x = (i) => pad + (acc.length === 1 ? (W - pad - 8) / 2 : i * (W - pad - 16) / (acc.length - 1));
      const y = (v) => H - pad - (Math.max(0, Math.min(100, v)) / 100) * (H - pad * 2);
      ctx.beginPath();
      acc.forEach((g, i) => { i ? ctx.lineTo(x(i), y(g.accuracy)) : ctx.moveTo(x(i), y(g.accuracy)); });
      ctx.strokeStyle = '#ff5a26'; ctx.lineWidth = 2.5; ctx.stroke();
      acc.forEach((g, i) => {
        ctx.beginPath(); ctx.arc(x(i), y(g.accuracy), 3.5, 0, Math.PI * 2);
        ctx.fillStyle = '#ff5a26'; ctx.fill();
      });
    }
  }
  const c2 = $('progressBars'), bctx = c2.getContext && c2.getContext('2d');
  if (bctx) {
    const W = c2.width, H = c2.height, pad = 28;
    bctx.clearRect(0, 0, W, H);
    const max = Math.max(1, ...games.map((g) => Math.max(g.mistakes || 0, g.blunders || 0)));
    bctx.strokeStyle = 'rgba(242,231,211,.28)';
    bctx.beginPath(); bctx.moveTo(pad, H - pad); bctx.lineTo(W - 8, H - pad); bctx.stroke();
    bctx.fillStyle = '#b7a68c'; bctx.font = '11px system-ui';
    bctx.fillText(String(max), 4, pad);
    if (games.length) {
      const slot = (W - pad - 16) / games.length;
      const bw = Math.max(2, Math.min(16, slot / 2 - 2));
      games.forEach((g, i) => {
        const cx = pad + slot * i + slot / 2;
        const mh = ((g.mistakes || 0) / max) * (H - pad * 2);
        const bh = ((g.blunders || 0) / max) * (H - pad * 2);
        bctx.fillStyle = '#f08c2e';
        bctx.fillRect(cx - bw - 1, H - pad - mh, bw, mh);
        bctx.fillStyle = '#e5484d';
        bctx.fillRect(cx + 1, H - pad - bh, bw, bh);
      });
    }
  }
}
async function loadProgress() {
  const msg = $('progressMsg');
  msg.innerHTML = '<p class="muted">⏳ Progress হিসাব আসছে…</p>';
  try {
    const d = await api('/api/progress?range=' + encodeURIComponent(state.progressRange));
    if (!d.ok) throw new Error(d.error || 'Progress হিসাব পাওয়া গেল না');
    $('prAcc').textContent = pct1(d.avgAccuracy);
    $('prWin').textContent = pct1(d.winRate);
    $('prMistakes').textContent = num1(d.mistakesPerGame);
    $('prBlunders').textContent = num1(d.blundersPerGame);
    msg.innerHTML = '';
    drawProgressCharts(d.games || []);
  } catch (e) {
    msg.innerHTML = '<p class="muted">⚠ Progress হিসাব আনা গেল না: ' + esc(e.message) +
      ' — Python app চালু আছে তো?</p>' + retryHtml('progressRetry');
    $('progressRetry').addEventListener('click', loadProgress);
  }
}
document.querySelectorAll('#progressRangeChips .chip').forEach((c) =>
  c.addEventListener('click', () => {
    document.querySelectorAll('#progressRangeChips .chip').forEach((x) => x.classList.remove('active'));
    c.classList.add('active');
    state.progressRange = c.dataset.range;
    loadProgress();
  }));


/* ---------------- games ---------------- */
function renderGames(games) {
  els.gamesEmpty.classList.toggle('hidden', games.length > 0);
  els.gamesBody.innerHTML = games.map((g) => `
    <tr data-id="${esc(g.id)}">
      <td><b>vs ${esc(g.opponent || 'Unknown')}</b>${g.timeControl ? `<br><small class="muted">${esc(g.timeControl)}</small>` : ''}</td>
      <td>${resultHtml(g)}</td>
      <td>${g.userSide === 'B' ? '⚫ কালো' : '⚪ সাদা'}</td>
      <td>${g.moves ?? '—'}</td>
      <td>${accHtml(g)}</td>
      <td>${esc(g.opening || g.eco || '—')}</td>
      <td>${fmtDate(g.date)}</td>
      <td><button type="button" class="btn review-btn" data-review="${esc(g.id)}">▶ Review</button>
      <button type="button" class="del" data-del="${esc(g.id)}" title="মুছে ফেলো">🗑</button></td>
    </tr>`).join('');
  els.gamesBody.querySelectorAll('tr').forEach((tr) =>
    tr.addEventListener('click', (ev) => { if (!ev.target.closest('button')) openReview(tr.dataset.id); }));
  els.gamesBody.querySelectorAll('[data-review]').forEach((btn) =>
    btn.addEventListener('click', (ev) => { ev.stopPropagation(); openReview(btn.dataset.review); }));
  els.gamesBody.querySelectorAll('[data-del]').forEach((btn) =>
    btn.addEventListener('click', async (ev) => {
      ev.stopPropagation();
      if (!window.confirm('এই game-টা মুছে ফেলবে?')) return;
      btn.disabled = true;
      try {
        const data = await api('/api/games/' + encodeURIComponent(btn.dataset.del) + '/delete', {});
        if (!data.ok) throw new Error(data.error || 'মোছা গেল না');
        showBanner('✅ Game মুছে ফেলা হয়েছে।', 'ok');
        await loadAll();
      } catch (e) {
        showBanner('⚠ মোছা গেল না: ' + esc(e.message), 'error');
        btn.disabled = false;
      }
    }));
}
function gamesQuery() {
  const p = new URLSearchParams();
  if (state.q) p.set('q', state.q);
  if (state.result) p.set('result', state.result);
  if (state.color) p.set('color', state.color);
  p.set('limit', '200');
  return '/api/games?' + p.toString();
}
async function loadGames() {
  const data = await api(gamesQuery());
  if (!data.ok) throw new Error(data.error || 'Games পাওয়া গেল না');
  state.games = data.games || [];
  renderGames(state.games);
  return data;
}
async function loadAll() {
  hideBanner();
  try {
    const health = await api('/api/health');
    if (!health.ok) throw new Error('health');
    els.py.textContent = '● Python + Stockfish তৈরি';
    els.py.className = 'pill ok';
  } catch { pythonOff(); return; }
  try {
    const data = await loadGames();
    renderStats(data.stats);
    renderRecent(state.games);
    drawTrend(state.games);
    loadDashboardExtras();
    if (state.page === 'weaknesses') loadWeaknesses();
    if (state.page === 'training') loadTraining();
    if (state.page === 'openings') loadOpenings();
    if (state.page === 'opponents') loadOpponents();
    if (state.page === 'progress') loadProgress();
  } catch (e) {
    showBanner('⚠ ' + esc(e.message) + ' — Python app চালু আছে তো?' +
      '<button class="btn" type="button" id="retryBtn">আবার চেষ্টা করো</button>', 'error');
    const b = $('retryBtn');
    if (b) b.addEventListener('click', loadAll);
  }
}
$('refreshBtn').addEventListener('click', loadAll);

let searchTimer = null;
els.search.addEventListener('input', () => {
  clearTimeout(searchTimer);
  searchTimer = setTimeout(async () => {
    state.q = els.search.value.trim();
    try { await loadGames(); } catch { pythonOff(); }
  }, 300);
});
function bindChips(id, key, attr) {
  document.querySelectorAll('#' + id + ' .chip').forEach((chip) =>
    chip.addEventListener('click', async () => {
      document.querySelectorAll('#' + id + ' .chip').forEach((c) => c.classList.remove('active'));
      chip.classList.add('active');
      state[key] = chip.dataset[attr];
      try { await loadGames(); } catch { pythonOff(); }
    }));
}
bindChips('resultChips', 'result', 'result');
bindChips('colorChips', 'color', 'color');

els.importBtn.addEventListener('click', async () => {
  const pgn = els.importPgn.value.trim();
  if (!pgn) { els.importMsg.textContent = 'আগে PGN paste করো।'; return; }
  els.importBtn.disabled = true;
  els.importMsg.textContent = '⏳ Import হচ্ছে…';
  try {
    const data = await api('/api/games/import', { pgn });
    if (!data.ok) throw new Error(data.error || 'Import হলো না');
    els.importMsg.textContent =
      `✅ ${data.imported ?? 0}টা game import হয়েছে` +
      (data.skipped ? `, ${data.skipped}টা বাদ (আগেই ছিল/ভুল PGN)` : '') + '।';
    els.importPgn.value = '';
    await loadAll();
  } catch (e) {
    els.importMsg.textContent = '⚠ Import হলো না: ' + e.message + ' — Python app চালু আছে তো?';
  } finally { els.importBtn.disabled = false; }
});

/* scroll buttons (mouse wheel broken) */
document.querySelectorAll('[data-scroll]').forEach((btn) => {
  const el = $(btn.dataset.scroll);
  const dir = Number(btn.dataset.dir);
  let timer = null;
  const step = () => el && el.scrollBy({ top: dir * 220, behavior: 'smooth' });
  btn.addEventListener('click', step);
  btn.addEventListener('mousedown', () => { timer = setInterval(step, 240); });
  ['mouseup', 'mouseleave'].forEach((ev) =>
    btn.addEventListener(ev, () => { if (timer) clearInterval(timer); }));
});

/* settings (local only for now) */
try {
  const saved = JSON.parse(localStorage.getItem('sca-settings') || '{}');
  if (saved.sound === false) $('setSound').checked = false;
  if (saved.learning) $('setLearning').checked = true;
  if (saved.depth) $('setDepth').value = String(saved.depth);
} catch {}
['setSound', 'setLearning', 'setDepth'].forEach((id) =>
  $(id).addEventListener('change', () => {
    try {
      localStorage.setItem('sca-settings', JSON.stringify({
        sound: $('setSound').checked, learning: $('setLearning').checked,
        depth: $('setDepth').value,
      }));
    } catch {}
  }));

loadAll();
