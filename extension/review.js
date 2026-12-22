'use strict';
/* Chess.com-style Game Review. Python (127.0.0.1:8765) is the brain:
   review data, legal moves, move application and hints come from its
   local API, so this page works offline while the Python app runs.
   Pieces are professional SVG images from pieces.js (PIECE_SVGS). */

const API = 'http://127.0.0.1:8765';
const START_FEN = 'rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq - 0 1';

const CLASS_META = {
  Brilliant:  { icon: '💎', color: '#1baca6', bn: 'অসাধারণ' },
  Great:      { icon: '!',  color: '#5c8bb0', bn: 'দারুণ চাল' },
  Best:       { icon: '★',  color: '#81b64c', bn: 'সেরা চাল' },
  Excellent:  { icon: '👍', color: '#95c65e', bn: 'চমৎকার' },
  Good:       { icon: '✓',  color: '#a8c686', bn: 'ভালো চাল' },
  Book:       { icon: '📖', color: '#b58863', bn: 'Book চাল' },
  Inaccuracy: { icon: '?!', color: '#e3aa1e', bn: 'ছোট ভুল' },
  Mistake:    { icon: '?',  color: '#e07a2f', bn: 'ভুল' },
  Miss:       { icon: '✕',  color: '#d94a4a', bn: 'সুযোগ মিস' },
  Blunder:    { icon: '??', color: '#c93a3a', bn: 'বড় ভুল' },
  Unknown:    { icon: '·',  color: '#8a8681', bn: 'অজানা' },
};
const COUNT_ORDER = ['Brilliant', 'Great', 'Best', 'Excellent', 'Good', 'Book',
  'Inaccuracy', 'Mistake', 'Miss', 'Blunder'];
const ADV_META = {
  great: { icon: '!', color: '#5c8bb0' }, good: { icon: '👍', color: '#81b64c' },
  ok: { icon: '✓', color: '#95c65e' }, bad: { icon: '?', color: '#e07a2f' },
};

const $ = (id) => document.getElementById(id);
const els = {
  status: $('statusBar'), board: $('board'), boardWrap: $('boardWrap'), promo: $('promoChooser'),
  message: $('boardMessage'), evalWhite: $('evalWhite'), evalBar: document.querySelector('.eval-bar'),
  evalNumTop: $('evalNumTop'), evalNumBottom: $('evalNumBottom'),
  nameTop: $('nameTop'), nameBottom: $('nameBottom'),
  avatarTop: $('avatarTop'), avatarBottom: $('avatarBottom'),
  clockTop: $('clockTop'), clockBottom: $('clockBottom'),
  coachSummary: $('coachSummary'), graph: $('evalGraph'), graph2: $('evalGraph2'),
  accNameWhite: $('accNameWhite'), accNameBlack: $('accNameBlack'),
  avatarWhite: $('avatarWhite'), avatarBlack: $('avatarBlack'),
  accW: $('accuracyWhite'), accB: $('accuracyBlack'),
  skillsWhite: $('skillsWhite'), skillsBlack: $('skillsBlack'),
  counts: $('countsTable'), ratingWhite: $('ratingWhite'), ratingBlack: $('ratingBlack'),
  advanced: $('advancedStats'), summaryView: $('summaryView'), reviewView: $('reviewView'),
  startReview: $('startReviewBtn'), back: $('backBtn'),
  coachClassIcon: $('coachClassIcon'), coachClassLabel: $('coachClassLabel'),
  coachEval: $('coachEval'), coachExplain: $('coachExplain'),
  explainBtn: $('explainBtn'), nextMove: $('nextMoveBtn'),
  movesWrap: $('movesWrap'), movesGrid: $('movesGrid'),
  hint: $('hintBtn'), undo: $('undoBtn'), resetFree: $('resetFreeBtn'),
  hintPanel: $('hintPanel'), freeHistory: $('freeHistory'),
  puzzleBubble: $('puzzleBubble'), puzzleMeta: $('puzzleMeta'),
  puzzleHint: $('puzzleHintBtn'), solution: $('solutionBtn'), nextPuzzle: $('nextPuzzleBtn'),
  puzzleHintPanel: $('puzzleHintPanel'),
  pgnInput: $('pgnInput'), analyzePgn: $('analyzePgnBtn'), copyPgn: $('copyPgnBtn'),
  reload: $('reloadBtn'), flip: $('flipBtn'),
};

const state = {
  payload: null, tab: 'review', reviewing: false, explainOpen: false,
  orientation: 'white', selectedRow: -1, fen: START_FEN, currentCp: 0,
  selectedSquare: null, legalMoves: [], lastMove: null, hintMove: null,
  wrongSquare: null, checkSquare: null, busy: false, autoplay: null,
  freeBaseFen: START_FEN, freeHistory: [],
  puzzleIndex: 0, puzzleSolved: new Set(), puzzleScore: 0,
  puzzleStreak: 0, puzzleHintLevel: 0, puzzleDone: false,
  arrows: [], puzzleSolutionShown: false, badge: null,
};

function esc(s) {
  return String(s ?? '').replace(/&/g, '&amp;').replace(/</g, '&lt;')
    .replace(/>/g, '&gt;').replace(/"/g, '&quot;').replace(/'/g, '&#39;');
}
function setStatus(text, kind = '') {
  els.status.textContent = text;
  els.status.className = 'status-bar' + (kind ? ' ' + kind : '');
}
async function api(path, body, timeoutMs = 20000) {
  const opts = body === undefined
    ? { method: 'GET' }
    : { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) };
  const ctrl = (typeof AbortController !== 'undefined') ? new AbortController() : null;
  const timer = ctrl ? setTimeout(() => ctrl.abort(), timeoutMs) : null;
  try {
    const res = await fetch(API + path, ctrl ? { ...opts, signal: ctrl.signal } : opts);
    if (!res.ok) throw new Error('HTTP ' + res.status);
    return await res.json();
  } catch (e) {
    if (e && e.name === 'AbortError') throw new Error('Python উত্তর দিতে দেরি করছে (timeout)');
    if (e instanceof TypeError || /failed to fetch|network/i.test(String(e && e.message))) throw new Error('Python-এর সঙ্গে যোগাযোগ হলো না — app চালু আছে তো?');
    throw e;
  } finally { if (timer) clearTimeout(timer); }
}
function setStatusWithRetry(text) {
  setStatus(text, 'error');
  const btn = document.createElement('button');
  btn.type = 'button'; btn.className = 'btn'; btn.id = 'reviewRetryBtn';
  btn.textContent = '↻ আবার চেষ্টা করো';
  btn.style.marginLeft = '10px';
  btn.addEventListener('click', loadReview);
  els.status.appendChild(btn);
}
function turnOf(fen) { return String(fen || '').split(' ')[1] === 'b' ? 'b' : 'w'; }
function fmtAcc(v) {
  return (typeof v === 'number' && Number.isFinite(v)) ? v.toFixed(1) : '—';
}
function classIconHtml(quality) {
  const meta = CLASS_META[quality] || CLASS_META.Unknown;
  return `<span class="class-icon" style="background:${meta.color}">${meta.icon}</span>`;
}
function pieceImgSrc(piece) {
  const key = (piece === piece.toUpperCase() ? 'w' : 'b') + piece.toUpperCase();
  if (typeof PIECE_SVGS !== 'undefined' && PIECE_SVGS[key] && typeof svgToDataUrl === 'function') {
    return svgToDataUrl(PIECE_SVGS[key]);
  }
  return '';
}

/* ---------------- sound (synthesized, offline) ---------------- */
let audioCtx = null;
let soundMuted = false;
try { soundMuted = localStorage.getItem('cla-muted') === '1'; } catch {}
function ensureAudio() {
  if (!audioCtx) {
    const AC = window.AudioContext || window.webkitAudioContext;
    if (!AC) return null;
    audioCtx = new AC();
  }
  if (audioCtx.state === 'suspended') audioCtx.resume().catch(() => {});
  return audioCtx;
}
document.addEventListener('pointerdown', ensureAudio, { once: true });
function tone(freq, dur, { type = 'sine', gain = 0.16, delay = 0, slideTo = null } = {}) {
  const ctx = ensureAudio(); if (!ctx) return;
  const t = ctx.currentTime + delay;
  const osc = ctx.createOscillator(), g = ctx.createGain();
  osc.type = type; osc.frequency.setValueAtTime(freq, t);
  if (slideTo) osc.frequency.exponentialRampToValueAtTime(slideTo, t + dur);
  g.gain.setValueAtTime(gain, t);
  g.gain.exponentialRampToValueAtTime(0.0001, t + dur);
  osc.connect(g).connect(ctx.destination);
  osc.start(t); osc.stop(t + dur + 0.02);
}
function knock(freq = 170, gain = 0.28, delay = 0) {
  const ctx = ensureAudio(); if (!ctx) return;
  const t = ctx.currentTime + delay;
  // wooden thump: short pitched drop + filtered noise tap
  tone(freq, 0.09, { type: 'sine', gain, delay, slideTo: freq * 0.55 });
  const len = Math.max(1, Math.floor(ctx.sampleRate * 0.035));
  const buf = ctx.createBuffer(1, len, ctx.sampleRate);
  const data = buf.getChannelData(0);
  for (let i = 0; i < len; i++) data[i] = (Math.random() * 2 - 1) * (1 - i / len);
  const src = ctx.createBufferSource(); src.buffer = buf;
  const filter = ctx.createBiquadFilter();
  filter.type = 'bandpass'; filter.frequency.value = freq * 5; filter.Q.value = 1.1;
  const g = ctx.createGain(); g.gain.value = gain * 0.7;
  src.connect(filter).connect(g).connect(ctx.destination);
  src.start(t);
}
function playSound(name) {
  if (soundMuted) return;
  try {
    switch (name) {
      case 'move': knock(165, 0.26); break;
      case 'capture': knock(300, 0.34); knock(210, 0.2, 0.03); break;
      case 'check': knock(190, 0.26); tone(880, 0.14, { type: 'triangle', gain: 0.12, delay: 0.05 }); break;
      case 'castle': knock(165, 0.26); knock(150, 0.24, 0.13); break;
      case 'promotion': knock(180, 0.24); [523, 659, 784].forEach((f, i) =>
        tone(f, 0.16, { type: 'triangle', gain: 0.13, delay: 0.05 + i * 0.08 })); break;
      case 'correct': [659, 784, 988].forEach((f, i) =>
        tone(f, 0.22, { type: 'triangle', gain: 0.14, delay: i * 0.09 })); break;
      case 'wrong': tone(150, 0.28, { type: 'sawtooth', gain: 0.07, slideTo: 105 }); break;
      case 'start': [392, 523, 659].forEach((f, i) =>
        tone(f, 0.2, { type: 'triangle', gain: 0.12, delay: i * 0.09 })); break;
    }
  } catch {}
}
function playSanSound(san) {
  const t = String(san || '');
  if (t.includes('=')) playSound('promotion');
  else if (t.startsWith('O-O')) playSound('castle');
  else if (t.includes('x')) playSound('capture');
  else playSound('move');
  if (/[+#]$/.test(t) && !t.includes('=')) {
    setTimeout(() => { if (!soundMuted) tone(880, 0.14, { type: 'triangle', gain: 0.11 }); }, 90);
  }
}
// mute toggle in the panel header (persisted)
const muteBtn = document.createElement('button');
muteBtn.id = 'muteBtn'; muteBtn.type = 'button'; muteBtn.className = 'head-icon';
function renderMuteBtn() {
  muteBtn.textContent = soundMuted ? '🔇' : '🔊';
  muteBtn.title = soundMuted ? 'শব্দ চালু করো' : 'শব্দ বন্ধ করো';
}
muteBtn.addEventListener('click', () => {
  soundMuted = !soundMuted;
  try { localStorage.setItem('cla-muted', soundMuted ? '1' : '0'); } catch {}
  renderMuteBtn();
  if (!soundMuted) playSound('move');
});
renderMuteBtn();
document.querySelector('.panel-head')?.appendChild(muteBtn);

/* ---------------- board ---------------- */
function parseFenBoard(fen) {
  const rows = String(fen || START_FEN).split(' ')[0].split('/');
  const grid = {};
  rows.forEach((row, r) => {
    let f = 0;
    for (const ch of row) {
      if (/[1-8]/.test(ch)) { f += Number(ch); continue; }
      grid['abcdefgh'[f] + String(8 - r)] = ch;
      f += 1;
    }
  });
  return grid;
}
function squarePos(sq) {
  const files = state.orientation === 'white' ? 'abcdefgh' : 'hgfedcba';
  const ranks = state.orientation === 'white' ? '87654321' : '12345678';
  return { x: files.indexOf(sq[0]), y: ranks.indexOf(sq[1]) };
}
function renderBoard() {
  const grid = parseFenBoard(state.fen);
  const files = state.orientation === 'white' ? 'abcdefgh' : 'hgfedcba';
  const ranks = state.orientation === 'white' ? '87654321' : '12345678';
  const targets = new Map();
  if (state.selectedSquare) {
    state.legalMoves.filter(m => m.from === state.selectedSquare)
      .forEach(m => targets.set(m.to, m));
  }
  let html = '';
  for (const rank of ranks) {
    for (const file of files) {
      const sq = file + rank;
      const { x, y } = squarePos(sq);
      const isLight = ('abcdefgh'.indexOf(file) + Number(rank)) % 2 === 1;
      const classes = ['sq', isLight ? 'light' : 'dark'];
      if (state.lastMove && (sq === state.lastMove.from || sq === state.lastMove.to)) classes.push('last');
      if (sq === state.selectedSquare) classes.push('selected');
      if (targets.has(sq)) classes.push('target' + (grid[sq] ? ' capture' : ''));
      if (state.hintMove && sq === state.hintMove.from) classes.push('hint-from');
      if (state.hintMove && sq === state.hintMove.to) classes.push('hint-to');
      if (sq === state.wrongSquare) classes.push('wrong');
      if (sq === state.checkSquare) classes.push('check');
      const coordRank = file === files[0] ? `<span class="coord rank">${rank}</span>` : '';
      const coordFile = rank === ranks[7] ? `<span class="coord file">${file}</span>` : '';
      html += `<div class="${classes.join(' ')}" data-square="${sq}" ` +
        `style="left:${x * 12.5}%;top:${y * 12.5}%">${coordRank}${coordFile}</div>`;
    }
  }
  for (const [sq, piece] of Object.entries(grid)) {
    const { x, y } = squarePos(sq);
    html += `<img class="piece-img" data-square="${sq}" data-piece="${piece}" ` +
      `src="${pieceImgSrc(piece)}" alt="${piece}" draggable="false" ` +
      `style="left:${x * 12.5}%;top:${y * 12.5}%">`;
  }
  if (state.badge) {
    const meta = CLASS_META[state.badge.quality] || CLASS_META.Unknown;
    const bp = squarePos(state.badge.square);
    html += `<div class="class-badge" data-square="${state.badge.square}" ` +
      `style="left:${bp.x * 12.5}%;top:${bp.y * 12.5}%;background:${meta.color}">${meta.icon}</div>`;
  }
  html += arrowsHtml();
  els.board.innerHTML = html;
  updateEvalBar();
}
function arrowsHtml() {
  if (!state.arrows.length) return '';
  const center = (sq) => { const p = squarePos(sq); return [p.x * 100 + 50, p.y * 100 + 50]; };
  let defs = '', lines = '';
  state.arrows.forEach((a, i) => {
    const [x1, y1] = center(a.from), [x2, y2] = center(a.to);
    const dx = x2 - x1, dy = y2 - y1, len = Math.hypot(dx, dy) || 1;
    const ex = x2 - (dx / len) * 42, ey = y2 - (dy / len) * 42;
    const color = a.color || '#81b64c';
    defs += `<marker id="arrowHead${i}" markerWidth="3.2" markerHeight="3.2" refX="1.6" refY="1.6" orient="auto">` +
      `<path d="M0,0 L3.2,1.6 L0,3.2 z" fill="${color}"/></marker>`;
    lines += `<line class="board-arrow-line" x1="${x1}" y1="${y1}" x2="${ex}" y2="${ey}" ` +
      `stroke="${color}" stroke-width="26" stroke-linecap="round" ` +
      `opacity="${a.opacity ?? 0.85}" ${a.dashed ? 'stroke-dasharray="34 22"' : ''} ` +
      `marker-end="url(#arrowHead${i})" data-from="${a.from}" data-to="${a.to}"/>`;
  });
  return `<svg class="board-arrows" viewBox="0 0 800 800" aria-hidden="true"><defs>${defs}</defs>${lines}</svg>`;
}
function drawArrow(from, to, opts = {}) {
  if (!from || !to || from === to) return;
  state.arrows = [{ from, to, color: opts.color, dashed: !!opts.dashed, opacity: opts.opacity }];
  renderBoard();
}
function clearArrows() { state.arrows = []; }
function userOrientation() {
  return state.payload?.userSide === 'B' ? 'black' : 'white';
}
function updateEvalBar() {
  const cp = Math.max(-1500, Math.min(1500, state.currentCp || 0));
  const whiteShare = 1 / (1 + Math.exp(-0.00368208 * cp));
  els.evalWhite.style.height = (whiteShare * 100).toFixed(1) + '%';
  els.evalBar.classList.toggle('flipped', state.orientation === 'black');
  const text = Math.abs(cp) >= 1000 ? (cp > 0 ? 'M' : '-M')
    : (cp / 100).toFixed(1).replace('-', '−');
  const whiteBottom = state.orientation === 'white';
  els.evalNumBottom.textContent = whiteBottom ? text : '';
  els.evalNumTop.textContent = whiteBottom ? '' : text;
}
function animatePiece(from, to, done) {
  const img = els.board.querySelector(`.piece-img[data-square="${from}"]`);
  if (!img || !from || !to || from === to) { done && done(); return; }
  const a = squarePos(from), b = squarePos(to);
  const size = els.board.clientWidth / 8;
  const victim = els.board.querySelector(`.piece-img[data-square="${to}"]`);
  if (victim && victim !== img) victim.classList.add('captured-fade');
  img.classList.add('animating');
  img.style.transform = `translate(${(b.x - a.x) * size}px, ${(b.y - a.y) * size}px)`;
  setTimeout(() => done && done(), 250);
}

/* drag-and-drop + click-click */
let drag = null;
function squareFromEvent(e) {
  const rect = els.board.getBoundingClientRect();
  const x = Math.floor(((e.clientX - rect.left) / rect.width) * 8);
  const y = Math.floor(((e.clientY - rect.top) / rect.height) * 8);
  if (x < 0 || x > 7 || y < 0 || y > 7) return null;
  const files = state.orientation === 'white' ? 'abcdefgh' : 'hgfedcba';
  const ranks = state.orientation === 'white' ? '87654321' : '12345678';
  return files[x] + ranks[y];
}
function interactive() {
  return (state.tab === 'free' || (state.tab === 'puzzle' && !state.puzzleDone)) && !state.busy;
}
els.board.addEventListener('pointerdown', (e) => {
  if (!interactive()) return;
  const sq = squareFromEvent(e);
  if (!sq) return;
  e.preventDefault();
  const grid = parseFenBoard(state.fen);
  const turn = turnOf(state.fen);
  // click-click: a target square completes the move
  if (state.selectedSquare && sq !== state.selectedSquare) {
    const cands = state.legalMoves.filter(m => m.from === state.selectedSquare && m.to === sq);
    if (cands.length) { chooseMove(cands, turn); return; }
    const targetPiece = grid[sq];
    const ownTarget = targetPiece && ((turn === 'w') === (targetPiece === targetPiece.toUpperCase()));
    if (!ownTarget) {
      // legal list not loaded yet: still try the move, Python validates it
      chooseMove([{ uci: state.selectedSquare + sq, from: state.selectedSquare, to: sq }], turn);
      return;
    }
  }
  const piece = grid[sq];
  if (!piece || ((turn === 'w') !== (piece === piece.toUpperCase()))) {
    state.selectedSquare = null; renderBoard(); return;
  }
  state.selectedSquare = sq;
  state.wrongSquare = null;
  renderBoard();
  const img = els.board.querySelector(`.piece-img[data-square="${sq}"]`);
  drag = { from: sq, img, startX: e.clientX, startY: e.clientY, moved: false };
  try { els.board.setPointerCapture(e.pointerId); } catch {}
});
els.board.addEventListener('pointermove', (e) => {
  if (!drag || !drag.img) return;
  e.preventDefault();
  const dx = e.clientX - drag.startX, dy = e.clientY - drag.startY;
  if (!drag.moved && Math.hypot(dx, dy) < 5) return;
  drag.moved = true;
  drag.img.classList.add('dragging');
  drag.img.style.transform = `translate(${dx}px, ${dy}px) scale(1.06)`;
});
els.board.addEventListener('pointerup', (e) => {
  if (!drag) return;
  const { from, img, moved } = drag;
  drag = null;
  if (!moved) return; // plain click: selection stays
  const target = squareFromEvent(e);
  let cands = target
    ? state.legalMoves.filter(m => m.from === from && m.to === target) : [];
  if (!cands.length && target && target !== from) {
    const grid = parseFenBoard(state.fen);
    const turn = turnOf(state.fen);
    const tp = grid[target];
    const ownTarget = tp && ((turn === 'w') === (tp === tp.toUpperCase()));
    if (!ownTarget) cands = [{ uci: from + target, from, to: target }];
  }
  if (cands.length) {
    // glide the dragged piece into the target square, then apply
    const a = squarePos(from), b = squarePos(target);
    const size = els.board.clientWidth / 8;
    if (img) {
      img.classList.remove('dragging');
      img.classList.add('animating');
      img.style.transform = `translate(${(b.x - a.x) * size}px, ${(b.y - a.y) * size}px)`;
    }
    setTimeout(() => chooseMove(cands, turnOf(state.fen)), 160);
  } else if (img) {
    img.classList.remove('dragging');
    img.classList.add('animating');
    img.style.transform = '';
    setTimeout(renderBoard, 250);
  }
});
els.board.addEventListener('pointercancel', () => { drag = null; renderBoard(); });

function chooseMove(candidates, turn) {
  if (candidates.length > 1) { showPromoChooser(candidates, turn); return; }
  playMove(candidates[0]);
}
function showPromoChooser(candidates, turn) {
  els.promo.innerHTML = ['q', 'r', 'b', 'n'].map(p => {
    const piece = turn === 'w' ? p.toUpperCase() : p;
    return `<button data-promo="${p}" type="button" title="${p.toUpperCase()}">` +
      `<img src="${pieceImgSrc(piece)}" alt="${piece}"></button>`;
  }).join('');
  els.promo.classList.remove('hidden');
  els.promo.querySelectorAll('button').forEach(btn => {
    btn.addEventListener('click', async () => {
      els.promo.classList.add('hidden');
      const chosen = candidates.find(m => m.uci.endsWith(btn.dataset.promo)) || candidates[0];
      await playMove(chosen);
    });
  });
}

/* ---------------- payload / summary ---------------- */
function headlineFor(p) {
  const result = String(p.result || '').trim();
  const userSide = p.userSide === 'B' ? 'B' : 'W';
  if (/you (won|win)/i.test(result)) return '🏆 আপনি জিতে গেছেন!';
  if (/you (lost|lose)/i.test(result)) return 'আপনি হেরে গেছেন';
  if (/1-0/.test(result)) return userSide === 'W' ? '🏆 আপনি জিতে গেছেন!' : 'আপনি হেরে গেছেন';
  if (/0-1/.test(result)) return userSide === 'B' ? '🏆 আপনি জিতে গেছেন!' : 'আপনি হেরে গেছেন';
  if (/1\/2|draw|stalemate/i.test(result)) return '🤝 ড্র হয়েছে';
  return '';
}
function coachFallback(p) {
  const head = headlineFor(p);
  const accW = p.accuracy?.white, accB = p.accuracy?.black;
  const tp = p.turningPoint;
  let text = head ? head + ' ' : '';
  if (typeof accW === 'number' && typeof accB === 'number') {
    text += `Accuracy ছিল সাদা ${accW.toFixed(1)}, কালো ${accB.toFixed(1)}। `;
  }
  if (tp) {
    text += `খেলার মোড় ঘুরেছিল ${tp.moveNo || ''} ${tp.san} চালে — ওখানে ${Math.round(tp.cpLoss || 0)} cp ক্ষতি হয়েছিল। `;
  }
  text += 'Start Review চেপে চাল ধরে ধরে দেখো কোথায় কী হলো।';
  return text;
}
function renderPlayers() {
  const p = state.payload;
  if (!p) return;
  const white = { name: p.whiteName || 'White', rating: p.whiteRating, clock: p.whiteClock };
  const black = { name: p.blackName || 'Black', rating: p.blackRating, clock: p.blackClock };
  const top = state.orientation === 'white' ? black : white;
  const bottom = state.orientation === 'white' ? white : black;
  const userSide = p.userSide === 'B' ? 'B' : 'W';
  const nameHtml = (pl, side) => esc(pl.name) +
    (pl.rating ? ` <span class="rating">(${esc(pl.rating)})</span>` : '') +
    (side === userSide ? ' <span class="you-badge">তুমি</span>' : '');
  els.nameTop.innerHTML = nameHtml(top, state.orientation === 'white' ? 'B' : 'W');
  els.nameBottom.innerHTML = nameHtml(bottom, state.orientation === 'white' ? 'W' : 'B');
  els.avatarTop.textContent = (top.name || '?').trim().charAt(0).toUpperCase();
  els.avatarBottom.textContent = (bottom.name || '?').trim().charAt(0).toUpperCase();
  els.clockTop.textContent = top.clock || '--:--';
  els.clockBottom.textContent = bottom.clock || '--:--';
  els.accNameWhite.textContent = white.name + (userSide === 'W' ? ' (তুমি)' : '');
  els.accNameBlack.textContent = black.name + (userSide === 'B' ? ' (তুমি)' : '');
  els.avatarWhite.textContent = (white.name || '?').trim().charAt(0).toUpperCase();
  els.avatarBlack.textContent = (black.name || '?').trim().charAt(0).toUpperCase();
}
function renderSummary() {
  const p = state.payload;
  if (!p) return;
  renderPlayers();
  els.coachSummary.textContent = p.coachSummary || coachFallback(p);
  els.accW.textContent = fmtAcc(p.accuracy?.white);
  els.accB.textContent = fmtAcc(p.accuracy?.black);
  const skill = (v) => (v === null || v === undefined || v === '') ? '—'
    : (typeof v === 'number' && v > 0 ? '+' + v : String(v));
  els.skillsWhite.textContent = skill(p.skills?.white);
  els.skillsBlack.textContent = skill(p.skills?.black);
  els.counts.innerHTML = COUNT_ORDER.map(q =>
    `<div class="count-row"><span class="n n-left">${p.counts?.white?.[q] ?? 0}</span>` +
    `<span class="count-label">${classIconHtml(q)}<span class="count-name">${q}</span></span>` +
    `<span class="n n-right">${p.counts?.black?.[q] ?? 0}</span></div>`).join('');
  els.ratingWhite.textContent = p.gameRating?.white ?? '—';
  els.ratingBlack.textContent = p.gameRating?.black ?? '—';
  const phases = [['opening', 'Opening'], ['tactics', 'Tactics'],
    ['strategy', 'Strategy'], ['endgame', 'Endgame']];
  els.advanced.innerHTML = phases.map(([key, label]) => {
    const adv = p.advancedStats?.[key];
    const icon = (side) => {
      const meta = ADV_META[adv?.[side]];
      return meta
        ? `<span class="class-icon" style="background:${meta.color}">${meta.icon}</span>`
        : '<span class="class-icon" style="background:#3d3a37">🔒</span>';
    };
    // fall back to phase accuracy when advancedStats absent
    const fallback = p.phases?.[key];
    const cell = (side) => adv ? icon(side)
      : `<span style="font-weight:700">${fmtAcc(fallback?.[side])}</span>`;
    return `<div class="advanced-row"><span class="stat-label">${label}</span>` +
      `<span class="adv-icon">${cell('white')}</span>` +
      `<span class="adv-icon">${cell('black')}</span></div>`;
  }).join('');
  drawGraphs();
}

/* ---------------- eval graph ---------------- */
function drawGraph(canvas) {
  if (!canvas) return;
  const ctx = canvas.getContext('2d');
  const W = canvas.width, H = canvas.height;
  ctx.clearRect(0, 0, W, H);
  ctx.fillStyle = '#1f1d1b'; ctx.fillRect(0, 0, W, H);
  const data = state.payload?.evalGraph || [];
  if (data.length < 2) {
    ctx.fillStyle = '#8a8681'; ctx.font = '22px Segoe UI';
    ctx.fillText('Eval data নেই', 18, H / 2);
    return;
  }
  const clamp = (cp) => Math.max(-800, Math.min(800, cp || 0));
  const x = (i) => (i / (data.length - 1)) * (W - 20) + 10;
  const y = (cp) => H / 2 - (clamp(cp) / 800) * (H / 2 - 10);
  ctx.beginPath();
  ctx.moveTo(x(0), y(data[0]));
  data.forEach((cp, i) => ctx.lineTo(x(i), y(cp)));
  ctx.lineTo(x(data.length - 1), H); ctx.lineTo(x(0), H); ctx.closePath();
  ctx.fillStyle = '#f5f5f5'; ctx.fill();
  ctx.beginPath();
  data.forEach((cp, i) => i === 0 ? ctx.moveTo(x(i), y(cp)) : ctx.lineTo(x(i), y(cp)));
  ctx.strokeStyle = '#8a8681'; ctx.lineWidth = 2; ctx.stroke();
  // classification dots
  const rows = state.payload.rows || [];
  rows.forEach((r, i) => {
    const meta = CLASS_META[r.quality];
    if (!meta || ['Good', 'Book'].includes(r.quality)) return;
    ctx.beginPath(); ctx.arc(x(i + 1), y(data[i + 1]), 6, 0, Math.PI * 2);
    ctx.fillStyle = meta.color; ctx.fill();
  });
  const sel = state.selectedRow + 1;
  if (sel >= 0 && sel < data.length) {
    ctx.strokeStyle = '#81b64c'; ctx.lineWidth = 3;
    ctx.beginPath(); ctx.moveTo(x(sel), 0); ctx.lineTo(x(sel), H); ctx.stroke();
  }
}
function drawGraphs() { drawGraph(els.graph); drawGraph(els.graph2); }
[els.graph, els.graph2].forEach(canvas => {
  canvas.addEventListener('click', (e) => {
    const data = state.payload?.evalGraph || [];
    if (data.length < 2) return;
    const rect = canvas.getBoundingClientRect();
    const point = Math.round(((e.clientX - rect.left) / rect.width) * (data.length - 1));
    selectRow(Math.max(-1, Math.min((state.payload.rows || []).length - 1, point - 1)));
    if (state.tab === 'review' && !state.reviewing) startReviewMode();
  });
});

/* ---------------- move list / coach ---------------- */
function renderMoves() {
  const rows = state.payload?.rows || [];
  let html = '';
  for (let i = 0; i < rows.length; i += 2) {
    const w = rows[i], b = rows[i + 1];
    const cell = (r, idx) => r
      ? `<button class="move-cell ${idx === state.selectedRow ? 'selected' : ''}" data-row="${idx}" type="button">` +
        `${esc(r.san)} ${classIconHtml(r.quality)}</button>`
      : '<span class="move-cell empty"></span>';
    html += `<span class="move-num">${w.moveNo}.</span>${cell(w, i)}${cell(b, i + 1)}`;
  }
  els.movesGrid.innerHTML = html || '<span class="move-num">—</span>';
  els.movesGrid.querySelectorAll('.move-cell[data-row]').forEach(el => {
    el.addEventListener('click', () => selectRow(Number(el.dataset.row)));
  });
  const sel = els.movesGrid.querySelector('.move-cell.selected');
  if (sel && sel.scrollIntoView) sel.scrollIntoView({ block: 'nearest', behavior: 'smooth' });
}
function renderCoach() {
  const rows = state.payload?.rows || [];
  const r = rows[state.selectedRow];
  if (!r) {
    els.coachClassIcon.textContent = '📖';
    els.coachClassIcon.style.background = CLASS_META.Book.color;
    els.coachClassLabel.textContent = 'শুরুর position';
    els.coachEval.textContent = '+0.00';
    els.coachExplain.innerHTML = 'Next চাপো, চাল ধরে ধরে পুরো game-টা দেখি।';
    return;
  }
  const meta = CLASS_META[r.quality] || CLASS_META.Unknown;
  els.coachClassIcon.textContent = meta.icon;
  els.coachClassIcon.style.background = meta.color;
  els.coachClassLabel.textContent = `${r.san} · ${r.quality} (${meta.bn})`;
  els.coachEval.textContent = r.evalAfter ?? '—';
  els.coachExplain.innerHTML =
    `${esc(r.explanation || 'এই চাল নিয়ে আলাদা মন্তব্য নেই।')}` +
    `<br><span style="color:#c2b096">Eval ${esc(r.evalBefore ?? '—')} → ${esc(r.evalAfter ?? '—')}` +
    ` · ক্ষতি ${Math.round(r.cpLoss || 0)} cp` +
    (r.bestMove && r.bestMove !== r.san ? ` · সেরা চাল ছিল <b>${esc(r.bestMove)}</b>` : '') +
    `</span>`;
  els.coachExplain.classList.toggle('hidden', !state.explainOpen);
  const bubble = els.coachClassLabel.closest('.coach-bubble');
  if (bubble) { bubble.classList.remove('bubble-fade'); void bubble.offsetWidth; bubble.classList.add('bubble-fade'); }
}

/* ---------------- replay ---------------- */
function currentReplayFen() {
  const rows = state.payload?.rows || [];
  if (state.selectedRow < 0) return rows[0]?.fenBefore || START_FEN;
  return rows[state.selectedRow]?.fenAfter || START_FEN;
}
function uciParts(uci) {
  const m = String(uci || '').match(/^([a-h][1-8])([a-h][1-8])/);
  return m ? { from: m[1], to: m[2] } : null;
}
function checkSquareFor(fen, san) {
  if (!/[+#]/.test(String(san || ''))) return null;
  const grid = parseFenBoard(fen);
  const king = turnOf(fen) === 'w' ? 'K' : 'k';
  return Object.keys(grid).find(sq => grid[sq] === king) || null;
}
function applyReplay(animateFrom) {
  const rows = state.payload?.rows || [];
  const r = rows[state.selectedRow];
  const targetFen = currentReplayFen();
  state.currentCp = r ? (r.cpAfter ?? state.payload?.evalGraph?.[state.selectedRow + 1] ?? 0)
    : (state.payload?.evalGraph?.[0] ?? 0);
  state.lastMove = uciParts(r?.playedUci);
  state.badge = (r && state.lastMove)
    ? { square: state.lastMove.to, quality: r.quality } : null;
  state.checkSquare = checkSquareFor(targetFen, r?.san);
  state.selectedSquare = null; state.hintMove = null; state.wrongSquare = null;
  clearArrows();
  if (state.explainOpen && r?.bestUci && r.bestMove && r.bestMove !== r.san) {
    const bp = uciParts(r.bestUci);
    if (bp) state.arrows = [{ from: bp.from, to: bp.to, color: '#e3aa1e', dashed: true, opacity: 0.8 }];
  }
  state.legalMoves = [];
  els.message.textContent = r
    ? `${r.moveNo}${r.side === 'W' ? '.' : '…'} ${r.san} — ${(CLASS_META[r.quality] || {}).bn || r.quality || ''}`
    : 'শুরুর position';
  if (animateFrom && state.lastMove) {
    state.fen = animateFrom;
    renderBoard();
    animatePiece(state.lastMove.from, state.lastMove.to, () => {
      state.fen = targetFen; renderBoard();
    });
  } else {
    state.fen = targetFen;
    renderBoard();
  }
  renderMoves(); renderCoach(); drawGraphs();
}
function selectRow(idx) {
  const rows = state.payload?.rows || [];
  const prev = state.selectedRow;
  state.selectedRow = Math.max(-1, Math.min(rows.length - 1, idx));
  if (state.tab === 'review' && state.selectedRow !== prev && state.selectedRow >= 0) {
    playSanSound(rows[state.selectedRow]?.san);
  }
  let animateFrom = null;
  if (state.tab === 'review' && Math.abs(state.selectedRow - prev) === 1) {
    const r = rows[Math.max(prev, state.selectedRow)];
    if (r?.playedUci) animateFrom = state.selectedRow > prev ? r.fenBefore : r.fenAfter;
    if (state.selectedRow < prev && r?.playedUci) {
      // animate backwards: piece slides to -> from, handled by lastMove swap
      const parts = uciParts(r.playedUci);
      state.fen = r.fenAfter; state.lastMove = parts;
      state.currentCp = r.cpBefore ?? 0;
      renderBoard();
      animatePiece(parts.to, parts.from, () => applyReplay(null));
      renderMoves(); renderCoach(); drawGraphs();
      return;
    }
  }
  if (state.tab === 'review') applyReplay(animateFrom);
  else { renderMoves(); renderCoach(); drawGraphs(); }
}
function startReviewMode() {
  playSound('start');
  state.reviewing = true;
  els.reviewView.classList.remove('view-in'); void els.reviewView.offsetWidth;
  els.reviewView.classList.add('view-in');
  els.summaryView.classList.add('hidden');
  els.reviewView.classList.remove('hidden');
  els.back.classList.remove('hidden');
  if (state.selectedRow < 0) selectRow(0);
  else applyReplay(null);
}
function stopReviewMode() {
  state.reviewing = false;
  stopAutoplay();
  els.summaryView.classList.remove('hidden');
  els.summaryView.classList.remove('view-in'); void els.summaryView.offsetWidth;
  els.summaryView.classList.add('view-in');
  els.reviewView.classList.add('hidden');
  els.back.classList.add('hidden');
  drawGraphs();
}
els.startReview.addEventListener('click', startReviewMode);
els.back.addEventListener('click', stopReviewMode);
els.explainBtn.addEventListener('click', () => {
  state.explainOpen = !state.explainOpen;
  renderCoach();
  applyReplay(null); // shows/hides the best-move arrow with the explanation
});
els.nextMove.addEventListener('click', () => selectRow(state.selectedRow + 1));
$('pbStart').addEventListener('click', () => selectRow(-1));
$('pbPrev').addEventListener('click', () => selectRow(state.selectedRow - 1));
$('pbNext').addEventListener('click', () => selectRow(state.selectedRow + 1));
$('pbEnd').addEventListener('click', () => selectRow((state.payload?.rows || []).length - 1));
function stopAutoplay() {
  if (state.autoplay) { clearInterval(state.autoplay); state.autoplay = null; }
  $('pbPlay').textContent = '▶';
}
$('pbPlay').addEventListener('click', () => {
  if (state.autoplay) { stopAutoplay(); return; }
  $('pbPlay').textContent = '⏸';
  state.autoplay = setInterval(() => {
    if (state.selectedRow >= (state.payload?.rows || []).length - 1) { stopAutoplay(); return; }
    selectRow(state.selectedRow + 1);
  }, 1100);
});
document.addEventListener('keydown', (e) => {
  if (state.tab !== 'review') return;
  if (e.key === 'ArrowRight') selectRow(state.selectedRow + 1);
  if (e.key === 'ArrowLeft') selectRow(state.selectedRow - 1);
});
els.flip.addEventListener('click', () => {
  state.orientation = state.orientation === 'white' ? 'black' : 'white';
  renderPlayers(); renderBoard();
});

/* ---------------- tabs / modes ---------------- */
function setTab(tab) {
  state.tab = tab;
  stopAutoplay();
  document.querySelectorAll('#tabs button').forEach(b =>
    b.classList.toggle('active', b.dataset.tab === tab));
  ['review', 'free', 'puzzle', 'pgn'].forEach(t =>
    $('page-' + t).classList.toggle('hidden', t !== tab));
  state.selectedSquare = null; state.hintMove = null; state.wrongSquare = null;
  clearArrows();
  state.badge = null;
  if (tab !== 'puzzle') state.orientation = userOrientation();
  renderPlayers();
  if (tab === 'review') applyReplay(null);
  else if (tab === 'free') startFreePlay();
  else if (tab === 'puzzle') startPuzzle(state.puzzleIndex);
  else renderBoard();
}
document.querySelectorAll('#tabs button').forEach(b =>
  b.addEventListener('click', () => setTab(b.dataset.tab)));

/* ---------------- free play ---------------- */
async function loadLegal(fen) {
  try {
    const data = await api('/api/legal', { fen });
    state.legalMoves = data.ok ? (data.legalMoves || []) : [];
  } catch { state.legalMoves = []; }
}
async function startFreePlay() {
  state.freeBaseFen = currentReplayFen();
  state.fen = state.freeBaseFen;
  state.freeHistory = [];
  state.lastMove = null; state.checkSquare = null; clearArrows();
  els.message.textContent = 'নিজে খেলো — দুই পাশের চালই তুমি, drag বা click করে দাও';
  hideHint(els.hintPanel);
  renderFreeHistory();
  await loadLegal(state.fen);
  renderBoard();
}
function renderFreeHistory() {
  els.freeHistory.textContent = state.freeHistory.length
    ? state.freeHistory.map((h, i) =>
        (i % 2 === 0 ? `${Math.floor(i / 2) + 1}. ` : '') + h.san).join(' ')
    : 'এখনো কোনো চাল দাওনি। Piece drag করে বা click করে চাল দাও।';
  els.freeHistory.scrollTop = els.freeHistory.scrollHeight;
}
els.undo.addEventListener('click', async () => {
  if (!state.freeHistory.length) return;
  state.freeHistory.pop();
  state.fen = state.freeHistory.length
    ? state.freeHistory[state.freeHistory.length - 1].fen : state.freeBaseFen;
  state.selectedSquare = null; state.hintMove = null; state.lastMove = null;
  clearArrows();
  hideHint(els.hintPanel); renderFreeHistory();
  await loadLegal(state.fen);
  renderBoard();
});
els.resetFree.addEventListener('click', () => startFreePlay());

/* ---------------- puzzle ---------------- */
function currentPuzzle() { return (state.payload?.puzzles || [])[state.puzzleIndex] || null; }
async function startPuzzle(idx) {
  const puzzles = state.payload?.puzzles || [];
  if (!puzzles.length) {
    state.fen = currentReplayFen();
    els.puzzleMeta.textContent = 'এই game-এ puzzle বানানোর মতো বড় ভুল পাওয়া যায়নি 🎉';
    els.message.textContent = 'Puzzle নেই';
    state.legalMoves = [];
    clearArrows();
    renderBoard();
    return;
  }
  state.puzzleIndex = ((idx % puzzles.length) + puzzles.length) % puzzles.length;
  const pz = currentPuzzle();
  state.fen = pz.fen;
  state.orientation = pz.side === 'B' ? 'black' : 'white';
  state.puzzleHintLevel = 0;
  state.puzzleSolutionShown = false;
  clearArrows();
  state.puzzleDone = state.puzzleSolved.has(pz.id);
  state.lastMove = null; state.checkSquare = null;
  renderPlayers();
  els.puzzleMeta.textContent =
    `🧩 Puzzle ${state.puzzleIndex + 1}/${puzzles.length} · Score ${state.puzzleScore} · Streak ${state.puzzleStreak}` +
    (state.puzzleDone ? ' · আগেই solve করা ✓' : '');
  els.puzzleBubble.textContent =
    `${pz.side === 'B' ? 'কালো' : 'সাদা'}র চাল। তুমি খেলেছিলে ${pz.san} — ওতে ${Math.round(pz.cpLoss || 0)} cp ক্ষতি হয়েছিল। সেরা চালটা খুঁজে বের করো!`;
  els.message.textContent = `Puzzle ${state.puzzleIndex + 1} — সেরা চালটা দাও`;
  hideHint(els.puzzleHintPanel);
  await loadLegal(state.fen);
  renderBoard();
}
els.nextPuzzle.addEventListener('click', () => startPuzzle(state.puzzleIndex + 1));
els.solution.addEventListener('click', () => {
  const pz = currentPuzzle();
  if (!pz || state.puzzleDone) return;
  const parts = uciParts(pz.solutionUci);
  state.hintMove = parts;
  state.puzzleSolutionShown = true;
  showHint(els.puzzleHintPanel,
    `✅ Solution: <span class="best">${esc(pz.solutionSan)}</span> — সবুজ arrow-টা দেখো, চালটা এখন board-এ খেলে দেখাচ্ছি।` +
    `<br>তুমি খেলেছিলে ${esc(pz.san)} — ওতে ${Math.round(pz.cpLoss || 0)} cp ক্ষতি হয়েছিল।`);
  if (parts) drawArrow(parts.from, parts.to, { color: '#81b64c', opacity: 0.92 });
  const puzzleId = pz.id;
  setTimeout(() => {
    const now = currentPuzzle();
    if (state.tab === 'puzzle' && now && now.id === puzzleId && !state.puzzleDone && parts) {
      playMove({ uci: pz.solutionUci, from: parts.from, to: parts.to });
    }
  }, 1100);
});

/* ---------------- moves ---------------- */
async function playMove(move) {
  state.selectedSquare = null;
  if (state.tab === 'puzzle') {
    const pz = currentPuzzle();
    if (pz && String(move.uci).slice(0, 4) === String(pz.solutionUci).slice(0, 4)) {
      state.puzzleDone = true;
      if (!state.puzzleSolutionShown) clearArrows();
      if (!state.puzzleSolved.has(pz.id)) {
        state.puzzleSolved.add(pz.id);
        if (!state.puzzleSolutionShown) {
          state.puzzleScore += 1;
          state.puzzleStreak += 1;
        }
      }
      const res = await api('/api/move', { fen: state.fen, from: move.from, to: move.to,
        promotion: pz.solutionUci[4] || move.uci[4] || undefined }).catch(() => null);
      if (res?.ok) { state.fen = res.fen; state.lastMove = { from: move.from, to: move.to }; }
      state.legalMoves = [];
      if (state.puzzleSolutionShown) playSanSound(pz.solutionSan);
      else playSound('correct');
      els.message.textContent = `🎉 ঠিক হয়েছে! ${pz.solutionSan}`;
      els.puzzleMeta.textContent =
        `🧩 Puzzle ${state.puzzleIndex + 1}/${(state.payload.puzzles || []).length}` +
        ` · Score ${state.puzzleScore} · Streak ${state.puzzleStreak}`;
      showHint(els.puzzleHintPanel,
        `✅ দারুণ! সেরা চাল ছিল <span class="best">${esc(pz.solutionSan)}</span>। পরের puzzle-এ যাও ▶`);
      renderBoard();
      return;
    }
    state.puzzleStreak = 0;
    playSound('wrong');
    state.wrongSquare = move.to;
    els.message.textContent = '❌ এটা সেরা চাল নয় — আবার চেষ্টা করো, দরকার হলে Hint নাও 💡';
    renderBoard();
    return;
  }
  state.busy = true;
  try {
    const res = await api('/api/move', { fen: state.fen, from: move.from, to: move.to,
      promotion: move.uci[4] || undefined });
    if (!res.ok) { els.message.textContent = '❌ ওই চালটা হয় না — অন্য চাল দাও'; setStatus('চালটা হলো না: ' + (res.error || 'অজানা error'), 'error'); return; }
    state.fen = res.fen;
    state.lastMove = { from: move.from, to: move.to };
    state.checkSquare = checkSquareFor(res.fen, res.san);
    state.hintMove = null;
    clearArrows();
    hideHint(els.hintPanel);
    playSanSound(res.san);
    state.freeHistory.push({ fen: res.fen, san: res.san });
    state.legalMoves = (res.legalMoves || []).map(uci => {
      const p = uciParts(uci);
      return { uci, from: p?.from, to: p?.to, san: '' };
    });
    if (!state.legalMoves.length && !res.gameOver) await loadLegal(state.fen);
    els.message.textContent = res.gameOver
      ? `🏁 ${res.headline || 'খেলা শেষ'}`
      : `${res.san} — এবার ${turnOf(state.fen) === 'w' ? 'সাদা' : 'কালো'}র চাল`;
    renderFreeHistory();
  } catch {
    setStatus('Python-এর সঙ্গে যোগাযোগ হলো না — app চালু আছে তো?', 'error');
  } finally {
    state.busy = false;
    renderBoard();
  }
}

/* ---------------- hint ---------------- */
function showHint(panel, html) { panel.innerHTML = html; panel.classList.remove('hidden'); }
function hideHint(panel) { panel.classList.add('hidden'); }
els.puzzleHint.addEventListener('click', () => {
  const pz = currentPuzzle();
  if (!pz) return;
  state.puzzleHintLevel += 1;
  if (state.puzzleHintLevel === 1) {
    showHint(els.puzzleHintPanel,
      `💡 ${esc(pz.hint || 'ভালো করে board-টা দেখো — কোন piece-টা বিপদে, সুযোগ কোথায়?')}`);
  } else {
    const parts = uciParts(pz.solutionUci);
    state.hintMove = parts;
    showHint(els.puzzleHintPanel,
      `💡 Arrow-টা দেখো — <span class="best">${esc(parts?.from || '')}</span> ঘরের piece-টা ওই দিকে যাবে। এবার নিজে চালটা দাও!`);
    if (parts) drawArrow(parts.from, parts.to, { color: '#e3aa1e', dashed: true, opacity: 0.75 });
    else renderBoard();
  }
});
els.hint.addEventListener('click', async () => {
  els.hint.disabled = true;
  try {
    const data = await api('/api/hint', { fen: state.fen });
    if (!data.ok) throw new Error(data.error || 'hint পাওয়া গেল না');
    state.hintMove = uciParts(data.bestUci);
    if (state.hintMove) {
      state.arrows = [{ from: state.hintMove.from, to: state.hintMove.to, color: '#81b64c', opacity: 0.9 }];
    }
    if (typeof data.whiteCp === 'number') state.currentCp = data.whiteCp;
    const line = data.lines?.[0]?.pv || '';
    showHint(els.hintPanel,
      `💡 সেরা চাল: <span class="best">${esc(data.bestMove)}</span> · Eval <b>${esc(data.evalText)}</b>` +
      (line ? `<br><span style="color:#c2b096">Line: ${esc(line)}</span>` : ''));
    renderBoard();
  } catch {
    setStatus('Hint পাওয়া গেল না — Python app চালু আছে তো?', 'error');
  } finally { els.hint.disabled = false; }
});

/* ---------------- PGN ---------------- */
els.copyPgn.addEventListener('click', async () => {
  const pgn = state.payload?.pgn || els.pgnInput.value.trim();
  if (!pgn) { setStatus('Copy করার মতো PGN নেই', 'error'); return; }
  try {
    await navigator.clipboard.writeText(pgn);
    setStatus('✅ PGN copy হয়েছে — পরে paste করে আবার analysis করতে পারবে', 'ok');
  } catch {
    els.pgnInput.value = pgn; els.pgnInput.select();
    document.execCommand('copy');
    setStatus('✅ PGN copy হয়েছে', 'ok');
  }
});
els.analyzePgn.addEventListener('click', async () => {
  const pgn = els.pgnInput.value.trim();
  if (!pgn) { setStatus('আগে PGN paste করো', 'error'); return; }
  els.analyzePgn.disabled = true;
  setStatus('⏳ PGN analysis চলছে… (offline, Python-এই হচ্ছে)');
  try {
    const data = await api('/api/pgn', { pgn });
    if (!data.ok) throw new Error(data.error || 'PGN বোঝা গেল না');
    applyPayload(data);
    setTab('review');
    setStatus('✅ PGN analysis তৈরি — Review, নিজে খেলো আর Puzzle সবই চলবে', 'ok');
  } catch (e) {
    setStatus('PGN analysis হলো না: ' + e.message + ' — Python app চালু আছে তো?', 'error');
  } finally { els.analyzePgn.disabled = false; }
});

/* ---------------- load ---------------- */
function applyPayload(payload) {
  state.payload = payload;
  state.puzzleIndex = 0;
  state.puzzleSolved = new Set();
  state.puzzleScore = 0;
  state.puzzleStreak = 0;
  state.orientation = payload.userSide === 'B' ? 'black' : 'white';
  state.reviewing = false;
  els.summaryView.classList.remove('hidden');
  els.reviewView.classList.add('hidden');
  els.back.classList.add('hidden');
  if (payload.pgn && !els.pgnInput.value.trim()) els.pgnInput.value = payload.pgn;
  renderSummary();
  state.selectedRow = (payload.rows || []).length - 1;
  applyReplay(null);
}
async function loadReview() {
  const gameId = new URLSearchParams(window.location.search).get('game');
  setStatus(gameId ? '⏳ Save করা game লোড হচ্ছে… (ধাপ ১/২: archive থেকে আনা)' : '⏳ Analysis লোড হচ্ছে…');
  try {
    if (gameId) {
      const saved = await api('/api/games/' + encodeURIComponent(gameId), undefined, 15000);
      const savedPgn = saved.pgn || (saved.game && saved.game.pgn);
      if (!saved.ok) throw new Error(saved.error || 'Save করা game-টা পাওয়া গেল না (id ' + gameId + ')');
      if (!savedPgn) throw new Error('এই game-এর PGN save নেই — Games page থেকে আবার import করে দেখো');
      setStatus('⏳ Game পাওয়া গেছে, engine analysis হচ্ছে… (ধাপ ২/২, একটু সময় লাগতে পারে)');
      const data = await api('/api/pgn', { pgn: savedPgn }, 90000);
      if (!data.ok) throw new Error(data.error || 'Game analysis হলো না');
      applyPayload(data);
      setStatus('✅ Save করা game-এর Review তৈরি — Start Review চাপো, নিজে খেলো, puzzle solve করো', 'ok');
      return;
    }
    const data = await api('/api/review', undefined, 90000);
    if (!data.ok) throw new Error(data.error || 'এখনো কোনো game review তৈরি হয়নি');
    applyPayload(data);
    setStatus('✅ Review তৈরি — Start Review চাপো, নিজে খেলো, puzzle solve করো', 'ok');
  } catch (e) {
    setStatusWithRetry('⚠ Review খুলল না: ' + e.message + ' — Python app চালু করে আবার চেষ্টা করো, অথবা PGN tab-এ paste করো।');
    els.coachSummary.textContent = 'Review পাওয়া যায়নি। Python app চালু আছে কিনা দেখো, অথবা PGN tab-এ PGN paste করে offline analysis করো।';
    renderBoard();
  }
}
els.reload.addEventListener('click', loadReview);

function bindScrollHold(btn, el, dir) {
  let timer = null;
  const step = () => el.scrollBy({ top: dir * 170, behavior: 'smooth' });
  btn.addEventListener('click', step);
  btn.addEventListener('mousedown', () => { timer = setInterval(step, 220); });
  ['mouseup', 'mouseleave'].forEach(ev =>
    btn.addEventListener(ev, () => { if (timer) clearInterval(timer); }));
}
bindScrollHold($('movesUpBtn'), els.movesWrap, -1);
bindScrollHold($('movesDownBtn'), els.movesWrap, 1);

renderBoard();
loadReview();
