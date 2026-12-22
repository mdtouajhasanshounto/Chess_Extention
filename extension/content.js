(() => {
  if (window.__chessMoveOverlayInit) return;
  window.__chessMoveOverlayInit = true;

  const STATE = {
    visible: true,
    minimized: false,
    pythonConnected: false,
    pythonEverConnected: false,
    pythonReconnecting: false, // was connected, then lost: stale data cleared
    pythonLastError: '',
    pythonLastPushAt: 0,
    _analysisMismatchAt: 0,
    _lastForcePushAt: 0,
    lastMovesKey: '',
    lastFen: '',
    lastPly: -1,
    fenByPly: {}, // ply -> fen captured while overlay running
    engine: null,
    engineReady: false,
    engineBusy: false,
    pendingAnalyze: null,
    lastAnalysis: null,
    lastQuality: null,
    analysisCache: new Map(), // fen -> engine result (avoid re-search)
    autoAnalyzeRunning: false,
    autoAnalyzePending: false,
    gameResult: '',
    learning: { on: false, hintStage: 0, lastPly: -1, data: null,
      verdictKey: '', arrow: null, listKey: '', renderKey: '',
      lastAnalysisFetchAt: 0, analysisFetchPly: -1, analysisCache: null,
      retryTimer: 0, arrowRaf: 0, arrowRectKey: '',
      pendingSince: 0, pendingForPly: -1, lastWatchdogPushAt: 0,
      watchdogPushCount: 0, retrying: false },
    _lastRenderAt: 0, _lastSnapshotAt: 0,
    _lastPushKey: '',
    _lastPushAt: 0,
  };

  function detectGameResult() {
    // Look only inside modal / game-over / result containers so chat or
    // move-list text cannot trigger a false game-over.
    try {
      const boxes = document.querySelectorAll(
        '[class*="game-over"], [class*="gameOver"], [class*="modal"], ' +
        '[class*="result"], [data-cy*="game-over"], [data-cy*="result"]'
      );
      for (const box of boxes) {
        const text = (box.innerText || box.textContent || '').replace(/\s+/g, ' ').trim();
        if (!text || text.length > 400) continue;
        const m = text.match(
          /(you won|you lost|you win|you lose|draw|stalemate|checkmate|resign\w*|timeout|time out|won by [a-z ]+|wins)/i
        );
        if (m && /(won|lost|win|lose|draw|stalemate|checkmate|resign|timeout|time out)/i.test(text)) {
          // Keep it short: headline + reason, e.g. "You Won! by checkmate"
          const short = text.slice(0, 120);
          if (/you (won|win|lost|lose)|draw|stalemate/i.test(short)) return short;
          if (/won|resign|timeout|checkmate/i.test(short)) return short;
        }
      }
    } catch {}
    return '';
  }

  function pieceVisualY(el) {
    // Where the piece sits on screen: larger Y = lower on the board.
    try {
      const r = el.getBoundingClientRect && el.getBoundingClientRect();
      if (r && r.height > 0) return r.top + r.height / 2;
    } catch {}
    const style = (el.getAttribute && el.getAttribute('style')) || '';
    const m = style.match(/translate\((-?\d+(?:\.\d+)?)%\s*,\s*(-?\d+(?:\.\d+)?)%\)/);
    if (m) return parseFloat(m[2]); // 0 = top row, 700 = bottom row
    return null;
  }

  function orientationFromPieces(board) {
    // Chess.com's current board often has no 'flipped' class, so look at
    // where the pieces actually are: the side whose home-rank pieces sit
    // lower on screen is the side at the bottom.
    try {
      const els = deepQueryAll(board, '.piece, [data-piece]');
      const home = { w: [], b: [] }; // pieces still on their home ranks
      const all = { w: [], b: [] };
      for (const el of els) {
        const classes = Array.from(el.classList || []);
        let pieceClass = classes.find((c) => /^[wb][prnbqk]$/.test(c));
        if (!pieceClass) {
          const dp = (el.getAttribute && el.getAttribute('data-piece') || '').toLowerCase();
          if (/^[wb][prnbqk]$/.test(dp)) pieceClass = dp;
        }
        if (!pieceClass) continue;
        const y = pieceVisualY(el);
        if (y === null) continue;
        const color = pieceClass[0];
        all[color].push(y);
        const squareClass = classes.find((c) => /^square-\d\d$/.test(c));
        const ds = el.getAttribute && el.getAttribute('data-square');
        let rank = null;
        if (squareClass) rank = parseInt(squareClass[8], 10);
        else if (ds && /^[a-h][1-8]$/.test(ds)) rank = parseInt(ds[1], 10);
        if (rank !== null && ((color === 'w' && rank <= 2) || (color === 'b' && rank >= 7))) {
          home[color].push(y);
        }
      }
      const avg = (a) => a.reduce((s, v) => s + v, 0) / a.length;
      const pick = (home.w.length && home.b.length) ? home : all;
      if (pick.w.length && pick.b.length) {
        const diff = avg(pick.w) - avg(pick.b);
        if (Math.abs(diff) > 1) return diff > 0 ? 'white' : 'black';
      }
    } catch {}
    return null;
  }

  function orientationFromCoords(board) {
    // Rank label at the bottom-left corner: '1' => White at bottom,
    // '8' => Black at bottom.
    try {
      const labels = deepQueryAll(board, '[class*="coordinate"], text')
        .map((el) => ({ el, text: (el.textContent || '').trim() }))
        .filter(({ text }) => text === '1' || text === '8');
      let best = null;
      for (const { el, text } of labels) {
        const r = el.getBoundingClientRect && el.getBoundingClientRect();
        if (!r || !r.height) continue;
        const score = r.top - r.left; // bottom-left = large top, small left
        if (!best || score > best.score) best = { score, text };
      }
      if (best) return best.text === '1' ? 'white' : 'black';
    } catch {}
    return null;
  }

  function getOrientation() {
    // 'black' means the board is flipped: Black at the bottom (the user
    // is playing Black). Multi-signal: explicit markers first, then the
    // pieces' on-screen positions, then coordinate labels.
    const board = document.querySelector('wc-chess-board, chess-board');
    if (!board) return 'white';
    if (board.classList.contains('flipped')) return 'black';
    const flipped = board.getAttribute('data-flipped');
    if (flipped === 'true' || flipped === '1') return 'black';
    const declared = (board.getAttribute('data-orientation') ||
      board.getAttribute('orientation') || '').toLowerCase();
    if (declared === 'black' || declared === 'white') return declared;
    return orientationFromPieces(board) || orientationFromCoords(board) || 'white';
  }

  function getPlayerNames() {
    let whiteName = 'White';
    let blackName = 'Black';
    // Color-specific containers first: they say directly who is White/Black,
    // independent of board orientation.
    const byColor = (sel) => {
      const el = document.querySelector(sel);
      const t = el && el.textContent.trim();
      return t || null;
    };
    const colorWhite = byColor(
      '.cc-user-username-white .cc-user-username-component, .cc-user-username-white');
    const colorBlack = byColor(
      '.cc-user-username-black .cc-user-username-component, .cc-user-username-black');
    if (colorWhite && colorBlack) return { whiteName: colorWhite, blackName: colorBlack };

    const nameEls = Array.from(document.querySelectorAll(
      '[data-test-element="user-tagline-username"], .user-username-component, .cc-user-username-white .cc-user-username-component, .cc-user-username-black .cc-user-username-component'
    )).map((n) => n.textContent.trim()).filter(Boolean);

    if (colorWhite || colorBlack) {
      const other = nameEls.find((n) => n !== colorWhite && n !== colorBlack);
      if (colorWhite) { whiteName = colorWhite; if (other) blackName = other; }
      if (colorBlack) { blackName = colorBlack; if (other) whiteName = other; }
      return { whiteName, blackName };
    }
    if (nameEls.length >= 2) {
      const orientation = getOrientation();
      const top = nameEls[0];
      const bottom = nameEls[nameEls.length - 1];
      if (orientation === 'white') {
        blackName = top;
        whiteName = bottom;
      } else {
        whiteName = top;
        blackName = bottom;
      }
    }
    return { whiteName, blackName };
  }

  function normalizeFigurine(value) {
    if (!value) return '';
    const v = String(value).trim();
    const unicodeMap = {
      '\u2654': 'K', '\u2655': 'Q', '\u2656': 'R', '\u2657': 'B', '\u2658': 'N',
      '\u2659': '',
      '\u265A': 'K', '\u265B': 'Q', '\u265C': 'R', '\u265D': 'B', '\u265E': 'N',
      '\u265F': '',
    };
    if (unicodeMap[v] !== undefined) return unicodeMap[v];
    if (/^[KQRBNkqrbn]$/.test(v)) return v.toUpperCase();
    const lower = v.toLowerCase();
    if (lower === 'king') return 'K';
    if (lower === 'queen') return 'Q';
    if (lower === 'rook') return 'R';
    if (lower === 'bishop') return 'B';
    if (lower === 'knight') return 'N';
    return '';
  }

  function extractSanFromNode(node) {
    if (!node) return '';
    const target = node.querySelector('.node-highlight-content') || node;

    // Prefer explicit attributes when Chess.com exposes them.
    for (const attr of ['data-san', 'data-latin', 'data-move', 'data-notation']) {
      const v = target.getAttribute && target.getAttribute(attr);
      if (v && v.trim()) return normalizeSanText(v);
    }
    const uci = target.getAttribute && (target.getAttribute('data-uci') || target.getAttribute('data-move-uci'));
    if (uci) return uci.trim();

    // Find the figurine piece letter. Chess.com often renders it as an icon,
    // so textContent alone gives e.g. "xe4" instead of "Nxe4".
    let piece = normalizeFigurine(target.getAttribute && target.getAttribute('data-figurine'));
    if (!piece && target.querySelector) {
      const fig = target.querySelector('[data-figurine]');
      if (fig) piece = normalizeFigurine(fig.getAttribute('data-figurine'));
    }
    if (!piece && target.querySelector) {
      const icon = target.querySelector('[class*="icon-font-chess"]');
      if (icon) {
        const cls = String(icon.className || '');
        for (const [name, letter] of [['king','K'],['queen','Q'],['rook','R'],['bishop','B'],['knight','N']]) {
          if (cls.toLowerCase().includes(name)) { piece = letter; break; }
        }
      }
    }

    const clone = target.cloneNode ? target.cloneNode(true) : target;
    if (clone.querySelectorAll) {
      clone.querySelectorAll('.move-time, .icon-font-chess, [class*="timestamp"], [class*="classification"], .move-number').forEach((el) => el.remove());
    }
    let raw = (clone.textContent || '').replace(/\s+/g, '').trim();
    let san = normalizeSanText(raw);
    if (piece && san && !/^[KQRBN]/.test(san) && !/^O-O/.test(san)) {
      san = piece + san;
    }
    return san;
  }

  function normalizeSanText(text) {
    let san = String(text || '').replace(/\s+/g, '').trim();
    san = san.replace(/^\d+\.{1,3}/, '');
    san = san.replace(/[!?]+$/, '');
    san = san.replace(/0-0-0/g, 'O-O-O').replace(/0-0/g, 'O-O');
    return san;
  }

  function readMoves() {
    const selectors = [
      'wc-simple-move-list .node.main-line-ply',
      'wc-simple-move-list .node',
      'wc-move-list .node',
      'vertical-move-list .node',
      '.move-list .node',
      '.node-highlight-content',
      '[data-ply]',
    ];
    let plyNodes = [];
    for (const sel of selectors) {
      const found = deepQueryAll(document, sel);
      if (found.length) { plyNodes = found; break; }
    }

    const moves = [];
    const seen = new Set();

    for (const el of plyNodes) {
      try { if (el.closest && el.closest('.variation')) continue; } catch {}
      // Skip wrapper rows that only contain child ply nodes.
      try {
        if (el.querySelector && el.querySelector('.node') && !el.hasAttribute('data-ply')) continue;
      } catch {}
      if (el.classList && el.classList.contains('move-number')) continue;

      let ply = null;
      const dp = el.getAttribute && (el.getAttribute('data-ply') || el.getAttribute('data-node-ply'));
      if (dp && /^\d+$/.test(dp)) ply = parseInt(dp, 10);

      const san = extractSanFromNode(el);
      if (!san || /^\d+$/.test(san)) continue;
      if (/^(1-0|0-1|1\/2-1\/2|\*)$/.test(san)) continue;

      const key = ply ? `${ply}:${san}` : `${moves.length}:${san}`;
      if (seen.has(key)) continue;
      seen.add(key);
      moves.push({ san, ply });
    }

    if (moves.length === 0) {
      const lists = deepQueryAll(document, 'wc-simple-move-list, .move-list, vertical-move-list');
      for (const list of lists) {
        const text = (list.innerText || list.textContent || '').trim();
        const tokens = text.split(/\s+/).filter(Boolean);
        for (const raw of tokens) {
          const t = normalizeSanText(raw);
          if (!t || /^\d+$/.test(t)) continue;
          if (/^(1-0|0-1|1\/2-1\/2|\*)$/.test(t)) continue;
          moves.push({ san: t, ply: null });
        }
        if (moves.length) break;
      }
    }

    for (let i = 0; i < moves.length; i++) {
      if (!moves[i].ply) moves[i].ply = i + 1;
    }
    return moves;
  }

  function formatMoveRows(moves) {
    const rows = [];
    for (let i = 0; i < moves.length; i += 2) {
      const moveNo = Math.floor(i / 2) + 1;
      const white = moves[i] ? moves[i].san : '';
      const black = moves[i + 1] ? moves[i + 1].san : '';
      rows.push({ moveNo, white, black, whitePly: i + 1, blackPly: i + 2 });
    }
    return rows;
  }

  function deepQueryAll(root, selector, out = []) {
    if (!root || !root.querySelectorAll) return out;
    try { root.querySelectorAll(selector).forEach((el) => out.push(el)); } catch {}
    // The board element itself holds pieces in ITS shadow root.
    if (root.shadowRoot) deepQueryAll(root.shadowRoot, selector, out);
    const all = root.querySelectorAll ? root.querySelectorAll('*') : [];
    for (const el of all) {
      if (el && el.shadowRoot) deepQueryAll(el.shadowRoot, selector, out);
    }
    return out;
  }

  function findBoard() {
    const direct = document.querySelector('wc-chess-board, chess-board, #board-play-computer, .board');
    if (direct) return direct;
    // shadow DOM search
    const all = document.querySelectorAll('*');
    for (const el of all) {
      if (el.shadowRoot) {
        const found = el.shadowRoot.querySelector('wc-chess-board, chess-board, .board');
        if (found) return found;
      }
    }
    return null;
  }

  function readBoard() {
    const board = findBoard();
    if (!board) return { ok: false, error: 'No chess board found on this page.' };
    const orientation = getOrientation();
    const pieces = [];
    const seen = new Set();

    const pieceEls = deepQueryAll(board, '.piece');
    // Also try direct children if deepQueryAll missed (board itself)
    if (pieceEls.length === 0) {
      board.querySelectorAll('.piece').forEach((el) => pieceEls.push(el));
    }

    const addPiece = (color, type, file, rank) => {
      if (!(file >= 1 && file <= 8 && rank >= 1 && rank <= 8)) return;
      const key = `${file}${rank}`;
      if (seen.has(key)) return;
      seen.add(key);
      pieces.push({ color, type, file, rank });
    };
    pieceEls.forEach((el) => {
      const classes = Array.from(el.classList || []);
      const pieceClass = classes.find((c) => /^[wb][prnbqk]$/.test(c));
      if (!pieceClass) return;
      const squareClass = classes.find((c) => /^square-\d\d$/.test(c));
      if (squareClass) {
        addPiece(pieceClass[0], pieceClass[1],
          parseInt(squareClass[7], 10), parseInt(squareClass[8], 10));
        return;
      }
      const ds = el.getAttribute && el.getAttribute('data-square');
      if (ds && /^[a-h][1-8]$/.test(ds)) {
        addPiece(pieceClass[0], pieceClass[1], ds.charCodeAt(0) - 96, parseInt(ds[1], 10));
        return;
      }
      // Square from CSS transform: translate(file*100%, rank*100%)
      const style = (el.getAttribute && el.getAttribute('style')) || '';
      const m = style.match(/translate\((-?\d+(?:\.\d+)?)%\s*,\s*(-?\d+(?:\.\d+)?)%\)/);
      if (m) {
        const fx = Math.round(parseFloat(m[1]) / 100);
        const fy = Math.round(parseFloat(m[2]) / 100);
        const flipped = orientation === 'black';
        addPiece(pieceClass[0], pieceClass[1],
          flipped ? 8 - fx : fx + 1,
          flipped ? fy + 1 : 8 - fy);
      }
    });

    // Fallback: pieces anywhere on the page (board wrappers vary)
    if (pieces.length === 0) {
      const everywhere = deepQueryAll(document, '.piece');
      everywhere.forEach((el) => {
        const classes = Array.from(el.classList || []);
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
    }

    // Fallback: data attributes
    if (pieces.length === 0) {
      const dataEls = deepQueryAll(board, '[data-piece][data-square]');
      dataEls.forEach((el) => {
        const p = (el.getAttribute('data-piece') || '').toLowerCase();
        const sq = el.getAttribute('data-square') || '';
        if (!/^[wb][prnbqk]$/.test(p)) return;
        let file, rank;
        if (/^[a-h][1-8]$/.test(sq)) { file = sq.charCodeAt(0) - 96; rank = parseInt(sq[1], 10); }
        else if (/^\d\d$/.test(sq)) { file = parseInt(sq[0], 10); rank = parseInt(sq[1], 10); }
        else return;
        const key = `${file}${rank}`;
        if (seen.has(key)) return;
        seen.add(key);
        pieces.push({ color: p[0], type: p[1], file, rank });
      });
    }

    const names = getPlayerNames();
    return { ok: true, orientation, pieces, pieceCount: pieces.length, whiteName: names.whiteName, blackName: names.blackName, url: location.href, ts: Date.now() };
  }

  let cachedPageFen = null;
  let cachedPageFenAt = 0;

  function requestPageFen() {
    try {
      const id = 'fen_' + Math.random().toString(36).slice(2);
      const handler = (e) => {
        if (e.data && e.data.type === 'CHESS_EXT_FEN' && e.data.id === id) {
          window.removeEventListener('message', handler);
          if (e.data.fen && typeof e.data.fen === 'string') {
            cachedPageFen = e.data.fen;
            cachedPageFenAt = Date.now();
          }
        }
      };
      window.addEventListener('message', handler);
      const s = document.createElement('script');
      s.textContent = `(function(){
        try {
          let fen = null;
          const b = document.querySelector('wc-chess-board') || document.querySelector('chess-board');
          const tryFns = (obj, names) => {
            if (!obj) return null;
            for (const n of names) {
              try {
                const v = obj[n];
                if (typeof v === 'function') {
                  const r = v.call(obj);
                  if (typeof r === 'string' && r.includes('/')) return r;
                } else if (typeof v === 'string' && v.includes('/')) {
                  return v;
                }
              } catch {}
            }
            return null;
          };
          if (b) {
            fen = fen || tryFns(b.game, ['getFEN','fen','getFen','toFEN']);
            fen = fen || tryFns(b, ['getFEN','fen','getFen']);
            // some builds expose props
            try {
              if (!fen && b.game && b.game.position && typeof b.game.position.fen === 'function') {
                const r = b.game.position.fen();
                if (typeof r === 'string' && r.includes('/')) fen = r;
              }
            } catch {}
          }
          if (!fen && window.game) fen = tryFns(window.game, ['getFEN','fen','getFen']);
          window.postMessage({type:'CHESS_EXT_FEN', id:${JSON.stringify(id)}, fen: fen || null}, '*');
        } catch(e) {
          window.postMessage({type:'CHESS_EXT_FEN', id:${JSON.stringify(id)}, fen: null}, '*');
        }
      })();`;
      document.documentElement.appendChild(s);
      s.remove();
      setTimeout(() => window.removeEventListener('message', handler), 800);
    } catch {}
  }

  function buildFen() {
    const board = readBoard();
    if (board.ok && board.pieces && board.pieces.length > 0) {
      const grid = Array.from({ length: 8 }, () => Array(8).fill(null));
      for (const p of board.pieces) {
        const r = p.rank - 1;
        const f = p.file - 1;
        if (r >= 0 && r < 8 && f >= 0 && f < 8) grid[7 - r][f] = p;
      }
      let placement = '';
      for (let r = 0; r < 8; r++) {
        let empty = 0;
        for (let f = 0; f < 8; f++) {
          const p = grid[r][f];
          if (!p) { empty++; continue; }
          if (empty) { placement += String(empty); empty = 0; }
          const map = { k: 'k', q: 'q', r: 'r', b: 'b', n: 'n', p: 'p' };
          let ch = map[p.type] || 'p';
          placement += p.color === 'w' ? ch.toUpperCase() : ch;
        }
        if (empty) placement += String(empty);
        if (r < 7) placement += '/';
      }
      const moves = readMoves();
      const turn = (moves.length % 2 === 0) ? 'w' : 'b';
      const castling = guessCastling(board.pieces);
      return `${placement} ${turn} ${castling} - 0 ${Math.floor(moves.length / 2) + 1}`;
    }

    // Fallback: page-provided FEN
    if (cachedPageFen && (Date.now() - cachedPageFenAt) < 5000) return cachedPageFen;
    return null;
  }

  function guessCastling(pieces) {
    const has = (color, type, file, rank) => pieces.some(p => p.color === color && p.type === type && p.file === file && p.rank === rank);
    let s = '';
    if (has('w','k',5,1) && has('w','r',8,1)) s += 'K';
    if (has('w','k',5,1) && has('w','r',1,1)) s += 'Q';
    if (has('b','k',5,8) && has('b','r',8,8)) s += 'k';
    if (has('b','k',5,8) && has('b','r',1,8)) s += 'q';
    return s || '-';
  }

  function lastMoveInfo(moves, names) {
    if (!moves.length) return 'Game suru hoyni / kono move nei';
    const last = moves[moves.length - 1];
    const isWhiteMove = last.ply % 2 === 1;
    const sideLabel = isWhiteMove ? (names.whiteName || 'White') : (names.blackName || 'Black');
    const generic = (sideLabel === 'White' || sideLabel === 'Black');
    const who = generic ? (isWhiteMove ? 'White' : 'Black') : sideLabel;
    return `Last: ${who} - ${pieceIconSan(last.san, isWhiteMove)} ${last.san}`;
  }

  function escapeHtml(s) {
    return String(s)
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;')
      .replace(/'/g, '&#39;');
  }

  // Piece icons: white = outline, black = filled (same as Python UI).
  const PIECE_ICONS = {
    K: ['♔', '♚'], Q: ['♕', '♛'], R: ['♖', '♜'],
    B: ['♗', '♝'], N: ['♘', '♞'], P: ['♙', '♟'],
  };
  function pieceIconSan(san, isWhite) {
    const t = String(san || '');
    let piece = 'P';
    if (/^(O-O|0-0)/.test(t)) piece = 'K';
    else if (/^[KQRBN]/.test(t)) piece = t[0];
    return PIECE_ICONS[piece][isWhite ? 0 : 1];
  }
  function pieceIconUci(uci, fen) {
    // Piece standing on the UCI from-square in the given FEN.
    try {
      const m = String(uci || '').match(/^([a-h])([1-8])/);
      if (!m || !fen) return '♙';
      const file = m[1].charCodeAt(0) - 97;
      const rank = 8 - Number(m[2]);
      const rows = String(fen).split(' ')[0].split('/');
      let col = 0;
      for (const ch of rows[rank] || '') {
        if (/[1-8]/.test(ch)) { col += Number(ch); continue; }
        if (col === file) {
          const isWhite = ch === ch.toUpperCase();
          return PIECE_ICONS[ch.toUpperCase()][isWhite ? 0 : 1];
        }
        col += 1;
      }
    } catch {}
    return '♙';
  }
  // Win probability from White-perspective centipawns (Lichess sigmoid).
  // Mate scores are 100/0; no eval yet returns null (-> grey 50/50).
  function winProbability(whiteCp, evalText) {
    const t = String(evalText || '').trim();
    if (/^-?M\d+$/.test(t)) return t.startsWith('-') ? 0 : 100;
    if (typeof whiteCp !== 'number' || !isFinite(whiteCp)) return null;
    const cp = Math.max(-1500, Math.min(1500, whiteCp));
    return 50 + 50 * (2 / (1 + Math.exp(-0.00368208 * cp)) - 1);
  }
  // Horizontal bar: left = তুমি, right = প্রতিপক্ষ. Segment colours follow
  // the actual piece colours (cream = White side, black = Black side).
  function winProbBarHtml(whiteCp, evalText, userWhite) {
    const wp = winProbability(whiteCp, evalText);
    const userPct = wp == null ? 50 : Math.round(userWhite ? wp : 100 - wp);
    const oppPct = 100 - userPct;
    const userCls = userWhite ? 'seg-white' : 'seg-black';
    const oppCls = userWhite ? 'seg-black' : 'seg-white';
    const grey = wp == null ? ' winprob-grey' : '';
    return `<div class="winprob${grey}">` +
      `<div class="winprob-labels"><span class="wp-user">তুমি ${userPct}%</span>` +
      `<span class="wp-title">জেতার সম্ভাবনা</span>` +
      `<span class="wp-opp">প্রতিপক্ষ ${oppPct}%</span></div>` +
      `<div class="winprob-track"><div class="winprob-seg ${userCls}" style="width:${userPct}%"></div>` +
      `<div class="winprob-seg ${oppCls}" style="width:${oppPct}%"></div></div></div>`;
  }
  // Coach card bar is persistent DOM (not innerHTML) so the width
  // transition animates smoothly between moves.
  function updateCoachWinProb(whiteCp, evalText, userWhite) {
    const ui = getUI();
    if (!ui) return;
    const wrap = ui.getElementById('coachWinProb');
    if (!wrap) return;
    const wp = winProbability(whiteCp, evalText);
    const userPct = wp == null ? 50 : Math.round(userWhite ? wp : 100 - wp);
    const oppPct = 100 - userPct;
    wrap.classList.toggle('winprob-grey', wp == null);
    const userSeg = ui.getElementById('coachWpUserSeg');
    const oppSeg = ui.getElementById('coachWpOppSeg');
    if (userSeg) {
      userSeg.style.width = userPct + '%';
      userSeg.className = 'winprob-seg ' + (userWhite ? 'seg-white' : 'seg-black');
    }
    if (oppSeg) {
      oppSeg.style.width = oppPct + '%';
      oppSeg.className = 'winprob-seg ' + (userWhite ? 'seg-black' : 'seg-white');
    }
    const ul = ui.getElementById('coachWpUserLabel');
    const ol = ui.getElementById('coachWpOppLabel');
    if (ul) ul.textContent = `তুমি ${userPct}%`;
    if (ol) ol.textContent = `প্রতিপক্ষ ${oppPct}%`;
  }
  function gameOverBannerHtml(resultText) {
    const low = String(resultText || '').toLowerCase();
    let headline = '🏁 খেলা শেষ';
    if (/you (won|win)/.test(low)) headline = '🏆 আপনি জিতে গেছেন!';
    else if (/you (lost|lose)/.test(low)) headline = 'আপনি হেরে গেছেন';
    else if (/draw|stalemate/.test(low)) headline = '🤝 ড্র হয়েছে';
    return `<div class="gameover"><div class="gameover-title">${headline}</div>` +
      `<div class="small">${escapeHtml(resultText)}</div>` +
      `<button class="review-btn" data-open-review="1">Review + Puzzle ↗</button></div>`;
  }

  // ---------- Learning Mode coach card ----------
  const QUALITY_META = {
    Brilliant:  { icon: '💎', color: '#3aa7c9', verdict: 'Brilliant!' },
    Great:      { icon: '!',  color: '#4a90d9', verdict: 'Great move!' },
    Best:       { icon: '★',  color: '#7ac74f', verdict: 'Best move!' },
    Excellent:  { icon: '👍', color: '#8bc34a', verdict: 'Excellent!' },
    Good:       { icon: '✓',  color: '#7fa650', verdict: 'Good move' },
    Book:       { icon: '📖', color: '#b08968', verdict: 'Book move' },
    Inaccuracy: { icon: '?!', color: '#e3aa1e', verdict: 'Inaccuracy' },
    Mistake:    { icon: '?',  color: '#e07a2f', verdict: 'Mistake!' },
    Miss:       { icon: '✕',  color: '#e5484d', verdict: 'Miss!' },
    Blunder:    { icon: '??', color: '#d94a4a', verdict: 'Blunder!' },
  };
  const GOOD_QUALITIES = ['Brilliant', 'Great', 'Best', 'Excellent', 'Good', 'Book'];

  function saveLearningPref(on) {
    try {
      if (typeof chrome !== 'undefined' && chrome.storage && chrome.storage.local) {
        chrome.storage.local.set({ chessLearningMode: !!on });
        return;
      }
    } catch {}
    try { localStorage.setItem('chessLearningMode', on ? '1' : '0'); } catch {}
  }
  function loadLearningPref(cb) {
    try {
      if (typeof chrome !== 'undefined' && chrome.storage && chrome.storage.local) {
        chrome.storage.local.get('chessLearningMode', (r) => {
          cb(!!(r && r.chessLearningMode));
        });
        return;
      }
    } catch {}
    try { cb(localStorage.getItem('chessLearningMode') === '1'); } catch { cb(false); }
  }

  function setLearningMode(on, opts = {}) {
    STATE.learning.on = !!on;
    const ui = getUI();
    if (ui) {
      const panel = ui.querySelector('.panel');
      if (panel) panel.classList.toggle('learning', STATE.learning.on);
      const btn = ui.getElementById('learningBtn');
      if (btn) btn.classList.toggle('active', STATE.learning.on);
    }
    if (!opts.skipSave) saveLearningPref(STATE.learning.on);
    if (STATE.learning.on) {
      renderCoach();
      analyzeCurrentPosition(true).catch(() => {});
    } else {
      STATE.learning.hintStage = 0;
      clearBoardArrow();
    }
  }

  function squareCenter(sq, orientation) {
    const file = sq.charCodeAt(0) - 97;
    const rank = Number(sq[1]);
    let x = file, y = 8 - rank;
    if (orientation === 'black') { x = 7 - x; y = 7 - y; }
    return [(x + 0.5) * 100, (y + 0.5) * 100];
  }

  function positionBoardArrow() {
    const el = document.getElementById('chess-learning-arrow');
    if (!el || !STATE.learning.arrow) return;
    const board = findBoard();
    if (!board) return;
    const r = board.getBoundingClientRect();
    const key = [r.left, r.top, r.width, r.height].join('|');
    if (key === STATE.learning.arrowRectKey) return;
    STATE.learning.arrowRectKey = key;
    el.style.left = r.left + 'px';
    el.style.top = r.top + 'px';
    el.style.width = r.width + 'px';
    el.style.height = r.height + 'px';
  }

  // Arrow repositioning is rAF-throttled: page mutations (clock etc.)
  // must not churn layout on every tick.
  function scheduleArrowPosition() {
    if (!STATE.learning.arrow || STATE.learning.arrowRaf) return;
    STATE.learning.arrowRaf = requestAnimationFrame(() => {
      STATE.learning.arrowRaf = 0;
      positionBoardArrow();
    });
  }

  function drawBoardArrow(uci, color = '#7ac74f', dashed = false) {
    const m = String(uci || '').match(/^([a-h][1-8])([a-h][1-8])/);
    if (!m) { clearBoardArrow(); return; }
    STATE.learning.arrow = { uci, color, dashed };
    let el = document.getElementById('chess-learning-arrow');
    if (!el) {
      el = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
      el.id = 'chess-learning-arrow';
      el.setAttribute('viewBox', '0 0 800 800');
      el.style.cssText = 'position:fixed;pointer-events:none;z-index:2147483646;';
      document.documentElement.appendChild(el);
    }
    el.setAttribute('data-from', m[1]);
    el.setAttribute('data-to', m[2]);
    el.setAttribute('data-dashed', dashed ? '1' : '0');
    const orient = getOrientation();
    const [x1, y1] = squareCenter(m[1], orient);
    const [x2, y2] = squareCenter(m[2], orient);
    const ang = Math.atan2(y2 - y1, x2 - x1);
    const hx = x2 - Math.cos(ang) * 42, hy = y2 - Math.sin(ang) * 42;
    el.innerHTML =
      `<defs><marker id="cla-ah" markerWidth="4" markerHeight="4" refX="2" refY="2" orient="auto">` +
      `<path d="M0,0 L4,2 L0,4 z" fill="${color}"/></marker></defs>` +
      `<line x1="${x1}" y1="${y1}" x2="${hx}" y2="${hy}" stroke="${color}" ` +
      `stroke-width="26" stroke-linecap="round" opacity="0.9" ` +
      `${dashed ? 'stroke-dasharray="42 30"' : ''} marker-end="url(#cla-ah)"/>`;
    positionBoardArrow();
  }

  function clearBoardArrow() {
    STATE.learning.arrow = null;
    STATE.learning.arrowRectKey = '';
    const el = document.getElementById('chess-learning-arrow');
    if (el) el.remove();
  }

  // Python restarted (off -> on) used to break everything: the overlay
  // kept showing stale verdicts from the dead process, and the push
  // dedupe could skip re-sending the current game to the fresh Python,
  // which then had no state to analyze. On disconnect, drop every
  // cached verdict/arrow; on reconnect, force a full state re-push.
  function clearStalePythonData() {
    STATE.learning.data = null;
    STATE.learning.analysisCache = null;
    STATE.learning.analysisFetchPly = -1;
    STATE.learning.lastAnalysisFetchAt = 0;
    STATE.learning.renderKey = '';
    STATE.learning.listKey = '';
    STATE.learning.verdictKey = '';
    STATE.learning.pendingSince = 0;
    STATE.learning.pendingForPly = -1;
    STATE.learning.lastWatchdogPushAt = 0;
    STATE.learning.watchdogPushCount = 0;
    STATE.learning.retrying = false;
    STATE.learning.hintStage = 0;
    STATE.lastAnalysis = null;
    STATE.lastQuality = null;
    try { pythonFenCache = { fen: '', ply: -1, at: 0 }; } catch {}
    clearBoardArrow();
  }

  function markPythonDisconnected(reason) {
    const wasConnected = STATE.pythonConnected;
    STATE.pythonConnected = false;
    if (reason) STATE.pythonLastError = String(reason);
    if (!STATE.pythonEverConnected) return; // never up yet: plain pending
    if (!wasConnected && STATE.pythonReconnecting) return; // already handled
    STATE.pythonReconnecting = true;
    clearStalePythonData();
    setPythonStatus('Python reconnect হচ্ছে…', false);
    if (STATE.learning.on) renderCoach();
  }

  function forcePushCurrentState(bypassThrottle = false) {
    const now = Date.now();
    if (!bypassThrottle && now - STATE._lastForcePushAt < 1500) return;
    STATE._lastForcePushAt = now;
    STATE._lastPushKey = '';
    STATE._lastPushAt = 0;
    const moves = readMoves();
    let fen = '';
    try { fen = buildFen() || STATE.lastFen || ''; } catch { fen = STATE.lastFen || ''; }
    pushStateToPython(fen, moves, moves.length, { force: true }).catch(() => {});
  }

  function markPythonConnected() {
    const reconnected = STATE.pythonReconnecting;
    STATE.pythonConnected = true;
    STATE.pythonEverConnected = true;
    STATE.pythonReconnecting = false;
    STATE.pythonLastError = '';
    STATE.pythonLastPushAt = Date.now();
    setPythonStatus('Python: connected', true);
    if (reconnected) {
      // Fresh Python process has no game state: re-push everything
      // (FEN + moves + orientation + gameResult), bypassing dedupe.
      STATE._analysisMismatchAt = 0;
      forcePushCurrentState(true);
      if (STATE.learning.on) {
        renderCoach(); // pending হিসাব হচ্ছে until fresh classifiedPly
        scheduleLearningRetry();
      }
    }
  }

  // Colored paired move list on top of the coach card: user column vs
  // opponent column, chip color = move quality, so it is obvious at a
  // glance which mistakes are whose.
  function renderCoachMoveList(L) {
    const ui = getUI();
    if (!ui) return;
    const listEl = ui.getElementById('coachMoveList');
    if (!listEl) return;
    const userWhite = (L.userSide ||
      (getOrientation() === 'black' ? 'B' : 'W')) !== 'B';
    let moves = Array.isArray(L.moves)
      ? L.moves.filter((m) => m && m.san)
      : [];
    if (!moves.length) {
      // Fallback: SAN list from the page, quality unknown (grey dots).
      moves = readMoves().map((m, i) => ({
        ply: i + 1, moveNo: Math.floor(i / 2) + 1, san: m.san,
        side: (i % 2 === 0) === userWhite ? 'user' : 'opponent',
        quality: '',
      }));
    }
    const key = (userWhite ? 'W' : 'B') + '|' + moves.map((m) =>
      `${m.ply || ''}:${m.side}:${m.san}:${m.quality || ''}`).join(',');
    if (key === STATE.learning.listKey) return;
    STATE.learning.listKey = key;
    if (!moves.length) {
      listEl.innerHTML = '<div class="coach-list-empty">চাল শুরু হলেই এখানে রঙিন list আসবে</div>';
      return;
    }
    const latestPly = Math.max(...moves.map((m) => m.ply || 0));
    const rows = new Map();
    moves.forEach((m, i) => {
      const moveNo = m.moveNo || Math.floor(i / 2) + 1;
      if (!rows.has(moveNo)) rows.set(moveNo, {});
      rows.get(moveNo)[m.side === 'opponent' ? 'opponent' : 'user'] = m;
    });
    const chip = (m, side) => {
      if (!m) return '<span class="coach-chip empty"></span>';
      const q = QUALITY_META[m.quality] ? m.quality : 'Unknown';
      const moverWhite = side === 'user' ? userWhite : !userWhite;
      const latest = (m.ply || 0) === latestPly && latestPly > 0;
      const qMark = q === 'Unknown' ? '…' : QUALITY_META[q].icon;
      return `<span class="coach-chip chip-${side} q-${q.toLowerCase()}` +
        `${latest ? ' latest' : ''}" title="${escapeHtml(q === 'Unknown' ? 'হিসাব হচ্ছে' : q)}">` +
        `<span class="chip-dot"></span>` +
        `${pieceIconSan(m.san, moverWhite)} ${escapeHtml(m.san)}` +
        `<span class="chip-q">${qMark}</span></span>`;
    };
    listEl.innerHTML = [...rows.keys()].sort((a, b) => a - b).map((n) => {
      const r = rows.get(n);
      return `<div class="coach-list-row"><span class="coach-list-no">${n}.</span>` +
        chip(r.user, 'user') + chip(r.opponent, 'opponent') + '</div>';
    }).join('');
    listEl.scrollTop = listEl.scrollHeight;
  }

  // A quality is only trusted when Python actually classified that
  // exact ply. Pending/stale data must never read as Blunder/সুযোগ.
  function learningClassifiedPly(L, data) {
    if (typeof L.classifiedPly === 'number') return L.classifiedPly;
    if (Array.isArray(L.moves)) {
      let best = 0;
      for (const m of L.moves) {
        if (m && QUALITY_META[m.quality] && (m.ply || 0) > best) best = m.ply || 0;
      }
      if (best) return best;
    }
    const last = L.lastMove || L.lastUserMove;
    if (last && QUALITY_META[last.quality]
        && typeof L.ply === 'number') return L.ply;
    return 0;
  }

  function renderCoach() {
    if (!STATE.learning.on) return;
    const ui = getUI();
    if (!ui) return;
    // Game over always wins over stale move feedback.
    const gameResult = STATE.gameResult || detectGameResult();
    if (gameResult) {
      if (STATE.learning.renderKey !== 'gameover|' + gameResult) {
        STATE.learning.renderKey = 'gameover|' + gameResult;
        renderCoachGameOver(gameResult);
      }
      return;
    }
    // Python lost/restarting: never show the dead process's verdict.
    if (STATE.pythonReconnecting) {
      if (STATE.learning.renderKey !== 'reconnecting') {
        STATE.learning.renderKey = 'reconnecting';
        const set0 = (id, txt) => { const el = ui.getElementById(id); if (el) el.textContent = txt; };
        const badge0 = ui.getElementById('coachBadge');
        const side0 = ui.getElementById('coachSideLabel');
        const main0 = ui.getElementById('coachMain');
        const verdict0 = ui.getElementById('coachVerdict');
        const better0 = ui.getElementById('coachBetter');
        if (side0) { side0.textContent = '🔄 Python reconnect'; side0.className = 'coach-side-label side-opp'; }
        if (main0) main0.className = 'side-opp';
        if (badge0) { badge0.textContent = '🔄'; badge0.style.background = '#5a4f47'; }
        if (verdict0) { verdict0.textContent = 'Python reconnect হচ্ছে…'; verdict0.style.color = '#b7a68c'; }
        set0('coachMove', 'Python আবার চালু হলেই হিসাব ফিরবে');
        set0('coachWhy', 'আগের হিসাব মুছে ফেলা হয়েছে — পুরোনো রায় দেখানো হবে না।');
        if (better0) better0.style.display = 'none';
        updateCoachWinProb(null, '', getOrientation() !== 'black');
        clearBoardArrow();
      }
      return;
    }
    const data = STATE.learning.data || {};
    const L = data.learning || {};
    const pageMoves = readMoves();
    const ply = pageMoves.length;
    const pageLast = ply ? pageMoves[ply - 1] : null;
    // New ply: hint resets, old arrow goes away (redrawn below if needed).
    if (ply !== STATE.learning.lastPly) {
      STATE.learning.lastPly = ply;
      STATE.learning.hintStage = 0;
      const hintEl = ui.getElementById('coachHint');
      if (hintEl) hintEl.style.display = 'none';
      clearBoardArrow();
    }
    // Backend sends learning.lastMove (user or opponent); older builds
    // only lastUserMove. No browser-engine quality fallback: that path
    // mislabelled mate swings as Blunder for both sides.
    let last = L.lastMove || L.lastUserMove || null;
    const userWhite = (L.userSide ||
      (getOrientation() === 'black' ? 'B' : 'W')) !== 'B';
    const lastIsWhite = ply % 2 === 1;
    // Side from ply parity, never from a possibly stale lastMove:
    // a lagging learning block still describes the previous move.
    const isOpponent = ply > 0 && lastIsWhite !== userWhite;
    const classifiedPly = learningClassifiedPly(L, data);
    let confirmed = !!(last && last.san && pageLast
      && last.san === pageLast.san
      && QUALITY_META[last.quality]
      && classifiedPly >= ply
      && (typeof L.ply !== 'number' || L.ply >= ply)
      // Restarted Python / previous game: ply mismatch = pending,
      // never a verdict (and never Blunder).
      && (typeof data.ply !== 'number' || data.ply === ply));
    // Fallback: current-position analysis often lands before the
    // learning classification. Its top-level quality is Python's
    // confirmed quality for the last move at exactly data.ply, so an
    // exact ply match (page SAN at that ply) is safe to show while
    // the richer learning block catches up.
    if (!confirmed && ply > 0 && pageLast
        && data.ply === ply && QUALITY_META[data.quality]) {
      last = { san: pageLast.san, quality: data.quality,
        side: isOpponent ? 'opponent' : 'user',
        explanation: '', bestMove: '', bestUci: '', fallback: true };
      confirmed = true;
    }
    // Win-probability bar: only from analysis of the CURRENT ply,
    // otherwise grey 50/50 (never a stale position's chances).
    if (typeof data.ply === 'number' && data.ply === ply) {
      updateCoachWinProb(data.whiteCp, data.evalText, userWhite);
    } else {
      updateCoachWinProb(null, '', userWhite);
    }
    const pending = ply > 0 && !confirmed;
    // Classification (list colours/streak) may still lag behind a
    // fallback verdict: keep polling + watchdog until it catches up.
    const classificationPending = ply > 0 && classifiedPly < ply;
    if (classificationPending) {
      if (STATE.learning.pendingForPly !== ply) {
        STATE.learning.pendingForPly = ply;
        STATE.learning.pendingSince = Date.now();
        STATE.learning.lastWatchdogPushAt = 0;
        STATE.learning.watchdogPushCount = 0;
        STATE.learning.retrying = false;
      }
      scheduleLearningRetry();
    } else if (STATE.learning.pendingForPly !== -1) {
      STATE.learning.pendingForPly = -1;
      STATE.learning.pendingSince = 0;
      STATE.learning.retrying = false;
    }

    // Skip re-render when nothing visible changed.
    const movesSig = Array.isArray(L.moves)
      ? L.moves.map((m) => `${m.ply}:${m.quality || ''}`).join(',')
      : '';
    const renderKey = [ply, L.streak, L.mistakes, L.opponentMistakes,
      last && last.san, last && last.quality, last && last.side,
      confirmed ? 'ok' : 'pending', STATE.learning.hintStage,
      STATE.learning.retrying ? 'retrying' : '',
      last && last.fallback ? 'fallback' : '', movesSig].join('|');
    if (renderKey === STATE.learning.renderKey) return;
    STATE.learning.renderKey = renderKey;

    const set = (id, txt) => { const el = ui.getElementById(id); if (el) el.textContent = txt; };
    set('coachStreak', String(L.streak != null ? L.streak : 0));
    set('coachMistakes', String(L.mistakes != null ? L.mistakes : 0));
    set('coachOppMistakes', String(L.opponentMistakes != null ? L.opponentMistakes : 0));
    renderCoachMoveList(L);

    const badge = ui.getElementById('coachBadge');
    const better = ui.getElementById('coachBetter');
    const sideLabel = ui.getElementById('coachSideLabel');
    const main = ui.getElementById('coachMain');
    const verdictEl = ui.getElementById('coachVerdict');
    const moverWhite = isOpponent ? !userWhite : userWhite;

    if (ply === 0) {
      if (sideLabel) { sideLabel.textContent = '🟢 তোমার চাল'; sideLabel.className = 'coach-side-label side-user'; }
      if (main) main.className = 'side-user';
      if (badge) { badge.textContent = '💡'; badge.style.background = '#f5a623'; }
      if (verdictEl) { verdictEl.textContent = 'তোমার পালা — ভাবো'; verdictEl.style.color = ''; }
      set('coachMove', 'চাল দিলেই feedback পাবে');
      set('coachWhy', '');
      if (better) better.style.display = 'none';
      STATE.learning.verdictKey = 'waiting-0';
      return;
    }

    // Whose move: unmistakable label + card border colour by side.
    if (sideLabel) {
      sideLabel.textContent = isOpponent ? '🔵 প্রতিপক্ষের চাল' : '🟢 তোমার চাল';
      sideLabel.className = 'coach-side-label ' + (isOpponent ? 'side-opp' : 'side-user');
    }
    if (main) main.className = isOpponent ? 'side-opp' : 'side-user';
    set('coachMove', `${isOpponent ? 'প্রতিপক্ষের চাল' : 'তোমার চাল'}: ` +
      `${pieceIconSan(pageLast.san, moverWhite)} ${pageLast.san}`);

    if (pending) {
      if (badge) { badge.textContent = '⏳'; badge.style.background = '#5a4f47'; }
      if (verdictEl) {
        verdictEl.textContent = '⏳ হিসাব হচ্ছে…';
        verdictEl.style.color = '#b7a68c';
      }
      set('coachWhy', STATE.learning.retrying
        ? 'আবার চেষ্টা করছি… Engine হিসাব শেষ হলেই এই চালের রায় আসবে।'
        : 'Engine হিসাব শেষ হলেই এই চালের রায় আসবে।');
      if (better) better.style.display = 'none';
      if (STATE.learning.hintStage < 2) clearBoardArrow();
      STATE.learning.verdictKey = 'pending-' + ply;
      return;
    }

    const meta = QUALITY_META[last.quality];
    const oppMistake = isOpponent &&
      ['Mistake', 'Blunder', 'Miss'].includes(last.quality);
    if (badge) {
      badge.textContent = meta.icon;
      badge.style.background = isOpponent ? '#4a90d9' : meta.color;
      const key = ply + '|' + last.san + '|' + last.quality;
      if (key !== STATE.learning.verdictKey) {
        STATE.learning.verdictKey = key;
        badge.classList.remove('pop');
        void badge.offsetWidth;
        badge.classList.add('pop');
      }
    }
    if (verdictEl) {
      verdictEl.textContent = oppMistake ? 'সুযোগ! প্রতিপক্ষ ভুল করেছে!'
        : isOpponent ? 'প্রতিপক্ষের চাল — ' + meta.verdict
        : 'তোমার চাল — ' + meta.verdict;
      verdictEl.style.color = oppMistake ? '#ffb38a' : '';
    }
    let why = String(last.explanation || '');
    if (last.fallback && classificationPending) {
      why = STATE.learning.retrying
        ? 'আবার চেষ্টা করছি… বিস্তারিত ব্যাখ্যা আসছে।'
        : 'বিস্তারিত ব্যাখ্যা আসছে…';
    }
    if (GOOD_QUALITIES.includes(last.quality) && why.length > 110) {
      why = why.split(/(?<=[।.!])\s/)[0];
    }
    set('coachWhy', why);
    const showBetter = last.bestMove && last.bestMove !== last.san &&
      !GOOD_QUALITIES.includes(last.quality);
    if (better) {
      if (showBetter) {
        if (isOpponent) {
          better.innerHTML = `প্রতিপক্ষের ভালো চাল ছিল: <b>${pieceIconSan(last.bestMove, moverWhite)} ` +
            `${escapeHtml(last.bestMove)}</b>`;
        } else {
          better.innerHTML = `ভালো চাল ছিল: <b>${pieceIconSan(last.bestMove, userWhite)} ` +
            `${escapeHtml(last.bestMove)}</b> — board-এ সবুজ arrow দেখো`;
          if (STATE.learning.hintStage < 2 && last.bestUci) {
            drawBoardArrow(last.bestUci, '#7ac74f', false);
          }
        }
        better.style.display = 'block';
      } else {
        better.style.display = 'none';
      }
    }
  }

  function coachHint() {
    const ui = getUI();
    if (!ui) return;
    const data = STATE.learning.data || {};
    const L = data.learning || {};
    const hintEl = ui.getElementById('coachHint');
    // Hint is only for the user's own turn: on the opponent's turn the
    // current best move is the opponent's, and showing it would break
    // the one-side-only rule.
    const userSide = L.userSide || (getOrientation() === 'black' ? 'B' : 'W');
    const turnSide = data.turn || (((typeof data.ply === 'number' ? data.ply : readMoves().length) % 2 === 0) ? 'W' : 'B');
    if (turnSide !== userSide) {
      STATE.learning.hintStage = 0;
      if (hintEl) {
        hintEl.textContent = '💡 এখন প্রতিপক্ষের পালা — ও চাল দিলে তোমার Hint আসবে।';
        hintEl.style.display = 'block';
      }
      return;
    }
    STATE.learning.hintStage += 1;
    if (STATE.learning.hintStage === 1) {
      let text = L.hintText || '';
      if (!text && L.hintPiece) text = `${L.hintPiece} piece-টা নাড়ানোর কথা ভাবো।`;
      if (!text) text = 'মাঝখান দখল আর piece গুলো সক্রিয় করার চাল খোঁজো।';
      if (hintEl) { hintEl.textContent = '💡 ' + text; hintEl.style.display = 'block'; }
    } else {
      // Hint needs fresh data: if cached analysis is for an older ply,
      // force one fetch, then redraw the arrow.
      if ((data.ply || 0) < readMoves().length) {
        fetchPythonAnalysis(true).then((py) => {
          if (py) { STATE.learning.data = py; STATE.learning.renderKey = ''; }
          if (STATE.learning.hintStage >= 2) {
            STATE.learning.hintStage = 1;
            coachHint();
          }
        }).catch(() => {});
        if (hintEl) {
          hintEl.textContent = '💡 হিসাব হচ্ছে…';
          hintEl.style.display = 'block';
        }
        return;
      }
      const uci = data.bestUci || ''; // never fall back to a previous position's best move
      if (uci) {
        drawBoardArrow(uci, '#f5a623', true);
        if (hintEl) {
          hintEl.textContent = '💡 হলুদ dashed arrow-র চালটা ভেবে দেখো।';
          hintEl.style.display = 'block';
        }
      } else if (hintEl) {
        hintEl.textContent = '💡 এখনো analysis তৈরি হয়নি, একটু অপেক্ষা করো।';
        hintEl.style.display = 'block';
      }
    }
  }

  function renderCoachGameOver(resultText) {
    const ui = getUI();
    if (!ui) return;
    const box = ui.getElementById('coachGameOver');
    const main = ui.getElementById('coachMain');
    if (box) box.innerHTML = gameOverBannerHtml(resultText);
    if (main) main.style.display = 'none';
    clearBoardArrow();
  }


  function ensureUI() {
    let host = document.getElementById('chess-move-overlay-host');
    if (host) return host;

    host = document.createElement('div');
    host.id = 'chess-move-overlay-host';
    host.attachShadow({ mode: 'open' });

    const style = document.createElement('style');
    style.textContent = `
      :host { all: initial; }
      * { box-sizing: border-box; }
      .panel {
        position: fixed; top: 80px; right: 20px;
        width: 280px;
        background: #f2e7d3; color: #1c1712;
        border: 1px solid #e0d0b4; border-radius: 16px;
        box-shadow: 0 12px 32px rgba(23,19,16,0.35);
        font-family: "Segoe UI", -apple-system, BlinkMacSystemFont, Roboto, Arial, sans-serif;
        font-size: 12px; z-index: 2147483647; overflow: hidden; user-select: none;
      }
      .header {
        display: flex; align-items: center; gap: 6px;
        padding: 9px 10px 4px; cursor: move;
      }
      .header .titles { flex: 1; min-width: 0; }
      .header .title { font-size: 13px; font-weight: 800; white-space: nowrap; }
      .header .subtitle {
        font-family: Consolas, monospace; font-size: 8px; letter-spacing: 1px;
        color: #6d5c46; font-weight: 700; white-space: nowrap;
      }
      .live-pill {
        background: #171310; color: #f6ead6; border-radius: 10px;
        padding: 3px 8px; font-size: 10px; font-weight: 800; white-space: nowrap;
      }
      .live-pill .dot { color: #58d68a; }
      .live-pill.over .dot { color: #ff5a26; }
      .icon-btn {
        background: #171310; color: #f6ead6; border: none; border-radius: 7px;
        width: 22px; height: 22px; cursor: pointer; font-size: 12px;
        line-height: 22px; padding: 0; flex: none;
      }
      .icon-btn:hover { background: #2b231c; }
      .body { padding: 4px 10px 9px; }
      .status {
        color: #6d5c46; font-size: 11px; font-weight: 700; height: 18px;
        line-height: 18px; margin-bottom: 6px; white-space: nowrap;
        overflow: hidden; text-overflow: ellipsis;
      }
      .card { background: #171310; border-radius: 14px; padding: 9px 11px; margin-bottom: 7px; }
      .card-head {
        font-family: Consolas, monospace; font-size: 9px; letter-spacing: 2px;
        color: #b7a68c; font-weight: 700; margin-bottom: 4px;
      }
      .card-head .num { color: #ff5a26; }
      .analysis { color: #f6ead6; min-height: 112px; }
      .eval-row { display: flex; align-items: baseline; gap: 8px; }
      .eval-num {
        font-family: Consolas, monospace; font-size: 28px; font-weight: 800;
        color: #f6ead6; min-width: 92px;
      }
      .eval-text { color: #b7a68c; font-size: 11px; }
      .winprob { margin: 2px 0 9px; }
      .winprob-labels {
        display: flex; justify-content: space-between; align-items: baseline;
        font-size: 10.5px; font-weight: 900; color: #f6ead6; margin-bottom: 3px;
      }
      .winprob-labels .wp-title {
        font-size: 8.5px; letter-spacing: .6px; color: #8a7a63; font-weight: 800;
      }
      .winprob-labels .wp-user { color: #ffb38a; }
      .winprob-labels .wp-opp { color: #a8d0f5; }
      .winprob-track {
        display: flex; height: 10px; border-radius: 5px; overflow: hidden;
        border: 1px solid #3a2f24; background: #2b231c;
      }
      .winprob-seg { height: 100%; transition: width .6s ease; }
      .winprob-seg.seg-white { background: #f6ead6; }
      .winprob-seg.seg-black { background: #050403; }
      .winprob-grey .winprob-seg { background: #5a4f47 !important; }
      .winprob-grey .wp-user, .winprob-grey .wp-opp { color: #8a7a63; }
      .best-label {
        font-family: Consolas, monospace; font-size: 9px; letter-spacing: 2px;
        color: #b7a68c; font-weight: 700;
      }
      .best-row { display: flex; align-items: center; gap: 6px; height: 30px; }
      .best-icon { color: #f6ead6; font-size: 21px; }
      .best-move { color: #ff8a4c; font-size: 19px; font-weight: 800; }
      .best-note { color: #b7a68c; font-size: 10px; }
      .last-row { display: flex; align-items: center; gap: 6px; height: 20px; }
      .last-move { color: #f6ead6; font-size: 12px; flex: 1; white-space: nowrap;
        overflow: hidden; text-overflow: ellipsis; }
      .gameover { text-align: center; padding: 18px 4px; }
      .gameover-title { color: #ff8a4c; font-size: 19px; font-weight: 800; margin-bottom: 4px; }
      .moves { height: 132px; overflow-y: scroll; overflow-x: hidden; }
      .moves::-webkit-scrollbar { width: 12px; }
      .moves::-webkit-scrollbar-track { background: #2b231c; border-radius: 6px; }
      .moves::-webkit-scrollbar-thumb { background: #ff5a26; border-radius: 6px; }
      table { width: 100%; border-collapse: collapse; font-size: 12px; color: #f6ead6; }
      th, td { padding: 3px 5px; text-align: left; }
      th {
        position: sticky; top: 0; background: #171310; color: #b7a68c;
        font-family: Consolas, monospace; font-size: 9px; letter-spacing: 1px;
        border-bottom: 1px solid #3a2f24;
      }
      td.num { width: 32px; color: #b7a68c; }
      td { border-bottom: 1px solid #2b231c; }
      .ply { display: inline-block; padding: 1px 4px; border-radius: 4px; }
      .ply.last { background: #2b231c; color: #ff8a4c; font-weight: 800; }
      .empty { padding: 10px 8px; color: #b7a68c; font-size: 11px; text-align: center; }
      .row { display: flex; gap: 6px; align-items: center; margin-bottom: 6px; }
      button.action {
        flex: 1; background: #171310; color: #f6ead6; border: none;
        border-radius: 9px; font-size: 12px; font-weight: 800;
        padding: 8px 4px; cursor: pointer; white-space: nowrap;
      }
      button.action:hover { background: #2b231c; }
      button.action.accent { background: #ff5a26; color: #fff; }
      button.action.accent:hover { background: #ff6c3d; }
      .segmented { display: flex; gap: 4px; background: #171310; border-radius: 10px; padding: 3px; margin-bottom: 6px; }
      .segmented button {
        flex: 1; background: transparent; color: #b7a68c; border: none;
        border-radius: 8px; padding: 4px 0; font-size: 11px; font-weight: 700; cursor: pointer;
      }
      .segmented button.active { background: #ff5a26; color: #fff; font-weight: 800; }
      .quality {
        display: inline-block; padding: 1px 8px; border-radius: 8px;
        font-size: 9px; font-weight: 800; text-transform: uppercase;
      }
      .q-best { background: #2f9e63; color: #fff; }
      .q-good { background: #7fa650; color: #fff; }
      .q-inaccuracy { background: #e3aa1e; color: #2a1e00; }
      .q-mistake { background: #e07a2f; color: #fff; }
      .q-blunder { background: #d94a4a; color: #fff; }
      .q-brilliant { background: #3aa7c9; color: #fff; }
      .q-unknown { background: #5a4f47; color: #fff; }
      .footer {
        display: flex; gap: 10px; align-items: center;
        color: #6d5c46; font-size: 10px; font-weight: 700;
      }
      .review-btn {
        margin-top: 8px; width: 100%; background: #ff5a26; color: #fff;
        border: none; border-radius: 9px; padding: 8px 4px;
        font-size: 12px; font-weight: 800; cursor: pointer;
      }
      .review-btn:hover { background: #ff6c3d; }
      .review-link {
        background: none; border: none; padding: 0; cursor: pointer;
        color: #ff5a26; font-size: 10px; font-weight: 800;
      }
      .footer .count { margin-left: auto; }
      .small { color: #b7a68c; font-size: 10px; }
      .learn-btn {
        background: #171310; color: #f6ead6; border: none; border-radius: 7px;
        height: 22px; padding: 0 6px; cursor: pointer; font-size: 12px;
        line-height: 22px; flex: none; font-weight: 800;
      }
      .learn-btn:hover { background: #2b231c; }
      .learn-btn.active { background: #ff5a26; color: #fff; }
      .panel.learning .learn-hide { display: none !important; }
      #coachCard { display: none; }
      .panel.learning #coachCard { display: block; animation: coachIn .25s ease; }
      @keyframes coachIn { from { opacity: 0; transform: translateY(4px); } to { opacity: 1; transform: none; } }
      .coach-score {
        display: flex; justify-content: space-between; font-size: 11px;
        color: #b7a68c; font-weight: 700; margin-bottom: 10px;
      }
      .coach-score b { color: #ffb38a; }
      .coach-side-label {
        display: inline-block; font-size: 13px; font-weight: 900;
        border-radius: 999px; padding: 4px 12px; margin-bottom: 9px;
        border: 2px solid #7ac74f; color: #b8e986;
        background: rgba(122,199,79,.14);
      }
      .coach-side-label.side-opp {
        border-color: #4a90d9; color: #a8d0f5;
        background: rgba(74,144,217,.16);
      }
      #coachMain { }
      .coach-mini-btns { display: flex; gap: 6px; margin-top: 7px; }
      .coach-mini-btns button {
        flex: 1; border: 1px solid #3a2f24; border-radius: 8px;
        background: #241b12; color: #ffb38a; padding: 5px 2px;
        font-size: 10.5px; font-weight: 800; cursor: pointer; white-space: nowrap;
      }
      .coach-mini-btns button:hover { background: #2b231c; }
      .coach-list-wrap { margin-bottom: 10px; }
      .coach-list-head, .coach-list-row {
        display: grid; grid-template-columns: 24px 1fr 1fr; gap: 5px;
        align-items: center;
      }
      .coach-list-head {
        font-size: 12.5px; font-weight: 900; color: #a8d0f5;
        text-transform: uppercase; letter-spacing: .4px;
        padding: 0 26px 4px 0;
      }
      .coach-list-head .cl-user { color: #ffb38a; font-size: 13px; }
      .coach-list-head .cl-opp { color: #a8d0f5; }
      .coach-list-flex { display: flex; gap: 4px; align-items: stretch; }
      .coach-list {
        flex: 1; max-height: 92px; overflow-y: auto; overflow-x: hidden;
        scrollbar-width: thick; scrollbar-color: #ff5a26 #2b231c;
        padding-right: 2px;
      }
      .coach-list::-webkit-scrollbar { width: 12px; }
      .coach-list::-webkit-scrollbar-track { background: #2b231c; border-radius: 6px; }
      .coach-list::-webkit-scrollbar-thumb { background: #ff5a26; border-radius: 6px; }
      .coach-list-row { padding: 1.5px 0; }
      .coach-list-no { font-size: 10px; color: #8a7a63; font-weight: 800; text-align: right; }
      .coach-list-empty { font-size: 11px; color: #8a7a63; padding: 4px 0; }
      .coach-chip {
        display: flex; align-items: center; gap: 5px; min-width: 0;
        font-size: 11.5px; font-weight: 800; color: #f6ead6;
        border-radius: 7px; padding: 3px 7px; white-space: nowrap;
        overflow: hidden; text-overflow: ellipsis;
        background: rgba(255,255,255,.05);
      }
      .coach-chip.empty { background: transparent; }
      .coach-chip .chip-dot {
        width: 8px; height: 8px; border-radius: 50%; flex: none;
        background: #8a7a63;
      }
      .coach-chip.chip-user { box-shadow: inset 0 0 0 1.5px rgba(255,90,38,.75); }
      .coach-chip .chip-q { margin-left: auto; font-size: 10.5px; font-weight: 900; opacity: .95; }
      .coach-chip.q-unknown { color: #b7a68c; }
      .coach-chip.latest { outline: 2px solid #f6ead6; outline-offset: -2px;
        animation: chipPulse 1.2s ease-in-out infinite; }
      @keyframes chipPulse { 50% { outline-color: rgba(246,234,214,.35); } }
      .coach-chip.q-brilliant { background: rgba(58,167,201,.28); }
      .coach-chip.q-brilliant .chip-dot { background: #3aa7c9; }
      .coach-chip.q-great { background: rgba(74,144,217,.28); }
      .coach-chip.q-great .chip-dot { background: #4a90d9; }
      .coach-chip.q-best { background: rgba(122,199,79,.30); }
      .coach-chip.q-best .chip-dot { background: #7ac74f; }
      .coach-chip.q-excellent { background: rgba(139,195,74,.24); }
      .coach-chip.q-excellent .chip-dot { background: #8bc34a; }
      .coach-chip.q-good { background: rgba(127,166,80,.20); }
      .coach-chip.q-good .chip-dot { background: #7fa650; }
      .coach-chip.q-book { background: rgba(105,160,90,.18); }
      .coach-chip.q-book .chip-dot { background: #69a05a; }
      .coach-chip.q-inaccuracy { background: rgba(227,170,30,.26); }
      .coach-chip.q-inaccuracy .chip-dot { background: #e3aa1e; }
      .coach-chip.q-mistake { background: rgba(224,122,47,.32); }
      .coach-chip.q-mistake .chip-dot { background: #e07a2f; }
      .coach-chip.q-miss { background: rgba(186,85,211,.30); }
      .coach-chip.q-miss .chip-dot { background: #ba55d3; }
      .coach-chip.q-blunder { background: rgba(217,74,74,.38); }
      .coach-chip.q-blunder .chip-dot { background: #e5484d; }
      .coach-chip.q-unknown { background: rgba(255,255,255,.05); }
      .coach-list-btns { display: flex; flex-direction: column; gap: 4px; }
      .coach-list-btns button {
        flex: 1; width: 22px; border: none; border-radius: 7px;
        background: #2b231c; color: #ffb38a; font-size: 11px;
        font-weight: 900; cursor: pointer; padding: 0;
      }
      .coach-list-btns button:hover { background: #3a2f24; }
      .coach-legend {
        display: flex; gap: 10px; font-size: 10px; font-weight: 700;
        color: #b7a68c; margin-top: 5px;
      }
      .coach-legend .lg-dot {
        display: inline-block; width: 8px; height: 8px; border-radius: 50%;
        margin-right: 3px; vertical-align: -1px;
      }
      .coach-badge-row { display: flex; align-items: center; gap: 10px; }
      .coach-badge {
        width: 44px; height: 44px; border-radius: 50%; flex: none;
        display: flex; align-items: center; justify-content: center;
        font-size: 19px; font-weight: 900; color: #fff; background: #5a4f47;
      }
      .coach-badge.pop { animation: badgePop .45s cubic-bezier(.2,1.6,.4,1); }
      @keyframes badgePop { 0% { transform: scale(.4); } 60% { transform: scale(1.18); } 100% { transform: scale(1); } }
      .coach-verdict { font-size: 18px; font-weight: 900; color: #f6ead6; line-height: 1.15; }
      .coach-move { font-size: 12px; color: #b7a68c; font-weight: 700; margin-top: 2px; }
      .coach-why { font-size: 12.5px; line-height: 1.5; margin-top: 10px; color: #e8dcc4; }
      .coach-better {
        margin-top: 10px; background: #241b12; border: 1px solid #3a2f24;
        border-radius: 10px; padding: 8px 10px; font-size: 12.5px; color: #e8dcc4;
      }
      .coach-better b { color: #7ac74f; }
      .coach-hint {
        margin-top: 10px; background: #2b231c; border-radius: 10px;
        padding: 8px 10px; font-size: 12.5px; color: #ffd9a8; line-height: 1.5;
      }
      .coach-btns { display: flex; gap: 7px; margin-top: 11px; }
      .coach-btns button {
        flex: 1; border: none; border-radius: 10px; padding: 9px 4px;
        font-size: 12px; font-weight: 800; cursor: pointer;
      }
      .coach-hint-btn { background: #ff5a26; color: #fff; }
      .coach-hint-btn:hover { background: #ff6c3d; }
      .coach-off-btn { background: #2b231c; color: #b7a68c; }
      @media (prefers-reduced-motion: reduce) {
        .panel.learning #coachCard, .coach-badge.pop,
        .coach-chip.latest { animation: none; }
        .winprob-seg { transition: none; }
      }
      .minimized .body { display: none; }
      .minimized { width: 200px; }
    `;

    const panel = document.createElement('div');
    panel.className = 'panel';
    panel.innerHTML = `
      <div class="header" id="dragHandle">
        <div class="titles">
          <div class="title">Live Moves + Analysis</div>
          <div class="subtitle">AUTO ANALYSIS · DRAG TO MOVE</div>
        </div>
        <span class="live-pill" id="livePill"><span class="dot">●</span> LIVE · AUTO</span>
        <button class="learn-btn" id="learningBtn" title="Learning Mode চালু/বন্ধ">🎓</button>
        <button class="icon-btn" id="minBtn" title="Minimize">–</button>
        <button class="icon-btn" id="closeBtn" title="Hide">×</button>
      </div>
      <div class="body">
        <div class="status learn-hide" id="status">Waiting for moves...</div>
        <div class="card" id="coachCard">
          <div class="card-head"><span class="num">🎓</span> LEARNING COACH</div>
          <div class="coach-list-wrap">
            <div class="coach-list-head"><span></span><span class="cl-user">🟢 তুমি</span><span class="cl-opp">🔵 প্রতিপক্ষ</span></div>
            <div class="coach-list-flex">
              <div class="coach-list" id="coachMoveList"></div>
              <div class="coach-list-btns">
                <button id="coachListUp" title="ওপরে">▲</button>
                <button id="coachListDown" title="নিচে">▼</button>
              </div>
            </div>
            <div class="coach-legend">
              <span><span class="lg-dot" style="background:#7ac74f"></span>ভালো</span>
              <span><span class="lg-dot" style="background:#e07a2f"></span>ভুল</span>
              <span><span class="lg-dot" style="background:#e5484d"></span>বড় ভুল</span>
            </div>
          </div>
          <div id="coachGameOver"></div>
          <div id="coachMain">
            <div class="winprob winprob-grey" id="coachWinProb">
              <div class="winprob-labels"><span class="wp-user" id="coachWpUserLabel">তুমি 50%</span><span class="wp-title">জেতার সম্ভাবনা</span><span class="wp-opp" id="coachWpOppLabel">প্রতিপক্ষ 50%</span></div>
              <div class="winprob-track"><div class="winprob-seg seg-white" id="coachWpUserSeg" style="width:50%"></div><div class="winprob-seg seg-black" id="coachWpOppSeg" style="width:50%"></div></div>
            </div>
            <div class="coach-score">
              <span>🔥 Streak <b id="coachStreak">0</b></span>
              <span>তোমার ভুল <b id="coachMistakes">0</b></span>
              <span>ওর ভুল <b id="coachOppMistakes">0</b></span>
            </div>
            <div class="coach-side-label side-user" id="coachSideLabel">🟢 তোমার চাল</div>
            <div class="coach-badge-row">
              <div class="coach-badge" id="coachBadge">💡</div>
              <div>
                <div class="coach-verdict" id="coachVerdict">তোমার পালা — ভাবো</div>
                <div class="coach-move" id="coachMove">চাল দিলেই feedback পাবে</div>
              </div>
            </div>
            <div class="coach-why" id="coachWhy"></div>
            <div class="coach-better" id="coachBetter" style="display:none"></div>
            <div class="coach-hint" id="coachHint" style="display:none"></div>
            <div class="coach-btns">
              <button class="coach-hint-btn" id="coachHintBtn">💡 Hint</button>
              <button class="coach-off-btn" id="learningOffBtn">Learning বন্ধ</button>
            </div>
            <div class="coach-mini-btns">
              <button id="coachDashboardBtn" title="SHANTO CHESS AI Dashboard">📊 Dashboard</button>
              <button id="coachReviewBtn" title="Game Review + Puzzle">🔍 Review</button>
            </div>
          </div>
        </div>
        <div class="card learn-hide">
          <div class="card-head"><span class="num">01</span> EVALUATION</div>
          <div class="analysis" id="analysisBox">
            <div class="eval-row"><span class="eval-num">--</span>
            <span class="eval-text">Analyze button e click korun.</span></div>
          </div>
        </div>
        <div class="card learn-hide">
          <div class="card-head"><span class="num">02</span> MOVES</div>
          <div class="moves" id="movesWrap"><div class="empty">No moves yet</div></div>
        </div>
        <div class="row learn-hide">
          <button class="action accent" id="analyzeBtn">Analyze</button>
          <button class="action" id="copyBtn">Copy Moves</button>
          <button class="action" id="copyFenBtn">Copy FEN</button>
        </div>
        <div class="segmented learn-hide" id="sideSegmented">
          <button data-side="auto" class="active">Auto</button>
          <button data-side="w">White</button>
          <button data-side="b">Black</button>
        </div>
        <select id="sideSel" style="display:none">
          <option value="auto">Auto (turn)</option>
          <option value="w">White</option>
          <option value="b">Black</option>
        </select>
        <div class="footer learn-hide">
          <span id="engineStatus">Engine: not started</span>
          <span id="pythonStatus">Python: not connected</span>
          <span class="count" id="count">0 moves</span>
          <button class="review-link" id="reviewBtn" title="Full-screen review + puzzle">Review ↗</button>
        </div>
      </div>
    `;

    host.shadowRoot.appendChild(style);
    host.shadowRoot.appendChild(panel);
    document.documentElement.appendChild(host);

    // Dragging
    const handle = panel.querySelector('#dragHandle');
    let dragging = false;
    let startX = 0, startY = 0, startLeft = 0, startTop = 0;
    handle.addEventListener('mousedown', (e) => {
      if (e.target.closest('button')) return;
      dragging = true;
      const rect = panel.getBoundingClientRect();
      startX = e.clientX; startY = e.clientY; startLeft = rect.left; startTop = rect.top;
      panel.style.right = 'auto';
      panel.style.left = startLeft + 'px';
      panel.style.top = startTop + 'px';
      e.preventDefault();
    });
    window.addEventListener('mousemove', (e) => {
      if (!dragging) return;
      const dx = e.clientX - startX;
      const dy = e.clientY - startY;
      const newLeft = Math.max(0, Math.min(window.innerWidth - 60, startLeft + dx));
      const newTop = Math.max(0, Math.min(window.innerHeight - 40, startTop + dy));
      panel.style.left = newLeft + 'px';
      panel.style.top = newTop + 'px';
    });
    window.addEventListener('mouseup', () => { dragging = false; });

    panel.querySelector('#closeBtn').addEventListener('click', () => {
      panel.style.display = 'none';
      STATE.visible = false;
      showReopenButton();
    });
    panel.querySelector('#minBtn').addEventListener('click', () => {
      STATE.minimized = !STATE.minimized;
      panel.classList.toggle('minimized', STATE.minimized);
      panel.querySelector('#minBtn').textContent = STATE.minimized ? '+' : '–';
    });

    panel.querySelectorAll('#sideSegmented button').forEach((btn) => {
      btn.addEventListener('click', () => {
        panel.querySelectorAll('#sideSegmented button').forEach(
          (b) => b.classList.toggle('active', b === btn));
        const sel = panel.querySelector('#sideSel');
        if (sel) sel.value = btn.dataset.side;
        analyzeCurrentPosition(true).catch(() => {});
      });
    });
    panel.querySelector('#copyBtn').addEventListener('click', () => copyMoves());
    panel.querySelector('#copyFenBtn').addEventListener('click', () => copyFen());
    panel.querySelector('#analyzeBtn').addEventListener('click', () => analyzeCurrentPosition(true));
    const openReview = () => {
      try {
        window.open(chrome.runtime.getURL('review.html'), '_blank');
      } catch {}
    };
    panel.querySelector('#reviewBtn').addEventListener('click', openReview);
    panel.querySelector('#learningBtn').addEventListener('click', () => {
      setLearningMode(!STATE.learning.on);
    });
    panel.querySelector('#learningOffBtn').addEventListener('click', () => {
      setLearningMode(false);
    });
    panel.querySelector('#coachHintBtn').addEventListener('click', () => coachHint());
    panel.querySelector('#coachReviewBtn').addEventListener('click', openReview);
    panel.querySelector('#coachDashboardBtn').addEventListener('click', () => {
      try { window.open(chrome.runtime.getURL('app.html'), '_blank'); } catch {}
    });
    // Click/hold scroll for the coach move list (mouse wheel is broken).
    const wireListScroll = (btn, dir) => {
      if (!btn) return;
      let timer = null;
      const step = () => {
        const el = panel.querySelector('#coachMoveList');
        if (el) el.scrollTop += dir * 46;
      };
      const stop = () => { if (timer) { clearInterval(timer); timer = null; } };
      btn.addEventListener('click', step);
      btn.addEventListener('pointerdown', () => { stop(); timer = setInterval(step, 180); });
      ['pointerup', 'pointerleave', 'pointercancel'].forEach((ev) =>
        btn.addEventListener(ev, stop));
    };
    wireListScroll(panel.querySelector('#coachListUp'), -1);
    wireListScroll(panel.querySelector('#coachListDown'), 1);
    window.addEventListener('resize', positionBoardArrow);
    window.addEventListener('scroll', positionBoardArrow, true);
    loadLearningPref((on) => { if (on) setLearningMode(true, { skipSave: true }); });
    panel.addEventListener('click', (e) => {
      if (e.target.closest && e.target.closest('[data-open-review]')) openReview();
    });

    return host;
  }

  function showReopenButton() {
    let btn = document.getElementById('chess-move-overlay-reopen');
    if (btn) { btn.style.display = 'block'; return; }
    btn = document.createElement('button');
    btn.id = 'chess-move-overlay-reopen';
    btn.textContent = 'Moves';
    Object.assign(btn.style, {
      position: 'fixed', right: '16px', bottom: '16px', zIndex: '2147483647',
      background: '#ff5a26', color: '#fff', border: 'none', borderRadius: '10px',
      padding: '8px 12px', fontSize: '12px', fontWeight: '700', cursor: 'pointer',
      boxShadow: '0 4px 12px rgba(0,0,0,0.3)'
    });
    btn.addEventListener('click', () => {
      const host = document.getElementById('chess-move-overlay-host');
      if (host && host.shadowRoot) {
        const panel = host.shadowRoot.querySelector('.panel');
        if (panel) panel.style.display = 'block';
      }
      STATE.visible = true;
      btn.style.display = 'none';
    });
    document.documentElement.appendChild(btn);
  }

  function getUI() {
    const host = document.getElementById('chess-move-overlay-host');
    return host && host.shadowRoot ? host.shadowRoot : null;
  }

  async function copyMoves() {
    const moves = readMoves();
    const rows = formatMoveRows(moves);
    const text = rows.map(r => `${r.moveNo}. ${r.white}${r.black ? ' ' + r.black : ''}`).join('\n').trim();
    await copyText(text || '(no moves)');
    flashEngineStatus('Moves copied');
  }

  async function copyFen() {
    const fen = buildFen();
    await copyText(fen || '(no FEN)');
    flashEngineStatus('FEN copied');
  }

  async function copyText(text) {
    try {
      await navigator.clipboard.writeText(text);
    } catch {
      const ta = document.createElement('textarea');
      ta.value = text;
      ta.style.position = 'fixed';
      ta.style.left = '-9999px';
      document.body.appendChild(ta);
      ta.select();
      document.execCommand('copy');
      ta.remove();
    }
  }

  function flashEngineStatus(msg) {
    const ui = getUI();
    if (!ui) return;
    const el = ui.getElementById('engineStatus');
    if (el) {
      el.textContent = msg;
      setTimeout(() => { if (el.textContent === msg) el.textContent = STATE.engineReady ? 'Engine: ready' : 'Engine: not started'; }, 1500);
    }
  }

  function setPythonStatus(msg, ok = null) {
    const ui = getUI();
    if (!ui) return;
    const el = ui.getElementById('pythonStatus');
    if (!el) return;
    el.textContent = msg;
    if (ok === true) el.style.color = '#2f9e63';
    else if (ok === false) el.style.color = '#d94a4a';
    else el.style.color = '#6d5c46';
  }

  // --- Engine (Stockfish) ---
  function bindEngineWorker(worker) {
    STATE.engine = worker;
    STATE.engineReady = false;
    STATE.engineLoading = false;
    worker.onmessage = (e) => handleEngineMessage(String((e && e.data) || ''));
    worker.onerror = (e) => {
      setEngineStatus('Engine error: ' + (e && e.message ? e.message : 'failed to load'));
      STATE.engineBusy = false;
    };
    try { worker.postMessage('uci'); } catch (e) { setEngineStatus('Engine init failed: ' + (e && e.message || e)); }
    setEngineStatus('Engine: loading...');
  }

  function ensureEngine() {
    if (STATE.engine) return STATE.engine;
    if (STATE.engineLoading) return null;
    STATE.engineLoading = true;
    const url = chrome.runtime.getURL('stockfish.js');
    try {
      const worker = new Worker(url);
      bindEngineWorker(worker);
      STATE.engineLoading = false;
      return worker;
    } catch (e) {
      // Blob fallback for cross-origin worker restrictions
      setEngineStatus('Engine: loading (fallback)...');
      fetch(url)
        .then((r) => r.text())
        .then((code) => {
          const blob = new Blob([code], { type: 'application/javascript' });
          const blobUrl = URL.createObjectURL(blob);
          const worker = new Worker(blobUrl);
          bindEngineWorker(worker);
          STATE.engineLoading = false;
        })
        .catch((err) => {
          STATE.engineLoading = false;
          setEngineStatus('Engine load failed: ' + ((err && err.message) || err));
        });
      return null;
    }
  }

  function setEngineStatus(msg) {
    const ui = getUI();
    if (!ui) return;
    const el = ui.getElementById('engineStatus');
    if (el) el.textContent = msg;
  }

  function handleEngineMessage(line) {
    if (!line) return;
    if (line.includes('uciok')) {
      STATE.engineReady = true;
      setEngineStatus('Engine: ready');
      if (STATE.pendingAnalyze) {
        const next = STATE.pendingAnalyze;
        STATE.pendingAnalyze = null;
        startEngineJob(next);
      } else {
        // trigger an initial analysis if we have a position
        analyzeCurrentPosition(false).catch(() => {});
      }
      return;
    }
    if (line.startsWith('info ')) {
      const info = STATE._currentInfo || {};
      const scoreMate = line.match(/score mate (-?\d+)/);
      const scoreCp = line.match(/score cp (-?\d+)/);
      if (scoreMate) { info.mate = parseInt(scoreMate[1], 10); info.cp = null; }
      if (scoreCp) { info.cp = parseInt(scoreCp[1], 10); info.mate = null; }
      const pv = line.match(/ pv (.+)$/);
      if (pv) {
        info.pv = pv[1].trim().split(/\s+/);
      }
      STATE._currentInfo = info;
      return;
    }
    if (line.startsWith('bestmove ')) {
      const m = line.match(/^bestmove\s+(\S+)/);
      const best = m ? m[1] : null;
      const info = STATE._currentInfo || {};
      STATE._currentInfo = null;
      STATE.engineBusy = false;
      const resolve = STATE._currentResolve;
      STATE._currentResolve = null;
      STATE._currentReject = null;
      if (resolve) resolve({ bestmove: best, info });
      if (STATE.pendingAnalyze) {
        const next = STATE.pendingAnalyze;
        STATE.pendingAnalyze = null;
        startEngineJob(next);
      }
    }
  }

  function runEngineAnalysis(fen, depth, resolve, reject) {
    const engine = ensureEngine();
    if (!engine) { reject(new Error('Engine not available')); return; }
    const job = { fen, depth, resolve, reject };
    if (!STATE.engineReady) {
      STATE.pendingAnalyze = job;
      return;
    }
    if (STATE.engineBusy) {
      // replace pending job; resolve previous pending as superseded
      if (STATE.pendingAnalyze && STATE.pendingAnalyze.resolve) {
        STATE.pendingAnalyze.resolve({ bestmove: null, info: {}, superseded: true });
      }
      STATE.pendingAnalyze = job;
      try { engine.postMessage('stop'); } catch {}
      return;
    }
    startEngineJob(job);
  }

  function startEngineJob(job) {
    const engine = STATE.engine;
    if (!engine) { job.reject(new Error('Engine not available')); return; }
    STATE.engineBusy = true;
    STATE._currentInfo = {};
    STATE._currentResolve = job.resolve;
    STATE._currentReject = job.reject;
    try {
      engine.postMessage('ucinewgame');
      engine.postMessage('position fen ' + job.fen);
      engine.postMessage('go depth ' + job.depth);
      setEngineStatus('Engine: analyzing...');
    } catch (e) {
      STATE.engineBusy = false;
      job.reject(e);
    }
  }

  function analyzeFen(fen, depth = 12) {
    const cacheKey = `${depth}|${fen}`;
    const cached = STATE.analysisCache.get(cacheKey);
    if (cached) return Promise.resolve(cached);
    return new Promise((resolve, reject) => {
      runEngineAnalysis(fen, depth, (result) => {
        if (STATE.analysisCache.size > 120) STATE.analysisCache.clear();
        STATE.analysisCache.set(cacheKey, result);
        resolve(result);
      }, reject);
      // timeout
      setTimeout(() => {
        if (STATE._currentResolve === resolve) {
          try { STATE.engine && STATE.engine.postMessage('stop'); } catch {}
        }
      }, 7000);
    });
  }

  function scoreToWhiteCp(score, turn) {
    if (!score) return 0;
    let cp = 0;
    if (typeof score.mate === 'number') {
      cp = score.mate > 0 ? 100000 - score.mate * 100 : -100000 - score.mate * 100;
    } else if (typeof score.cp === 'number') {
      cp = score.cp;
    }
    // engine score is from side-to-move perspective
    return turn === 'w' ? cp : -cp;
  }

  function formatScore(score, turn) {
    if (!score) return '0.00';
    if (typeof score.mate === 'number') return `M${score.mate}`;
    const cp = typeof score.cp === 'number' ? score.cp : 0;
    const pawns = (cp / 100).toFixed(2);
    return (cp > 0 ? '+' : '') + pawns;
  }

  function uciToSanLike(uci) {
    if (!uci || uci === '(none)') return '-';
    // Basic UCI to readable square format (e2e4 -> e2-e4). Full SAN needs legal move gen.
    const m = uci.match(/^([a-h][1-8])([a-h][1-8])([qrbn])?$/);
    if (!m) return uci;
    return `${m[1]}-${m[2]}${m[3] ? '=' + m[3].toUpperCase() : ''}`;
  }

  function classifyMove(prevEvalWhiteCp, currEvalWhiteCp, movedByWhite) {
    // loss from mover's perspective
    const loss = movedByWhite ? (prevEvalWhiteCp - currEvalWhiteCp) : (currEvalWhiteCp - prevEvalWhiteCp);
    const lossCp = Math.max(0, loss);
    if (lossCp <= 20) return { label: 'Best', cls: 'q-best' };
    if (lossCp <= 60) return { label: 'Good', cls: 'q-good' };
    if (lossCp <= 120) return { label: 'Inaccuracy', cls: 'q-inaccuracy' };
    if (lossCp <= 250) return { label: 'Mistake', cls: 'q-mistake' };
    return { label: 'Blunder', cls: 'q-blunder' };
  }

  async function analyzeCurrentPosition(manual = false) {
    const ui = getUI();
    if (!ui) return;
    // Game finished: show the result instead of analyzing.
    const gameResult = detectGameResult();
    if (gameResult) {
      const box = ui.getElementById('analysisBox');
      if (box) box.innerHTML = gameOverBannerHtml(gameResult);
      if (STATE.learning.on) renderCoachGameOver(gameResult);
      const pill = ui.getElementById('livePill');
      if (pill) {
        pill.classList.add('over');
        pill.innerHTML = '<span class="dot">●</span> GAME OVER';
      }
      return;
    }
    // Fast game: never queue a search per move. If one is running,
    // remember that a newer position arrived and analyze only that
    // latest position when the current search finishes.
    if (!manual && STATE.autoAnalyzeRunning) {
      STATE.autoAnalyzePending = true;
      // Stop the stale search now instead of waiting for it to finish.
      try { STATE.engine && STATE.engine.postMessage('stop'); } catch {}
      return;
    }
    if (!manual) STATE.autoAnalyzeRunning = true;
    try {
      await analyzeCurrentPositionInner(manual);
    } finally {
      if (!manual) {
        STATE.autoAnalyzeRunning = false;
        if (STATE.autoAnalyzePending) {
          STATE.autoAnalyzePending = false;
          analyzeCurrentPosition(false).catch(() => {});
        }
      }
    }
  }

  // GET from Python via the background worker first (extension origin,
  // avoids page Private-Network-Access/CORS blocks, same as PUSH_STATE),
  // with a direct fetch as fallback for older background.js versions.
  async function fetchPythonJson(path) {
    if (typeof chrome !== 'undefined' && chrome.runtime && chrome.runtime.sendMessage) {
      try {
        const resp = await new Promise((resolve) => {
          let settled = false;
          const timer = setTimeout(() => {
            if (settled) return;
            settled = true;
            resolve(null);
          }, 1200);
          try {
            chrome.runtime.sendMessage({ type: 'GET_PYTHON', path }, (r) => {
              if (settled) return;
              settled = true;
              clearTimeout(timer);
              const err = chrome.runtime && chrome.runtime.lastError
                ? chrome.runtime.lastError.message : '';
              resolve(err ? null : (r || null));
            });
          } catch { clearTimeout(timer); resolve(null); }
        });
        if (resp && resp.ok && resp.data) return resp.data;
      } catch {}
    }
    try {
      const ctrl = new AbortController();
      const timer = setTimeout(() => ctrl.abort(), 700);
      const res = await fetch('http://127.0.0.1:8765' + path,
        { method: 'GET', signal: ctrl.signal });
      clearTimeout(timer);
      if (!res.ok) return null;
      return await res.json();
    } catch { return null; }
  }

  let pythonFenCache = { fen: '', ply: -1, at: 0 };
  async function fetchPythonFen(expectedPly) {
    // Only reuse a cached FEN for the exact same ply: in a fast game a
    // 1.5s-old cache is already the previous position.
    if (pythonFenCache.fen && pythonFenCache.ply === expectedPly
        && Date.now() - pythonFenCache.at < 1500) {
      return pythonFenCache.fen;
    }
    // The move that triggered this analysis is pushed to Python
    // asynchronously, so Python may still hold the previous ply for a
    // moment. Never analyze that stale position: wait briefly for the
    // push to land, then give up rather than show the wrong best move.
    for (let attempt = 0; attempt < 4; attempt++) {
      const data = await fetchPythonJson('/api/fen');
      if (data && data.ok && data.fen) {
        const ply = typeof data.ply === 'number' ? data.ply : -1;
        if (!expectedPly || ply === expectedPly) {
          pythonFenCache = { fen: data.fen, ply, at: Date.now() };
          return data.fen;
        }
        if (ply > expectedPly) return '';
      } else if (attempt > 0) {
        return '';
      }
      await new Promise((r) => setTimeout(r, 200));
    }
    return '';
  }

  async function fetchPythonAnalysis(force = false) {
    // Poll at most every 700ms, and only when the ply changed, the
    // classification is still pending, or a hint needs fresh data.
    const ply = readMoves().length;
    const now = Date.now();
    const cache = STATE.learning.analysisCache;
    if (!force && cache) {
      const L = cache.learning || {};
      const confirmed = learningClassifiedPly(L, cache) >= ply && ply > 0;
      if (ply === STATE.learning.analysisFetchPly && confirmed) return cache;
      if (now - STATE.learning.lastAnalysisFetchAt < 700) return cache;
    }
    STATE.learning.lastAnalysisFetchAt = now;
    STATE.learning.analysisFetchPly = ply;
    const data = await fetchPythonJson('/api/analysis');
    const ok = data && data.ok ? data : null;
    if (!ok) {
      // Python unreachable: drop stale verdicts instead of serving the
      // cache from the dead process.
      markPythonDisconnected('analysis unreachable');
      return null;
    }
    // Reachable again after a disconnect: full state re-push so the
    // fresh process knows the current game.
    if (STATE.pythonReconnecting) markPythonConnected();
    // Empty / ply-mismatched payload (fresh Python with no state, or
    // push still in flight): pending, not a verdict. If the mismatch
    // persists, the push was lost — force it again.
    const dataPly = typeof ok.ply === 'number' ? ok.ply : -1;
    if (ply > 0 && dataPly !== ply) {
      if (!STATE._analysisMismatchAt) STATE._analysisMismatchAt = now;
      if (now - STATE._analysisMismatchAt > 2500) {
        STATE._analysisMismatchAt = now;
        forcePushCurrentState();
      }
    } else {
      STATE._analysisMismatchAt = 0;
    }
    STATE.learning.analysisCache = ok;
    return ok;
  }

  // Is the learning classification for the current ply still missing?
  function learningClassificationPending() {
    const ply = readMoves().length;
    if (!STATE.learning.on || ply === 0) return false;
    if (STATE.gameResult || detectGameResult()) return false;
    const data = STATE.learning.data || {};
    return learningClassifiedPly(data.learning || {}, data) < ply;
  }

  // While classification is pending, poll Python every 700ms until it
  // lands — regardless of payload sameness or render cache keys.
  // (Previously the retry was only scheduled on some code paths: when
  // the best-move fast path returned early, no retry was ever queued
  // and the coach card sat on '⏳ হিসাব হচ্ছে…' forever.)
  // Watchdog: pending >4s => force re-push full state (dedupe
  // cleared), repeat every 5s (slowing after a few tries), and show
  // 'আবার চেষ্টা করছি…' so the card never looks frozen.
  function scheduleLearningRetry() {
    if (!STATE.learning.on || STATE.learning.retryTimer) return;
    STATE.learning.retryTimer = setTimeout(async () => {
      STATE.learning.retryTimer = 0;
      if (!STATE.learning.on) return;
      const ply = readMoves().length;
      if (ply === 0 || STATE.gameResult || detectGameResult()) return;
      if (!learningClassificationPending() && !STATE.pythonReconnecting) return;
      const now = Date.now();
      if (STATE.learning.pendingForPly !== ply) {
        STATE.learning.pendingForPly = ply;
        STATE.learning.pendingSince = now;
        STATE.learning.lastWatchdogPushAt = 0;
        STATE.learning.watchdogPushCount = 0;
        STATE.learning.retrying = false;
      }
      const pendingFor = now - (STATE.learning.pendingSince || now);
      const pushGap = STATE.learning.watchdogPushCount >= 6 ? 15000 : 5000;
      if (STATE.pythonReconnecting
          || (pendingFor > 4000
            && now - STATE.learning.lastWatchdogPushAt >= pushGap)) {
        STATE.learning.lastWatchdogPushAt = now;
        STATE.learning.watchdogPushCount += 1;
        if (!STATE.learning.retrying) {
          STATE.learning.retrying = true;
          STATE.learning.renderKey = ''; // repaint with retry text
          renderCoach();
        }
        forcePushCurrentState(true);
      }
      // Force: bypass the 700ms cache throttle so every poll is a
      // real request while pending.
      const py = await fetchPythonAnalysis(true).catch(() => null);
      if (py && py.ply === readMoves().length) {
        STATE.learning.data = py;
      }
      if (STATE.learning.on) renderCoach();
      if (learningClassificationPending() || STATE.pythonReconnecting) {
        scheduleLearningRetry();
      }
    }, 700);
  }

  async function analyzeCurrentPositionInner(manual = false) {
    const ui = getUI();
    if (!ui) return;
    const analysisBox = ui.getElementById('analysisBox');
    const sideSel = ui.getElementById('sideSel');
    let fen = buildFen();
    if (!fen) fen = await fetchPythonFen(readMoves().length);
    ensureEngine();
    if (!fen) {
      analysisBox.innerHTML = '<div class="eval-row"><span class="eval-num">--</span>' +
        '<span class="eval-text">Board/FEN pawa jacche na.</span></div>';
      if (manual) setEngineStatus(STATE.engineReady ? 'Engine: ready (no FEN)' : 'Engine: loading/no FEN');
      return;
    }

    // Determine which side to suggest for
    const turn = fen.split(' ')[1] === 'b' ? 'b' : 'w';
    const targetSide = sideSel.value === 'auto' ? turn : sideSel.value;
    let fenToAnalyze = fen;
    if (targetSide !== turn) {
      // note only
    }

    // Fast path: Python already analyzed this position with the native
    // Stockfish. Reuse it instead of a second, slower browser search.
    const movesNow = readMoves();
    const py = await fetchPythonAnalysis();
    if (py && py.ply === movesNow.length) {
      STATE.learning.data = py;
      if (STATE.learning.on) renderCoach();
    }
    if (py && py.ply === movesNow.length && py.bestMove && py.bestMove !== '-') {
      const whiteCp = typeof py.whiteCp === 'number' ? py.whiteCp : 0;
      const evalText = whiteCp >= 150 ? 'White is much better'
        : whiteCp >= 20 ? 'White slightly better'
        : whiteCp > -20 ? 'Equal position'
        : whiteCp > -150 ? 'Black slightly better'
        : 'Black is much better';
      const lastSan = movesNow.length ? movesNow[movesNow.length - 1].san : '';
      const movedByWhite = movesNow.length % 2 === 1;
      const qCls = { Best: 'q-best', Good: 'q-good', Inaccuracy: 'q-inaccuracy',
        Mistake: 'q-mistake', Blunder: 'q-blunder' }[py.quality] || 'q-unknown';
      const lastHtml = lastSan
        ? `<div class="last-row"><span class="last-move">Last move: ` +
          `${pieceIconSan(lastSan, movedByWhite)} ${escapeHtml(lastSan)}</span>` +
          `<span class="quality ${qCls}">${escapeHtml(py.quality || 'Unknown')}</span></div>`
        : '';
      analysisBox.innerHTML =
        `<div class="eval-row"><span class="eval-num">${escapeHtml(py.evalText || '--')}</span>` +
        `<span class="eval-text">${evalText}</span></div>` +
        winProbBarHtml(whiteCp, py.evalText, getOrientation() !== 'black') +
        `<div class="best-label">BEST MOVE · ${py.turn === 'B' ? 'BLACK' : 'WHITE'} TURN</div>` +
        `<div class="best-row"><span class="best-icon">${pieceIconSan(py.bestMove, py.turn !== 'B')}</span>` +
        `<span class="best-move">${escapeHtml(py.bestMove)}</span></div>` +
        lastHtml;
      setEngineStatus('Engine: Python (fast)');
      // Best move ready does not mean learning classification is:
      // keep polling or the coach card sticks on 'হিসাব হচ্ছে…'.
      if (STATE.learning.on && learningClassificationPending()) {
        scheduleLearningRetry();
      }
      return;
    }

    if (STATE.learning.on) {
      // Learning feedback comes from Python only. The browser-engine
      // fallback was slow and mislabelled mate swings as Blunder.
      if (py && py.ply === movesNow.length) {
        STATE.learning.data = py;
        renderCoach();
        const L = py.learning || {};
        if (learningClassifiedPly(L, py) < movesNow.length) {
          scheduleLearningRetry();
        }
      } else {
        renderCoach();
        scheduleLearningRetry();
      }
      return;
    }
    if (!STATE.engineReady && !manual) return;
    analysisBox.innerHTML = '<div class="eval-row"><span class="eval-num">…</span>' +
      '<span class="eval-text">Analyzing (Stockfish)…</span></div>' +
      winProbBarHtml(null, '', getOrientation() !== 'black');

    try {
      const result = await analyzeFen(fenToAnalyze, manual ? 12 : 10);
      STATE.lastAnalysis = result;
      const best = uciToSanLike(result.bestmove);
      const turnName = turn === 'w' ? 'White' : 'Black';
      const targetName = targetSide === 'w' ? 'White' : 'Black';
      // Eval always from White's perspective, same as the Python UI.
      const whiteCp = scoreToWhiteCp(result.info, turn);
      let scoreText;
      if (result.info && typeof result.info.mate === 'number') {
        const whiteMate = turn === 'w' ? result.info.mate : -result.info.mate;
        scoreText = whiteMate > 0 ? `M${whiteMate}` : `-M${Math.abs(whiteMate)}`;
      } else {
        const pawns = (whiteCp / 100).toFixed(2);
        scoreText = (whiteCp > 0 ? '+' : '') + pawns;
      }
      const evalText = whiteCp >= 150 ? 'White is much better'
        : whiteCp >= 20 ? 'White slightly better'
        : whiteCp > -20 ? 'Equal position'
        : whiteCp > -150 ? 'Black slightly better'
        : 'Black is much better';

      let note = '';
      if (targetSide !== turn) {
        note = `<div class="best-note">Ekhono ${turnName}-er move; ${targetName}-er best move porer position-e dekhabe.</div>`;
      }

      // last move quality (if we have previous fen)
      let qualityHtml = '';
      const moves = readMoves();
      const ply = moves.length;
      if (ply >= 1 && STATE.fenByPly[ply - 1]) {
        try {
          const prevFen = STATE.fenByPly[ply - 1];
          const prevTurn = prevFen.split(' ')[1] === 'b' ? 'b' : 'w';
          const prevResult = await analyzeFen(prevFen, manual ? 12 : 10);
          const prevWhiteCp = scoreToWhiteCp(prevResult.info, prevTurn);
          const currWhiteCp = scoreToWhiteCp(result.info, turn);
          const movedByWhite = (ply % 2 === 1); // last ply was white if odd
          const q = classifyMove(prevWhiteCp, currWhiteCp, movedByWhite);
          STATE.lastQuality = q;
          const lastSan = moves[ply - 1] ? moves[ply - 1].san : '';
          qualityHtml = `<div class="last-row"><span class="last-move">Last move: ` +
            `${pieceIconSan(lastSan, movedByWhite)} ${escapeHtml(lastSan)}</span>` +
            `<span class="quality ${q.cls}">${q.label}</span></div>`;
        } catch {
          // ignore
        }
      } else if (ply >= 1) {
        const lastSan = moves[ply - 1] ? moves[ply - 1].san : '';
        qualityHtml = `<div class="last-row"><span class="last-move">Last move: ` +
          `${pieceIconSan(lastSan, ply % 2 === 1)} ${escapeHtml(lastSan)}</span>` +
          `<span class="quality q-unknown">Unknown</span></div>`;
      }

      STATE.learning.data = {
        ply: moves.length, bestMove: best, bestUci: result.bestmove,
        whiteCp, evalText: scoreText,
        quality: STATE.lastQuality ? STATE.lastQuality.label : '',
        turn: turn === 'b' ? 'B' : 'W',
      };
      if (STATE.learning.on) renderCoach();
      analysisBox.innerHTML =
        `<div class="eval-row"><span class="eval-num">${escapeHtml(scoreText)}</span>` +
        `<span class="eval-text">${evalText}</span></div>` +
        winProbBarHtml(whiteCp, scoreText, getOrientation() !== 'black') +
        `<div class="best-label">BEST MOVE · ${turnName.toUpperCase()} TURN</div>` +
        `<div class="best-row"><span class="best-icon">${pieceIconUci(result.bestmove, fen)}</span>` +
        `<span class="best-move">${escapeHtml(best)}</span></div>` +
        qualityHtml + note;
      setEngineStatus('Engine: ready');
    } catch (e) {
      analysisBox.innerHTML = '<div class="eval-row"><span class="eval-num">--</span>' +
        `<span class="eval-text">Analysis failed: ${escapeHtml(String(e && e.message || e))}</span></div>`;
      setEngineStatus('Engine: error');
    }
  }

  function snapshotFen() {
    const moves = readMoves();
    const ply = moves.length;
    const fen = buildFen();
    if (fen) {
      STATE.fenByPly[ply] = fen;
      // keep memory small
      const keys = Object.keys(STATE.fenByPly).map(Number).sort((a,b)=>a-b);
      while (keys.length > 200) {
        const k = keys.shift();
        delete STATE.fenByPly[k];
      }
      STATE.lastFen = fen;
      STATE.lastPly = ply;
    }
    // Push whenever we have moves or a FEN. This ensures Python gets move updates
    // even when board FEN capture is unavailable.
    if (moves.length > 0 || fen) {
      pushStateToPython(fen, moves, ply);
    }
  }

  async function pushStateToPython(fen, moves, ply, opts = {}) {
    try {
      const rows = formatMoveRows(moves);
      const movesText = rows.map(r => `${r.moveNo}. ${r.white}${r.black ? ' ' + r.black : ''}`).join('\n').trim();
      const names = getPlayerNames();
      const gameResult = detectGameResult();
      STATE.gameResult = gameResult;
      const payload = {
        fen: fen || '',
        movesText,
        ply,
        orientation: getOrientation(),
        whiteName: names.whiteName,
        blackName: names.blackName,
        gameResult,
        source: location.href,
        ts: Date.now(),
      };
      const key = `${fen || ''}|${ply}|${movesText}|${gameResult}`;
      const now = Date.now();
      // Skip only when already connected and exact same state was sent recently.
      // A forced push (reconnect) always goes through, even for the
      // identical moves: the fresh Python process has never seen them.
      if (!opts.force && STATE._lastPushKey === key && STATE.pythonConnected && (now - (STATE._lastPushAt || 0) < 3000)) return;
      // When disconnected, retry same key at most every 2s.
      if (!opts.force && STATE._lastPushKey === key && !STATE.pythonConnected && (now - (STATE._lastPushAt || 0) < 2000)) return;
      STATE._lastPushKey = key;
      STATE._lastPushAt = now;

      let result = null;
      // Prefer background service worker (extension origin, avoids page PNA/CORS issues).
      if (typeof chrome !== 'undefined' && chrome.runtime && chrome.runtime.sendMessage) {
        try {
          result = await new Promise((resolve) => {
            let settled = false;
            const timer = setTimeout(() => {
              if (settled) return;
              settled = true;
              resolve({ ok: false, error: 'background timeout' });
            }, 3000);
            try {
              chrome.runtime.sendMessage({ type: 'PUSH_STATE', payload }, (resp) => {
                if (settled) return;
                settled = true;
                clearTimeout(timer);
                const err = chrome.runtime && chrome.runtime.lastError ? chrome.runtime.lastError.message : '';
                if (err) resolve({ ok: false, error: err });
                else resolve(resp || { ok: false, error: 'empty response' });
              });
            } catch (e) {
              if (settled) return;
              settled = true;
              clearTimeout(timer);
              resolve({ ok: false, error: String((e && e.message) || e) });
            }
          });
        } catch (e) {
          result = { ok: false, error: String((e && e.message) || e) };
        }
      }

      // Fallback: direct fetch from content script (works when PNA/CORS allows it).
      if (!result || !result.ok) {
        try {
          const res = await fetch('http://127.0.0.1:8765/api/state', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(payload),
            mode: 'cors',
          });
          if (!res.ok) throw new Error('HTTP ' + res.status);
          result = { ok: true, status: res.status };
        } catch (e) {
          if (!result) result = { ok: false, error: String((e && e.message) || e) };
          else result = { ok: false, error: (result.error ? result.error + ' | fetch: ' : '') + String((e && e.message) || e) };
        }
      }

      if (!result || !result.ok) throw new Error((result && result.error) || 'push failed');
      markPythonConnected();
    } catch (e) {
      const msg = String((e && e.message) || e);
      if (STATE.pythonEverConnected) {
        // Was up, now gone: clear stale verdicts, show reconnecting.
        markPythonDisconnected(msg);
      } else {
        STATE.pythonConnected = false;
        STATE.pythonLastError = msg;
        setPythonStatus(`Python: not connected (${msg.slice(0, 80)})`, false);
      }
      // Python app may not be running or Chrome blocked the request; retry next tick.
    }
  }

  function render() {
    const nowMs = Date.now();
    if (nowMs - STATE._lastRenderAt < 200) { scheduleArrowPosition(); return; }
    STATE._lastRenderAt = nowMs;
    const host = ensureUI();
    const root = host.shadowRoot;
    if (!root) return;
    const panel = root.querySelector('.panel');
    if (!panel || !STATE.visible) return;

    const moves = readMoves();
    const names = getPlayerNames();
    const key = moves.map(m => m.san).join('|');
    const statusEl = root.getElementById('status');
    const wrap = root.getElementById('movesWrap');
    const countEl = root.getElementById('count');

    statusEl.textContent = lastMoveInfo(moves, names);
    countEl.textContent = `${moves.length} move${moves.length === 1 ? '' : 's'}`;
    const pill = root.getElementById('livePill');
    if (pill && !pill.classList.contains('over')) {
      pill.innerHTML = `<span class="dot">●</span> LIVE · AUTO · Ply ${moves.length}`;
    }

    const changed = key !== STATE.lastMovesKey;
    if (STATE.learning.on) scheduleArrowPosition();
    if (changed) {
      if (STATE.learning.on) {
        STATE.learning.hintStage = 0;
        clearBoardArrow();
        const hintEl = root.getElementById('coachHint');
        if (hintEl) hintEl.style.display = 'none';
        const grNow = detectGameResult();
        if (grNow) { STATE.gameResult = grNow; renderCoachGameOver(grNow); }
        const goBox = root.getElementById('coachGameOver');
        const goMain = root.getElementById('coachMain');
        if (goBox && !detectGameResult()) {
          goBox.innerHTML = '';
          if (goMain) goMain.style.display = '';
        }
      }
      STATE.lastMovesKey = key;
      if (moves.length === 0) {
        wrap.innerHTML = '<div class="empty">No moves yet</div>';
      } else {
        const rows = formatMoveRows(moves);
        const lastPly = moves[moves.length - 1].ply;
        let html = '<table><thead><tr><th>#</th><th>WHITE</th><th>BLACK</th></tr></thead><tbody>';
        for (const row of rows) {
          const wClass = row.whitePly === lastPly ? 'ply last' : 'ply';
          const bClass = row.blackPly === lastPly ? 'ply last' : 'ply';
          html += `<tr>
            <td class="num">${row.moveNo}.</td>
            <td>${row.white ? `<span class="${wClass}">${pieceIconSan(row.white, true)} ${escapeHtml(row.white)}</span>` : ''}</td>
            <td>${row.black ? `<span class="${bClass}">${pieceIconSan(row.black, false)} ${escapeHtml(row.black)}</span>` : ''}</td>
          </tr>`;
        }
        html += '</tbody></table>';
        wrap.innerHTML = html;
        wrap.scrollTop = wrap.scrollHeight;
      }

      // snapshot FEN for this ply
      STATE._lastSnapshotAt = nowMs;
      snapshotFen();

      // auto-analyze on new move (lightweight)
      const ui = getUI();
      const sideSel = ui && ui.getElementById('sideSel');
      if (sideSel) {
        // auto analyze current position
        analyzeCurrentPosition(false).catch(() => {});
      }
    } else if (nowMs - STATE._lastSnapshotAt > 3000) {
      STATE._lastSnapshotAt = nowMs;
      snapshotFen();
    }
  }

  chrome.runtime.onMessage.addListener((msg, _sender, sendResponse) => {
    if (msg && msg.type === 'GET_BOARD') {
      try { sendResponse(readBoard()); } catch (e) { sendResponse({ ok: false, error: String((e && e.message) || e) }); }
      return true;
    }
    if (msg && msg.type === 'PING') {
      sendResponse({ ok: true });
      return true;
    }
  });

  function start() {
    ensureUI();
    render();
    requestPageFen();

    const obs = new MutationObserver(() => {
      if (start._raf) cancelAnimationFrame(start._raf);
      start._raf = requestAnimationFrame(() => {
        requestPageFen();
        render();
      });
    });
    obs.observe(document.documentElement, { childList: true, subtree: true, characterData: true });

    setInterval(() => { requestPageFen(); render(); }, 1000);
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', start);
  } else {
    start();
  }
})();
