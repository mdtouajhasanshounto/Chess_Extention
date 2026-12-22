from __future__ import annotations

import hashlib
import io
import json
import math
import os
import re
import sqlite3
import sys
import traceback
import threading
import time
from datetime import datetime, timedelta, timezone
from urllib.parse import parse_qs, urlparse
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any


def _bootstrap_chess_project() -> Path:
    """Allow running this file from the extension folder.

    Prefers bundled/local engine (self-contained folder). Falls back to the
    main D:\CHESS project only when bundled engine is missing.
    """
    here = Path(__file__).resolve().parent
    # Self-contained package: engine/ folder shipped next to this script.
    if (here / "engine" / "stockfish_engine.py").exists():
        if str(here) not in sys.path:
            sys.path.insert(0, str(here))
        return here

    candidates = [
        here,
        here.parent,
        Path(r"D:\CHESS"),
    ]
    for base in candidates:
        if (base / "app" / "engine" / "stockfish_engine.py").exists():
            if str(base) not in sys.path:
                sys.path.insert(0, str(base))
            return base
    fallback = Path(r"D:\CHESS")
    if str(fallback) not in sys.path:
        sys.path.insert(0, str(fallback))
    return fallback

CHESS_PROJECT_ROOT = _bootstrap_chess_project()

# --- crash safety: never let a slot/handler exception kill the GUI ---
ERROR_LOG_PATH = Path(__file__).resolve().parent / "chess_ai_error.log"
_error_log_lock = threading.Lock()

def log_error(context: str, exc: BaseException | None = None) -> None:
    """Append traceback to chess_ai_error.log beside this script."""
    try:
        with _error_log_lock:
            with open(ERROR_LOG_PATH, "a", encoding="utf-8") as fh:
                fh.write(f"\n[{datetime.now().isoformat(timespec='seconds')}] {context}\n")
                if exc is not None:
                    fh.write("".join(traceback.format_exception(
                        type(exc), exc, exc.__traceback__)))
    except Exception:
        pass

def safe_slot(fn):
    """Wrap a Qt slot: log + status message instead of crashing."""
    def wrapper(self, *args, **kwargs):
        try:
            return fn(self, *args, **kwargs)
        except Exception as exc:  # noqa: BLE001 - GUI must survive
            log_error(f"slot {fn.__name__}", exc)
            try:
                self.status.setText(
                    f"সমস্যা হয়েছে ({fn.__name__}) — chess_ai_error.log দেখো")
            except Exception:
                pass
            return None
    wrapper.__name__ = fn.__name__
    return wrapper

def _install_excepthooks() -> None:
    prev = sys.excepthook
    def hook(exc_type, exc, tb):
        log_error("uncaught", exc)
        try:
            prev(exc_type, exc, tb)
        except Exception:
            pass
    sys.excepthook = hook
    def thread_hook(args):
        log_error(f"thread {args.thread.name if args.thread else '?'}",
                  args.exc_value)
    threading.excepthook = thread_hook

from PySide6.QtCore import Qt, QObject, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QGuiApplication, QPainter
from PySide6.QtWidgets import (
    QApplication,
    QComboBox,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QMainWindow,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

import chess
import chess.pgn

# Prefer bundled engine inside this folder (self-contained package).
# Fall back to D:\CHESS app.engine for the old project workflow.
try:
    from engine.stockfish_config import StockfishConfig
    from engine.stockfish_engine import EngineAnalysisResult, StockfishEngine
except Exception:
    from app.engine.stockfish_config import StockfishConfig
    from app.engine.stockfish_engine import EngineAnalysisResult, StockfishEngine


HOST = "127.0.0.1"
PORT = 8765

QUALITY_COLORS = {
    "Best": "#56d364",
    "Good": "#a5d64c",
    "Inaccuracy": "#e3b341",
    "Mistake": "#ff9b4a",
    "Blunder": "#ff6b6b",
}

# ---------------------------------------------------------------- UI theme
# Cream background, near-black numbered cards, red-orange accent.
# Text-only narrow panel that docks at the right edge of the screen so it
# never covers the Chess.com board. Widths/heights are locked so the UI
# does not shift left/right or jump when moves change.
UI_CREAM = "#f2e7d3"
UI_CREAM_LIGHT = "#fff8ec"
UI_INK = "#171310"
UI_INK_SOFT = "#2b231c"
UI_LINE = "#3a2f24"
UI_TEXT_ON_DARK = "#f6ead6"
UI_MUTED_ON_DARK = "#b7a68c"
UI_MUTED_ON_CREAM = "#6d5c46"
UI_ACCENT = "#ff5a26"
UI_ACCENT_SOFT = "#ff8a4c"
UI_GREEN = "#58d68a"
UI_PANEL_WIDTH = 440
UI_SCROLLBAR_WIDTH = 14

QUALITY_CHIP_COLORS = {
    "Best": ("#2f9e63", "#ffffff"),
    "Good": ("#7fa650", "#ffffff"),
    "Inaccuracy": ("#e3aa1e", "#2a1e00"),
    "Mistake": ("#e07a2f", "#ffffff"),
    "Blunder": ("#d94a4a", "#ffffff"),
    "Unknown": ("#5a4f47", "#ffffff"),
    "?": ("#5a4f47", "#ffffff"),
}

# Piece icons: white = outline glyph, black = filled glyph.
PIECE_ICONS = {
    "K": ("♔", "♚"),
    "Q": ("♕", "♛"),
    "R": ("♖", "♜"),
    "B": ("♗", "♝"),
    "N": ("♘", "♞"),
    "P": ("♙", "♟"),
}


def piece_icon(san: str, side: str) -> str:
    """Icon of the piece that moves in a SAN move, e.g. Nf6 -> black knight.

    SAN starts with the piece letter (K/Q/R/B/N); pawn moves start with a
    file letter (a-h) and castling with O. Side is "White"/"Black" (or W/B).
    """
    token = normalize_san_token(str(san or ""))
    if token.startswith(("O-O", "0-0")):
        piece = "K"
    elif token and token[0] in "KQRBN":
        piece = token[0]
    else:
        piece = "P"
    white_icon, black_icon = PIECE_ICONS[piece]
    return white_icon if str(side).lower().startswith("w") else black_icon


def move_with_icon(san: str, side: str) -> str:
    return f"{piece_icon(san, side)} {san}"


def _ui_label(text: str, style: str = "", wrap: bool = False) -> QLabel:
    label = QLabel(text)
    label.setWordWrap(wrap)
    if style:
        label.setStyleSheet(style)
    return label


def _ui_card(number: str, title: str) -> tuple[QFrame, QVBoxLayout]:
    """Near-black rounded card with an orange number and a small label."""
    frame = QFrame()
    frame.setObjectName("card")
    layout = QVBoxLayout(frame)
    layout.setContentsMargins(14, 10, 14, 11)
    layout.setSpacing(6)
    head = QHBoxLayout()
    head.setSpacing(8)
    head.addWidget(_ui_label(
        number,
        f"color:{UI_ACCENT}; font-family:Consolas; font-size:12px;"
        " font-weight:800;",
    ))
    head.addWidget(_ui_label(
        title.upper(),
        f"color:{UI_MUTED_ON_DARK}; font-family:Consolas; font-size:10px;"
        " font-weight:700; letter-spacing:2px;",
    ))
    head.addStretch(1)
    layout.addLayout(head)
    return frame, layout


def _style_ui_table(table: QTableWidget) -> None:
    table.verticalHeader().setVisible(False)
    table.setSelectionBehavior(QTableWidget.SelectRows)
    table.setEditTriggers(QTableWidget.NoEditTriggers)
    table.setShowGrid(False)
    table.setFocusPolicy(Qt.NoFocus)
    table.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
    table.setStyleSheet(
        f"""
        QTableWidget {{
            background: transparent;
            color: {UI_TEXT_ON_DARK};
            border: none;
            font-size: 13px;
        }}
        QTableWidget::item {{
            border-bottom: 1px solid {UI_INK_SOFT};
            padding: 4px 5px;
        }}
        QTableWidget::item:selected {{
            background: {UI_INK_SOFT};
            color: {UI_TEXT_ON_DARK};
        }}
        QHeaderView {{ background: transparent; border: none; }}
        QHeaderView::section {{
            background: {UI_INK};
            color: {UI_MUTED_ON_DARK};
            border: none;
            border-bottom: 1px solid {UI_LINE};
            padding: 4px 5px;
            font-family: Consolas;
            font-size: 10px;
            font-weight: 700;
        }}
        QScrollBar:vertical {{
            background: {UI_INK_SOFT};
            width: {UI_SCROLLBAR_WIDTH}px;
            margin: 0;
            border-radius: 7px;
        }}
        QScrollBar::handle:vertical {{
            background: {UI_ACCENT};
            border-radius: 7px;
            min-height: 36px;
        }}
        QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{
            height: 0;
        }}
        """
    )


class EvalBar(QWidget):
    """Black share on the left, cream on the right, orange divider."""

    def __init__(self) -> None:
        super().__init__()
        self.setFixedHeight(14)
        self._white_share = 0.5

    def set_eval_cp(self, cp: int | None) -> None:
        if cp is None:
            self._white_share = 0.5
        else:
            clamped = max(-1500, min(1500, cp))
            self._white_share = 1.0 / (1.0 + math.exp(-0.00368208 * clamped))
        self.update()

    def paintEvent(self, _event) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        rect = self.rect()
        radius = rect.height() / 2
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(UI_CREAM_LIGHT))
        painter.drawRoundedRect(rect, radius, radius)
        black_width = int(rect.width() * (1.0 - self._white_share))
        if black_width > 0:
            painter.setBrush(QColor("#000000"))
            painter.save()
            painter.setClipRect(0, 0, black_width, rect.height())
            painter.drawRoundedRect(rect, radius, radius)
            painter.restore()
        painter.setBrush(QColor(UI_ACCENT))
        painter.drawRect(black_width - 1, 0, 3, rect.height())
        painter.end()


def classify_move(prev_cp: int | None, curr_cp: int | None, moved_by_white: bool) -> str:
    if prev_cp is None or curr_cp is None:
        return "Unknown"
    # Cap mate scores (+-100000) so forced-mate sequences are not all
    # labelled Blunder and a mate-delivering move is not punished.
    prev_cp = max(-1500, min(1500, prev_cp))
    curr_cp = max(-1500, min(1500, curr_cp))
    loss = (prev_cp - curr_cp) if moved_by_white else (curr_cp - prev_cp)
    loss = max(0, loss)
    if loss <= 20:
        return "Best"
    if loss <= 60:
        return "Good"
    if loss <= 120:
        return "Inaccuracy"
    if loss <= 250:
        return "Mistake"
    return "Blunder"


def score_to_white_cp(result: EngineAnalysisResult | None) -> int | None:
    if result is None or result.best_line is None:
        return None
    line = result.best_line
    if line.mate is not None:
        return 100000 - line.mate * 100 if line.mate > 0 else -100000 - line.mate * 100
    return line.score_cp


PIECE_PREFIXES = ("N", "B", "R", "Q", "K")


def normalize_san_token(token: str) -> str:
    t = str(token or "").strip()
    t = re.sub(r"^\d+\.{1,3}\s*", "", t)
    t = re.sub(r"[!?]+$", "", t)
    t = t.replace("0-0-0", "O-O-O").replace("0-0", "O-O")
    return t


def parse_moves_text(moves_text: str) -> list[str]:
    text = moves_text.strip()
    text = re.sub(r"\d+\.{1,3}\s*", " ", text)
    text = re.sub(r"\(.*?\)", " ", text)
    text = re.sub(r"\b(1-0|0-1|1/2-1/2|\*)\b", " ", text)
    return [normalize_san_token(t) for t in re.split(r"\s+", text.strip()) if t]


def legal_candidates(board: chess.Board, token: str) -> list[chess.Move]:
    """Parse SAN tolerating missing figurine letters from Chess.com DOM.

    Chess.com renders piece figurines as icons, so textContent can produce
    "g5" instead of "Bg5", "xe4" instead of "Nxe4", etc.
    """
    t = normalize_san_token(token)
    if not t or t in {"1-0", "0-1", "1/2-1/2", "*"}:
        return []

    out: list[chess.Move] = []
    seen: set[str] = set()

    def add(move: chess.Move | None) -> None:
        if move is None:
            return
        try:
            if move not in board.legal_moves:
                return
        except Exception:
            return
        key = move.uci()
        if key not in seen:
            seen.add(key)
            out.append(move)

    # exact SAN / UCI first
    try:
        add(board.parse_san(t))
    except Exception:
        pass
    try:
        add(board.parse_uci(t))
    except Exception:
        pass

    # If the piece letter was swallowed by an icon, try KQRBN prefixes too.
    # Keep exact pawn moves as candidates; target-FEN matching disambiguates.
    if t.startswith("O-O"):
        return out
    if not re.match(r"^[KQRBN]", t):
        for prefix in PIECE_PREFIXES:
            try:
                add(board.parse_san(prefix + t))
            except Exception:
                pass
    return out


def fens_from_moves(moves_text: str, target_fen: str = "") -> tuple[list[str], list[str]]:
    """Return FEN after every ply + SAN list.

    Uses a small beam search when figurine letters are missing and disambiguates
    by matching the target FEN captured from the page when available.
    """
    tokens = parse_moves_text(moves_text)
    paths: list[tuple[chess.Board, list[str], list[str]]] = [(chess.Board(), [], [])]

    for token in tokens:
        next_paths: list[tuple[chess.Board, list[str], list[str]]] = []
        for board, sans, fens in paths:
            cands = legal_candidates(board, token)
            if not cands:
                # keep path alive; a malformed token should not drop the game
                next_paths.append((board, sans, fens))
                continue
            for move in cands:
                san_text = board.san(move)  # must be generated before push
                nb = board.copy()
                nb.push(move)
                next_paths.append((nb, sans + [san_text], fens + [nb.fen()]))

        # dedupe and cap beam
        deduped: dict[tuple[str, ...], tuple[chess.Board, list[str], list[str]]] = {}
        for board, sans, fens in next_paths:
            key = tuple(fens)
            if key not in deduped:
                deduped[key] = (board, sans, fens)
        paths = sorted(deduped.values(), key=lambda p: len(p[2]), reverse=True)[:64]
        if not paths:
            paths = [(chess.Board(), [], [])]

    target_board: chess.Board | None = None
    if target_fen:
        try:
            target_board = chess.Board(target_fen)
        except Exception:
            target_board = None

    def score(path: tuple[chess.Board, list[str], list[str]]) -> tuple[int, int]:
        board, _sans, fens = path
        match = 0
        if target_board is not None:
            match = int(board.board_fen() == target_board.board_fen() and board.turn == target_board.turn)
        return (match, len(fens))

    board, sans, fens = max(paths, key=score)
    return fens, sans


def fen_from_moves(moves_text: str, target_fen: str = "") -> tuple[str, int]:
    fens, _ = fens_from_moves(moves_text, target_fen)
    return (fens[-1] if fens else chess.Board().fen()), len(fens)


@dataclass
class BrowserState:
    fen: str = ""
    moves_text: str = ""
    ply: int = 0
    source: str = ""
    updated_at: float = 0.0
    orientation: str = "white"
    white_name: str = "White"
    black_name: str = "Black"
    game_result: str = ""  # e.g. "You Won! by checkmate" from extension


# ------------------------------------------------------------- Game archive
# SHANTO CHESS AI Phase 1: every finished live game (and imported PGN)
# is stored in a local SQLite database beside this script, so the web
# dashboard can list/search/review past games. All DB work is short and
# lock-guarded; failures are swallowed so archiving can never break
# live analysis, learning mode, or the engine watchdog.

OPENING_TABLE: list[tuple[tuple[str, ...], str, str]] = [
    (("e4", "c5", "Nf3", "d6", "d4"), "Sicilian Defense", "B50"),
    (("e4", "c5", "Nf3", "Nc6"), "Sicilian Defense", "B30"),
    (("e4", "c5", "c3"), "Sicilian Defense: Alapin", "B22"),
    (("e4", "c5"), "Sicilian Defense", "B20"),
    (("e4", "e6", "d4", "d5"), "French Defense", "C00"),
    (("e4", "e6"), "French Defense", "C00"),
    (("e4", "c6", "d4", "d5"), "Caro-Kann Defense", "B12"),
    (("e4", "c6"), "Caro-Kann Defense", "B10"),
    (("e4", "d5"), "Scandinavian Defense", "B01"),
    (("e4", "d6", "d4", "Nf6", "Nc3", "g6"), "Pirc Defense", "B07"),
    (("e4", "g6"), "Modern Defense", "B06"),
    (("e4", "e5", "Nc3", "Nf6", "f4"), "Vienna Gambit", "C29"),
    (("e4", "e5", "Nc3"), "Vienna Game", "C25"),
    (("e4", "e5", "Bc4", "Nf6"), "Bishop's Opening", "C24"),
    (("e4", "e5", "Bc4"), "Bishop's Opening", "C23"),
    (("e4", "e5", "Nf3", "Nc6", "Bb5", "a6"), "Ruy Lopez", "C60"),
    (("e4", "e5", "Nf3", "Nc6", "Bb5"), "Ruy Lopez", "C60"),
    (("e4", "e5", "Nf3", "Nc6", "Bc4", "Bc5"), "Italian Game: Giuoco Piano", "C50"),
    (("e4", "e5", "Nf3", "Nc6", "Bc4", "Nf6"), "Italian Game: Two Knights", "C55"),
    (("e4", "e5", "Nf3", "Nc6", "Bc4"), "Italian Game", "C50"),
    (("e4", "e5", "Nf3", "d6"), "Philidor Defense", "C41"),
    (("e4", "e5", "Nf3", "Nf6"), "Petrov's Defense", "C42"),
    (("e4", "e5", "f4"), "King's Gambit", "C30"),
    (("e4", "e5"), "King's Pawn Opening", "C20"),
    (("d4", "d5", "c4", "e6"), "Queen's Gambit Declined", "D30"),
    (("d4", "d5", "c4", "dxc4"), "Queen's Gambit Accepted", "D20"),
    (("d4", "d5", "c4", "c6"), "Slav Defense", "D10"),
    (("d4", "d5", "c4"), "Queen's Gambit", "D06"),
    (("d4", "Nf6", "c4", "g6"), "King's Indian Defense", "E60"),
    (("d4", "Nf6", "c4", "e6", "Nc3", "Bb4"), "Nimzo-Indian Defense", "E20"),
    (("d4", "Nf6", "Bf4"), "London System", "D02"),
    (("d4", "d5", "Bf4"), "London System", "D02"),
    (("d4", "f5"), "Dutch Defense", "A80"),
    (("d4", "Nf6"), "Indian Defense", "A45"),
    (("d4", "d5"), "Queen's Pawn Game", "D00"),
    (("c4",), "English Opening", "A10"),
    (("Nf3",), "Reti Opening", "A04"),
    (("g3",), "King's Fianchetto Opening", "A00"),
    (("b3",), "Larsen's Opening", "A01"),
    (("f4",), "Bird's Opening", "A02"),
]


def detect_opening(sans: list[str]) -> tuple[str, str]:
    """(opening name, ECO) from the first moves; longest prefix wins."""
    clean = [re.sub(r"[+#?!]+$", "", s) for s in sans[:8]]
    best: tuple[int, str, str] | None = None
    for prefix, name, eco in OPENING_TABLE:
        if len(prefix) <= len(clean) and tuple(clean[:len(prefix)]) == prefix:
            if best is None or len(prefix) > best[0]:
                best = (len(prefix), name, eco)
    if best is None:
        return "Unknown", ""
    return best[1], best[2]


def _game_fingerprint(moves_key: str, white: str, black: str,
                      result: str) -> str:
    raw = f"{moves_key}|{white.strip().lower()}|{black.strip().lower()}|{result}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


class GameArchive:
    """SQLite store of finished games (Phase 1). Thread-safe, short writes."""

    def __init__(self, db_path: str | Path) -> None:
        # LAZY: no disk/SQLite work at construction (GUI startup must be
        # instant; a locked/slow DB previously froze the window before
        # it even showed). Connection opens on first real use, which is
        # always a background/HTTP thread or the archive worker.
        self.db_path = str(db_path)
        self._lock = threading.Lock()
        self._conn: sqlite3.Connection | None = None
        self._init_failed = False

    def _ensure_conn(self) -> sqlite3.Connection | None:
        if self._conn is not None or self._init_failed:
            return self._conn
        with self._lock:
            if self._conn is not None or self._init_failed:
                return self._conn
            try:
                conn = sqlite3.connect(
                    self.db_path, check_same_thread=False, timeout=1.0)
                conn.row_factory = sqlite3.Row
                conn.execute("PRAGMA busy_timeout=1000")
                conn.execute("PRAGMA journal_mode=WAL")
                conn.execute("PRAGMA synchronous=NORMAL")
                conn.execute(
                    """
                    CREATE TABLE IF NOT EXISTS games (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        fingerprint TEXT UNIQUE NOT NULL,
                        white TEXT, black TEXT, opponent TEXT,
                        user_side TEXT, result TEXT, date_iso TEXT,
                        time_control TEXT, opening TEXT, eco TEXT,
                        moves_count INTEGER, pgn TEXT,
                        accuracy REAL, source TEXT,
                        analyzed INTEGER DEFAULT 0, created_at TEXT
                    )
                    """)
                conn.execute(
                    """
                    CREATE TABLE IF NOT EXISTS game_moves (
                        game_id INTEGER NOT NULL,
                        ply INTEGER NOT NULL,
                        side TEXT, is_user INTEGER DEFAULT 0,
                        san TEXT, quality TEXT, category TEXT,
                        cp_loss INTEGER, phase TEXT,
                        fen_before TEXT, best_uci TEXT,
                        best_san TEXT, explanation TEXT,
                        PRIMARY KEY (game_id, ply)
                    )
                    """)
                conn.execute(
                    "CREATE INDEX IF NOT EXISTS idx_game_moves_user"
                    " ON game_moves(is_user, quality)")
                # Phase 3+ migration: puzzle fields on existing DBs.
                existing = {r[1] for r in conn.execute(
                    "PRAGMA table_info(game_moves)")}
                for col in ("fen_before", "best_uci", "best_san",
                            "explanation"):
                    if col not in existing:
                        conn.execute(
                            f"ALTER TABLE game_moves ADD COLUMN {col} TEXT")
                conn.execute(
                    """
                    CREATE TABLE IF NOT EXISTS puzzle_progress (
                        puzzle_key TEXT PRIMARY KEY,
                        attempts INTEGER DEFAULT 0,
                        correct INTEGER DEFAULT 0,
                        streak INTEGER DEFAULT 0,
                        due_date TEXT, last_attempt TEXT
                    )
                    """)
                conn.commit()
                self._conn = conn
            except Exception as exc:
                self._init_failed = True
                self._conn = None
                log_error("archive db init", exc)
            return self._conn

    @property
    def available(self) -> bool:
        return not self._init_failed

    def save_game(self, *, fingerprint: str, white: str, black: str,
                  opponent: str, user_side: str, result: str,
                  date_iso: str, time_control: str, opening: str, eco: str,
                  moves_count: int, pgn: str, source: str,
                  accuracy: float | None = None,
                  analyzed: int = 0) -> tuple[int | None, bool]:
        """Insert once per fingerprint. Returns (id, inserted?)."""
        if self._ensure_conn() is None:
            return None, False
        now = datetime.now(timezone.utc).isoformat()
        try:
            with self._lock:
                cur = self._conn.execute(
                    "INSERT OR IGNORE INTO games (fingerprint, white, black,"
                    " opponent, user_side, result, date_iso, time_control,"
                    " opening, eco, moves_count, pgn, accuracy, source,"
                    " analyzed, created_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (fingerprint, white, black, opponent, user_side, result,
                     date_iso, time_control, opening, eco, moves_count, pgn,
                     accuracy, source, analyzed, now))
                inserted = cur.rowcount > 0
                if not inserted and (accuracy is not None or analyzed):
                    self._conn.execute(
                        "UPDATE games SET accuracy=COALESCE(?, accuracy),"
                        " analyzed=MAX(analyzed, ?) WHERE fingerprint=?",
                        (accuracy, analyzed, fingerprint))
                row = self._conn.execute(
                    "SELECT id FROM games WHERE fingerprint=?",
                    (fingerprint,)).fetchone()
                self._conn.commit()
                return (int(row["id"]) if row else None), inserted
        except Exception:
            return None, False

    def update_accuracy(self, fingerprint: str,
                        accuracy: float | None) -> None:
        if accuracy is None or self._ensure_conn() is None:
            return
        try:
            with self._lock:
                self._conn.execute(
                    "UPDATE games SET accuracy=?, analyzed=1"
                    " WHERE fingerprint=?", (accuracy, fingerprint))
                self._conn.commit()
        except Exception:
            pass

    @staticmethod
    def _row_to_game(row: sqlite3.Row, *, with_pgn: bool = False) -> dict[str, Any]:
        game = {
            "id": int(row["id"]),
            "white": row["white"] or "White",
            "black": row["black"] or "Black",
            "opponent": row["opponent"] or "",
            "userSide": row["user_side"] or "W",
            "result": row["result"] or "*",
            "date": row["date_iso"] or "",
            "timeControl": row["time_control"] or "",
            "opening": row["opening"] or "Unknown",
            "eco": row["eco"] or "",
            "moves": int(row["moves_count"] or 0),
            "accuracy": row["accuracy"],
            "source": row["source"] or "",
            "analyzed": bool(row["analyzed"]),
        }
        if with_pgn:
            game["pgn"] = row["pgn"] or ""
        return game

    def list_games(self, *, q: str = "", result_filter: str = "all",
                   color: str = "all", limit: int = 100) -> dict[str, Any]:
        if self._ensure_conn() is None:
            return {"ok": False, "error": "Archive database খোলা যায়নি।"}
        limit = max(1, min(500, int(limit or 100)))
        clauses: list[str] = []
        params: list[Any] = []
        if q.strip():
            like = f"%{q.strip()}%"
            clauses.append("(white LIKE ? OR black LIKE ? OR opponent LIKE ?"
                           " OR opening LIKE ?)")
            params += [like, like, like, like]
        if color in ("W", "B"):
            clauses.append("user_side=?")
            params.append(color)
        # win/loss are from the user's perspective.
        if result_filter == "win":
            clauses.append("((user_side='W' AND result='1-0')"
                           " OR (user_side='B' AND result='0-1'))")
        elif result_filter == "loss":
            clauses.append("((user_side='W' AND result='0-1')"
                           " OR (user_side='B' AND result='1-0'))")
        elif result_filter == "draw":
            clauses.append("result='1/2-1/2'")
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        try:
            with self._lock:
                rows = self._conn.execute(
                    f"SELECT * FROM games {where}"
                    " ORDER BY date_iso DESC, id DESC LIMIT ?",
                    (*params, limit)).fetchall()
                agg = self._conn.execute(
                    "SELECT COUNT(*) AS total,"
                    " SUM(CASE WHEN (user_side='W' AND result='1-0')"
                    "  OR (user_side='B' AND result='0-1') THEN 1 ELSE 0 END) AS wins,"
                    " SUM(CASE WHEN result='1/2-1/2' THEN 1 ELSE 0 END) AS draws,"
                    " SUM(CASE WHEN (user_side='W' AND result='0-1')"
                    "  OR (user_side='B' AND result='1-0') THEN 1 ELSE 0 END) AS losses,"
                    " AVG(accuracy) AS avg_acc FROM games").fetchone()
        except Exception as exc:
            return {"ok": False, "error": str(exc)}
        total = int(agg["total"] or 0)
        wins = int(agg["wins"] or 0)
        return {
            "ok": True,
            "games": [self._row_to_game(r) for r in rows],
            "stats": {
                "total": total,
                "wins": wins,
                "draws": int(agg["draws"] or 0),
                "losses": int(agg["losses"] or 0),
                "avgAccuracy": (round(float(agg["avg_acc"]), 1)
                                if agg["avg_acc"] is not None else None),
                "winRate": round(100.0 * wins / total, 1) if total else None,
            },
        }

    def get_game(self, game_id: int) -> dict[str, Any]:
        if self._ensure_conn() is None:
            return {"ok": False, "error": "Archive database খোলা যায়নি।"}
        try:
            with self._lock:
                row = self._conn.execute(
                    "SELECT * FROM games WHERE id=?", (game_id,)).fetchone()
        except Exception as exc:
            return {"ok": False, "error": str(exc)}
        if row is None:
            return {"ok": False, "error": "Game পাওয়া যায়নি।"}
        return {"ok": True, "game": self._row_to_game(row, with_pgn=True)}

    def delete_game(self, game_id: int) -> dict[str, Any]:
        if self._ensure_conn() is None:
            return {"ok": False, "error": "Archive database খোলা যায়নি।"}
        try:
            with self._lock:
                self._conn.execute(
                    "DELETE FROM game_moves WHERE game_id=?", (game_id,))
                self._conn.execute(
                    "DELETE FROM puzzle_progress WHERE puzzle_key LIKE ?",
                    (f"{int(game_id)}:%",))
                cur = self._conn.execute(
                    "DELETE FROM games WHERE id=?", (game_id,))
                self._conn.commit()
                return {"ok": cur.rowcount > 0}
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    # ------------------------------------------------ Phase 2: weaknesses
    WEAKNESS_LABELS = {
        "hung-piece": "Piece Hanging",
        "missed-capture": "Missed Free Piece",
        "missed-mate": "Missed Mate",
        "allowed-mate": "Allowed Mate",
    }
    BAD_QUALITIES = ("Inaccuracy", "Mistake", "Miss", "Blunder")
    ALL_QUALITIES = ("Brilliant", "Great", "Best", "Excellent", "Good",
                     "Book", "Inaccuracy", "Mistake", "Miss", "Blunder")
    _COACH_TIPS = {
        "hung-piece": "চাল দেওয়ার আগে দেখো তোমার piece-টা কেউ ফ্রি খেতে পারে কিনা।",
        "missed-capture": "প্রতিপক্ষের অরক্ষিত piece খুঁজে বের করার অভ্যাস করো।",
        "missed-mate": "Check দেওয়ার সুযোগগুলো আগে খুঁজো, mate হাতছাড়া কোরো না।",
        "allowed-mate": "নিজের রাজার চারপাশের ঘরগুলো নিরাপদ রাখো, back rank খেয়াল করো।",
    }

    def find_by_fingerprint(self, fingerprint: str) -> dict[str, Any] | None:
        if self._ensure_conn() is None:
            return None
        try:
            with self._lock:
                row = self._conn.execute(
                    "SELECT * FROM games WHERE fingerprint=?",
                    (fingerprint,)).fetchone()
            return self._row_to_game(row, with_pgn=True) if row else None
        except Exception:
            return None

    def store_game_moves(self, game_id: int, rows: list[dict[str, Any]],
                         user_side: str,
                         accuracy: float | None = None) -> bool:
        """Replace a game's classified moves (dedupe by game_id)."""
        if not game_id or not rows or self._ensure_conn() is None:
            return False
        try:
            with self._lock:
                exists = self._conn.execute(
                    "SELECT id FROM games WHERE id=?",
                    (int(game_id),)).fetchone()
                if exists is None:
                    return False
                self._conn.execute(
                    "DELETE FROM game_moves WHERE game_id=?", (int(game_id),))
                self._conn.executemany(
                    "INSERT OR REPLACE INTO game_moves (game_id, ply, side,"
                    " is_user, san, quality, category, cp_loss, phase,"
                    " fen_before, best_uci, best_san, explanation)"
                    " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    [(int(game_id), int(r.get("index") or 0),
                      str(r.get("side") or ""),
                      1 if str(r.get("side") or "") == user_side else 0,
                      str(r.get("san") or ""), str(r.get("quality") or ""),
                      str(r.get("category") or ""),
                      int(r.get("cpLoss") or 0),
                      str(r.get("phase") or
                          ("opening" if int(r.get("index") or 0) <= 16
                           else "middlegame")),
                      str(r.get("fenBefore") or r.get("fen_before") or ""),
                      str(r.get("bestUci") or r.get("best_uci") or ""),
                      str(r.get("bestMove") or r.get("best_san") or ""),
                      str(r.get("explanation") or ""))
                     for r in rows])
                self._conn.execute(
                    "UPDATE games SET analyzed=1,"
                    " accuracy=COALESCE(?, accuracy) WHERE id=?",
                    (accuracy, int(game_id)))
                self._conn.commit()
                return True
        except Exception as exc:
            log_error("store game moves", exc)
            return False

    @classmethod
    def _weakness_key_label(cls, category: str, quality: str) -> tuple[str, str]:
        if category in cls.WEAKNESS_LABELS:
            return category, cls.WEAKNESS_LABELS[category]
        return quality.lower(), quality

    def _weakness_data(self) -> dict[str, Any] | None:
        if self._ensure_conn() is None:
            return None
        bad = ",".join("?" * len(self.BAD_QUALITIES))
        try:
            with self._lock:
                total = self._conn.execute(
                    "SELECT COUNT(*) AS n FROM games").fetchone()["n"]
                analyzed = self._conn.execute(
                    "SELECT COUNT(DISTINCT game_id) AS n FROM game_moves"
                ).fetchone()["n"]
                weak_rows = self._conn.execute(
                    "SELECT gm.*, g.opponent, g.date_iso FROM game_moves gm"
                    " JOIN games g ON g.id=gm.game_id"
                    f" WHERE gm.is_user=1 AND gm.quality IN ({bad})"
                    " ORDER BY gm.cp_loss DESC",
                    self.BAD_QUALITIES).fetchall()
                quality_rows = self._conn.execute(
                    "SELECT quality, COUNT(*) AS n FROM game_moves"
                    " WHERE is_user=1 GROUP BY quality").fetchall()
                trend_rows = self._conn.execute(
                    "SELECT g.id, g.date_iso, g.accuracy,"
                    " SUM(CASE WHEN gm.is_user=1 AND gm.quality IN"
                    f" ({bad}) THEN 1 ELSE 0 END) AS mistakes"
                    " FROM games g JOIN game_moves gm ON gm.game_id=g.id"
                    " GROUP BY g.id ORDER BY g.date_iso ASC, g.id ASC",
                    self.BAD_QUALITIES).fetchall()
        except Exception as exc:
            log_error("weaknesses query", exc)
            return None
        cats: dict[str, dict[str, Any]] = {}
        phases = {"opening": 0, "middlegame": 0, "endgame": 0}
        by_color = {"W": 0, "B": 0}
        for r in weak_rows:
            key, label = self._weakness_key_label(r["category"] or "",
                                                  r["quality"] or "")
            cat = cats.setdefault(key, {
                "key": key, "label": label, "count": 0,
                "_games": set(), "_cp": 0, "examples": []})
            cat["count"] += 1
            cat["_games"].add(int(r["game_id"]))
            cat["_cp"] += int(r["cp_loss"] or 0)
            if len(cat["examples"]) < 3:
                cat["examples"].append({
                    "gameId": int(r["game_id"]),
                    "opponent": r["opponent"] or "",
                    "date": r["date_iso"] or "",
                    "moveNo": (int(r["ply"]) + 1) // 2,
                    "san": r["san"] or "", "quality": r["quality"] or "",
                    "cpLoss": int(r["cp_loss"] or 0)})
            if r["phase"] in phases:
                phases[r["phase"]] += 1
            if r["side"] in by_color:
                by_color[r["side"]] += 1
        categories = []
        for cat in sorted(cats.values(),
                          key=lambda c: (-c["count"], -c["_cp"])):
            categories.append({
                "key": cat["key"], "label": cat["label"],
                "count": cat["count"], "games": len(cat["_games"]),
                "avgCpLoss": round(cat["_cp"] / cat["count"])
                if cat["count"] else 0,
                "examples": cat["examples"]})
        quality_counts = {q: 0 for q in self.ALL_QUALITIES}
        for r in quality_rows:
            if r["quality"] in quality_counts:
                quality_counts[r["quality"]] = int(r["n"] or 0)
        trend = [{"date": r["date_iso"] or "", "gameId": int(r["id"]),
                  "accuracy": r["accuracy"],
                  "mistakes": int(r["mistakes"] or 0),
                  "mistakesPerGame": int(r["mistakes"] or 0)}
                 for r in trend_rows][-50:]
        if not analyzed:
            insight = ("এখনো কোনো game analyze হয়নি — একটা game শেষ করে "
                       "Review খুললেই তোমার দুর্বলতাগুলো এখানে দেখা যাবে।")
        elif categories:
            top = categories[0]
            tip = self._COACH_TIPS.get(
                top["key"],
                "চাল দেওয়ার আগে প্রতিপক্ষের check, capture আর threat দেখে নাও।")
            insight = (f"তোমার সবচেয়ে বড় দুর্বলতা {top['label']} — "
                       f"{top['games']}টা game-এ {top['count']}বার হয়েছে। {tip}")
        else:
            insight = ("দারুণ! Analyze করা game-গুলোতে বড় ভুল প্রায় নেই — "
                       "এভাবেই চালিয়ে যাও।")
        return {
            "totalGames": int(total or 0),
            "analyzedGames": int(analyzed or 0),
            "categories": categories,
            "phases": phases,
            "byColor": by_color,
            "qualityCounts": quality_counts,
            "coachInsight": insight,
            "trend": trend,
        }

    def weaknesses(self) -> dict[str, Any]:
        data = self._weakness_data()
        if data is None:
            return {"ok": False, "error": "Archive database খোলা যায়নি।"}
        return {"ok": True, **data}

    def dashboard(self) -> dict[str, Any]:
        data = self._weakness_data()
        listed = self.list_games(limit=50)
        if data is None or not listed.get("ok"):
            return {"ok": False, "error": "Archive database খোলা যায়নি।"}
        recent = [{"date": g["date"], "gameId": g["id"],
                   "opponent": g["opponent"], "accuracy": g["accuracy"]}
                  for g in reversed(listed["games"])
                  if g["accuracy"] is not None][-20:]
        return {
            "ok": True,
            "stats": listed["stats"],
            "qualityCounts": data["qualityCounts"],
            "recentAccuracy": recent,
            "coachInsight": data["coachInsight"],
            "topWeakness": data["categories"][0] if data["categories"] else None,
            "totalGames": data["totalGames"],
            "analyzedGames": data["analyzedGames"],
        }

    # --------------------------------------- Phase 3+: training etc.
    PUZZLE_QUALITIES = ("Mistake", "Blunder", "Miss")
    _SR_INTERVALS = (1, 3, 7, 14, 30)

    @staticmethod
    def _user_result(user_side: str, result: str) -> str:
        if result == "1/2-1/2":
            return "draw"
        if (user_side == "W" and result == "1-0") or \
                (user_side == "B" and result == "0-1"):
            return "win"
        if result in ("1-0", "0-1"):
            return "loss"
        return "unknown"

    def _puzzle_rows(self):
        bad = ",".join("?" * len(self.PUZZLE_QUALITIES))
        return self._conn.execute(
            "SELECT gm.*, g.opponent, g.date_iso,"
            " pp.attempts AS p_attempts, pp.correct AS p_correct,"
            " pp.streak AS p_streak, pp.due_date AS p_due"
            " FROM game_moves gm JOIN games g ON g.id=gm.game_id"
            " LEFT JOIN puzzle_progress pp"
            "  ON pp.puzzle_key = gm.game_id || ':' || gm.ply"
            f" WHERE gm.is_user=1 AND gm.quality IN ({bad})"
            "  AND gm.fen_before IS NOT NULL AND gm.fen_before<>''"
            "  AND gm.best_uci IS NOT NULL AND gm.best_uci<>''",
            self.PUZZLE_QUALITIES).fetchall()

    def training(self, theme: str = "all") -> dict[str, Any]:
        if self._ensure_conn() is None:
            return {"ok": False, "error": "Archive database খোলা যায়নি।"}
        theme = (theme or "all").strip().lower()
        today = datetime.now().date().isoformat()
        try:
            with self._lock:
                rows = self._puzzle_rows()
        except Exception as exc:
            log_error("training query", exc)
            return {"ok": False, "error": str(exc)}
        themes: dict[str, dict[str, Any]] = {}
        puzzles = []
        total_attempts = total_correct = solved = due_today = 0
        for r in rows:
            key, label = self._weakness_key_label(r["category"] or "",
                                                  r["quality"] or "")
            t = themes.setdefault(key, {"key": key, "label": label,
                                        "count": 0})
            t["count"] += 1
            attempts = int(r["p_attempts"] or 0)
            correct = int(r["p_correct"] or 0)
            due = r["p_due"] or today
            is_due = due <= today
            total_attempts += attempts
            total_correct += correct
            solved += 1 if correct > 0 else 0
            due_today += 1 if is_due else 0
            if theme not in ("all", "") and key != theme:
                continue
            puzzles.append({
                "id": f"{int(r['game_id'])}:{int(r['ply'])}",
                "gameId": int(r["game_id"]),
                "fen": r["fen_before"] or "",
                "solutionUci": r["best_uci"] or "",
                "solutionSan": r["best_san"] or "",
                "category": key, "label": label,
                "quality": r["quality"] or "",
                "opponent": r["opponent"] or "",
                "date": r["date_iso"] or "",
                "moveNo": (int(r["ply"]) + 1) // 2,
                "san": r["san"] or "",
                "cpLoss": int(r["cp_loss"] or 0),
                "explanation": r["explanation"] or "",
                "due": due, "isDue": is_due,
                "attempts": attempts, "correct": correct,
                "streak": int(r["p_streak"] or 0),
            })
        puzzles.sort(key=lambda z: (0 if z["isDue"] else 1,
                                    z["due"], -z["cpLoss"]))
        return {
            "ok": True,
            "puzzles": puzzles[:50],
            "stats": {
                "total": len(rows), "dueToday": due_today,
                "solved": solved, "attempts": total_attempts,
                "accuracy": (round(100.0 * total_correct / total_attempts, 1)
                             if total_attempts else 0),
            },
            "themes": sorted(themes.values(),
                             key=lambda t: -t["count"]),
        }

    def training_attempt(self, puzzle_id: str,
                         correct: bool) -> dict[str, Any]:
        if self._ensure_conn() is None:
            return {"ok": False, "error": "Archive database খোলা যায়নি।"}
        m = re.fullmatch(r"(\d+):(\d+)", str(puzzle_id or "").strip())
        if not m:
            return {"ok": False, "error": "Puzzle id ঠিক নয়।"}
        key = f"{int(m.group(1))}:{int(m.group(2))}"
        today = datetime.now().date()
        try:
            with self._lock:
                exists = self._conn.execute(
                    "SELECT 1 FROM game_moves WHERE game_id=? AND ply=?"
                    " AND is_user=1", (int(m.group(1)),
                                        int(m.group(2)))).fetchone()
                if exists is None:
                    return {"ok": False, "error": "Puzzle পাওয়া যায়নি।"}
                row = self._conn.execute(
                    "SELECT * FROM puzzle_progress WHERE puzzle_key=?",
                    (key,)).fetchone()
                attempts = int(row["attempts"] or 0) + 1 if row else 1
                n_correct = (int(row["correct"] or 0) if row else 0) \
                    + (1 if correct else 0)
                if correct:
                    streak = (int(row["streak"] or 0) if row else 0) + 1
                    days = self._SR_INTERVALS[
                        min(streak - 1, len(self._SR_INTERVALS) - 1)]
                else:
                    streak, days = 0, 1
                due = (today + timedelta(days=days)).isoformat()
                self._conn.execute(
                    "INSERT INTO puzzle_progress (puzzle_key, attempts,"
                    " correct, streak, due_date, last_attempt)"
                    " VALUES (?,?,?,?,?,?)"
                    " ON CONFLICT(puzzle_key) DO UPDATE SET"
                    " attempts=excluded.attempts,"
                    " correct=excluded.correct, streak=excluded.streak,"
                    " due_date=excluded.due_date,"
                    " last_attempt=excluded.last_attempt",
                    (key, attempts, n_correct, streak, due,
                     today.isoformat()))
                self._conn.commit()
            return {"ok": True, "due": due, "streak": streak,
                    "attempts": attempts, "correct": n_correct}
        except Exception as exc:
            log_error("training attempt", exc)
            return {"ok": False, "error": str(exc)}

    def openings(self) -> dict[str, Any]:
        if self._ensure_conn() is None:
            return {"ok": False, "error": "Archive database খোলা যায়নি।"}
        try:
            with self._lock:
                rows = self._conn.execute(
                    "SELECT user_side, opening, eco, result, accuracy"
                    " FROM games").fetchall()
        except Exception as exc:
            return {"ok": False, "error": str(exc)}
        out: dict[str, dict[tuple, dict[str, Any]]] = {"W": {}, "B": {}}
        for r in rows:
            side = r["user_side"] if r["user_side"] in ("W", "B") else "W"
            name = r["opening"] or "Unknown"
            entry = out[side].setdefault((name, r["eco"] or ""), {
                "opening": name, "eco": r["eco"] or "", "games": 0,
                "wins": 0, "draws": 0, "losses": 0,
                "_acc": 0.0, "_acc_n": 0})
            entry["games"] += 1
            res = self._user_result(side, r["result"] or "")
            if res == "win":
                entry["wins"] += 1
            elif res == "draw":
                entry["draws"] += 1
            elif res == "loss":
                entry["losses"] += 1
            if r["accuracy"] is not None:
                entry["_acc"] += float(r["accuracy"])
                entry["_acc_n"] += 1
        result: dict[str, Any] = {"ok": True}
        for side, key in (("W", "white"), ("B", "black")):
            items = []
            for e in out[side].values():
                items.append({
                    "opening": e["opening"], "eco": e["eco"],
                    "games": e["games"], "wins": e["wins"],
                    "draws": e["draws"], "losses": e["losses"],
                    "avgAccuracy": (round(e["_acc"] / e["_acc_n"], 1)
                                    if e["_acc_n"] else None)})
            items.sort(key=lambda z: (-z["games"], z["opening"]))
            result[key] = items
        return result

    def opponents(self) -> dict[str, Any]:
        if self._ensure_conn() is None:
            return {"ok": False, "error": "Archive database খোলা যায়নি।"}
        try:
            with self._lock:
                rows = self._conn.execute(
                    "SELECT opponent, user_side, result, date_iso,"
                    " accuracy, opening FROM games"
                    " ORDER BY date_iso ASC, id ASC").fetchall()
        except Exception as exc:
            return {"ok": False, "error": str(exc)}
        by_name: dict[str, dict[str, Any]] = {}
        for r in rows:
            name = (r["opponent"] or "").strip() or "Unknown"
            e = by_name.setdefault(name, {
                "name": name, "games": 0, "wins": 0, "draws": 0,
                "losses": 0, "lastPlayed": "", "_acc": 0.0,
                "_acc_n": 0, "_openings": set()})
            e["games"] += 1
            res = self._user_result(r["user_side"] or "W",
                                    r["result"] or "")
            if res in ("win", "draw", "loss"):
                e[res + "s" if res != "loss" else "losses"] += 1
            if (r["date_iso"] or "") >= e["lastPlayed"]:
                e["lastPlayed"] = r["date_iso"] or ""
            if r["accuracy"] is not None:
                e["_acc"] += float(r["accuracy"])
                e["_acc_n"] += 1
            if r["opening"]:
                e["_openings"].add(r["opening"])
        opponents = [{
            "name": e["name"], "games": e["games"], "wins": e["wins"],
            "draws": e["draws"], "losses": e["losses"],
            "lastPlayed": e["lastPlayed"],
            "avgAccuracy": (round(e["_acc"] / e["_acc_n"], 1)
                            if e["_acc_n"] else None),
            "openings": sorted(e["_openings"]),
        } for e in by_name.values()]
        opponents.sort(key=lambda z: (-z["games"], z["name"].lower()))
        return {"ok": True, "opponents": opponents}

    def progress(self, range_key: str = "all") -> dict[str, Any]:
        if self._ensure_conn() is None:
            return {"ok": False, "error": "Archive database খোলা যায়নি।"}
        bad = ",".join("?" * len(self.BAD_QUALITIES))
        try:
            with self._lock:
                rows = self._conn.execute(
                    "SELECT g.id, g.date_iso, g.opponent, g.user_side,"
                    " g.result, g.accuracy,"
                    " (SELECT COUNT(*) FROM game_moves gm"
                    "   WHERE gm.game_id=g.id AND gm.is_user=1"
                    f"   AND gm.quality IN ({bad})) AS mistakes,"
                    " (SELECT COUNT(*) FROM game_moves gm"
                    "   WHERE gm.game_id=g.id AND gm.is_user=1"
                    "   AND gm.quality='Blunder') AS blunders,"
                    " EXISTS(SELECT 1 FROM game_moves gm"
                    "   WHERE gm.game_id=g.id) AS analyzed"
                    " FROM games g ORDER BY g.date_iso ASC, g.id ASC",
                    self.BAD_QUALITIES).fetchall()
        except Exception as exc:
            return {"ok": False, "error": str(exc)}
        if str(range_key) in ("10", "20", "50"):
            rows = rows[-int(range_key):]
        games = []
        accs: list[float] = []
        wins = mistakes = blunders = analyzed = 0
        for r in rows:
            res = self._user_result(r["user_side"] or "W",
                                    r["result"] or "")
            wins += 1 if res == "win" else 0
            mistakes += int(r["mistakes"] or 0)
            blunders += int(r["blunders"] or 0)
            analyzed += 1 if r["analyzed"] else 0
            if r["accuracy"] is not None:
                accs.append(float(r["accuracy"]))
            games.append({
                "id": int(r["id"]), "date": r["date_iso"] or "",
                "opponent": r["opponent"] or "", "result": res,
                "rawResult": r["result"] or "",
                "accuracy": r["accuracy"],
                "mistakes": int(r["mistakes"] or 0),
                "blunders": int(r["blunders"] or 0)})
        denom = analyzed or len(games)
        return {
            "ok": True, "games": games,
            "avgAccuracy": (round(sum(accs) / len(accs), 1)
                            if accs else None),
            "mistakesPerGame": (round(mistakes / denom, 2)
                                if denom else 0),
            "blundersPerGame": (round(blunders / denom, 2)
                                if denom else 0),
            "winRate": (round(100.0 * wins / len(games), 1)
                        if games else None),
            "analyzedGames": analyzed,
        }


class BridgeSignals(QObject):
    state_received = Signal(dict)
    log = Signal(str)
    analysis_result = Signal(object, str, int)
    review_result = Signal(int, list)
    engine_ready = Signal()
    engine_dead = Signal(object)


class BridgeServer:
    def __init__(self, signals: BridgeSignals) -> None:
        self.signals = signals
        # Set by MainWindow: returns {"fen":..., "ply":..., "movesText":...}
        # so the extension can ask for the FEN Python reconstructed from
        # moves when board capture in the browser fails.
        self.get_state = None
        self.get_analysis = None
        # Post-game review API providers, set by MainWindow.
        self.get_review = None
        self.post_pgn = None
        self.post_legal = None
        self.post_move = None
        self.post_hint = None
        # Game archive providers, set by MainWindow.
        self.get_games = None
        self.get_game = None
        self.post_games_import = None
        self.post_game_delete = None
        self.get_weaknesses = None
        self.get_dashboard = None
        self.get_training = None
        self.post_training_attempt = None
        self.get_openings = None
        self.get_opponents = None
        self.get_progress = None
        self._server: ThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None
        self.last_request: dict[str, Any] = {}

    def start(self) -> None:
        handler = self._make_handler()
        try:
            self._server = ThreadingHTTPServer((HOST, PORT), handler)
        except OSError as exc:
            self.signals.log.emit(f"Bridge bind failed on {HOST}:{PORT}: {exc}")
            return
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)
        self._thread.start()
        self.signals.log.emit(f"Bridge on http://{HOST}:{PORT} (waiting for extension POST /api/state)")

    def stop(self) -> None:
        if self._server is not None:
            self._server.shutdown()
            self._server.server_close()
            self._server = None

    def _make_handler(self):
        signals = self.signals
        server_ref = self

        class Handler(BaseHTTPRequestHandler):
            def _send(self, status: int, payload: dict[str, Any], *, cors: bool = True) -> None:
                data = json.dumps(payload).encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(data)))
                if cors:
                    self.send_header("Access-Control-Allow-Origin", "*")
                    self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
                    self.send_header("Access-Control-Allow-Headers", "Content-Type")
                    # Required for Chrome Private Network Access (https://chess.com -> http://127.0.0.1)
                    self.send_header("Access-Control-Allow-Private-Network", "true")
                self.end_headers()
                self.wfile.write(data)

            def _record(self, method: str, payload: dict[str, Any] | None = None, error: str = "") -> None:
                info = {
                    "time": time.strftime("%H:%M:%S"),
                    "method": method,
                    "path": self.path,
                    "origin": self.headers.get("Origin", ""),
                    "ua": self.headers.get("User-Agent", ""),
                    "payload": payload or {},
                    "error": error,
                }
                server_ref.last_request = info
                try:
                    signals.log.emit(f"HTTP {method} {self.path} from {info['origin'] or 'local'}")
                except Exception:
                    pass

            def do_OPTIONS(self):  # noqa: N802
                self._record("OPTIONS")
                self._send(200, {"ok": True})

            def do_GET(self):  # noqa: N802
                parsed = urlparse(self.path)
                path = parsed.path
                if path == "/api/games" or re.fullmatch(
                        r"/api/games/\d+(/pgn)?", path):
                    payload = {"ok": False, "error": "Archive চালু হয়নি।"}
                    try:
                        if path == "/api/games":
                            if server_ref.get_games is not None:
                                qs = {k: v[0] for k, v in
                                      parse_qs(parsed.query).items()}
                                payload = server_ref.get_games(qs) or payload
                        elif server_ref.get_game is not None:
                            game_id = int(path.split("/")[3])
                            payload = server_ref.get_game(game_id) or payload
                            if path.endswith("/pgn") and payload.get("ok"):
                                payload = {"ok": True,
                                           "pgn": payload["game"].get("pgn", "")}
                    except Exception as exc:
                        payload = {"ok": False, "error": str(exc)}
                    self._send(200, payload)
                    return
                if path in ("/api/training", "/api/openings",
                            "/api/opponents", "/api/progress"):
                    payload = {"ok": False, "error": "Archive চালু হয়নি।"}
                    try:
                        qs = {k: v[0] for k, v in
                              parse_qs(parsed.query).items()}
                        if path == "/api/training" \
                                and server_ref.get_training is not None:
                            payload = server_ref.get_training(
                                str(qs.get("theme") or "all")) or payload
                        elif path == "/api/openings" \
                                and server_ref.get_openings is not None:
                            payload = server_ref.get_openings() or payload
                        elif path == "/api/opponents" \
                                and server_ref.get_opponents is not None:
                            payload = server_ref.get_opponents() or payload
                        elif path == "/api/progress" \
                                and server_ref.get_progress is not None:
                            payload = server_ref.get_progress(
                                str(qs.get("range") or "all")) or payload
                    except Exception as exc:
                        payload = {"ok": False, "error": str(exc)}
                    self._send(200, payload)
                    return
                if path in ("/api/weaknesses", "/api/dashboard"):
                    payload = {"ok": False, "error": "Archive চালু হয়নি।"}
                    try:
                        provider = (server_ref.get_weaknesses
                                    if path == "/api/weaknesses"
                                    else server_ref.get_dashboard)
                        if provider is not None:
                            payload = provider() or payload
                    except Exception as exc:
                        payload = {"ok": False, "error": str(exc)}
                    self._send(200, payload)
                    return
                if path == "/api/review":
                    payload = {"ok": False, "error": "Review পাওয়া যায়নি।"}
                    try:
                        if server_ref.get_review is not None:
                            payload = server_ref.get_review() or payload
                    except Exception as exc:
                        payload = {"ok": False, "error": str(exc)}
                    self._send(200, payload)
                    return
                if path == "/api/fen":
                    state = {}
                    try:
                        if server_ref.get_state is not None:
                            state = server_ref.get_state() or {}
                    except Exception:
                        state = {}
                    fen = str(state.get("fen") or "")
                    self._send(200, {
                        "ok": bool(fen),
                        "fen": fen,
                        "ply": int(state.get("ply") or 0),
                        "movesText": str(state.get("movesText") or ""),
                    })
                    return
                if path == "/api/analysis":
                    payload = {"ok": False}
                    try:
                        if server_ref.get_analysis is not None:
                            payload = server_ref.get_analysis() or payload
                    except Exception:
                        payload = {"ok": False}
                    self._send(200, payload)
                    return
                if path == "/api/health":
                    self._record("GET")
                    self._send(200, {"ok": True, "service": "live_browser_analyzer"})
                    return
                self._record("GET", error="not found")
                self._send(404, {"ok": False, "error": "not found"})

            def do_POST(self):  # noqa: N802
                path = self.path.split("?", 1)[0]
                providers = {
                    "/api/pgn": server_ref.post_pgn,
                    "/api/legal": server_ref.post_legal,
                    "/api/move": server_ref.post_move,
                    "/api/hint": server_ref.post_hint,
                    "/api/games/import": server_ref.post_games_import,
                    "/api/training/attempt":
                        server_ref.post_training_attempt,
                }
                delete_match = re.fullmatch(r"/api/games/(\d+)/delete", path)
                if delete_match and server_ref.post_game_delete is not None:
                    game_id = int(delete_match.group(1))
                    providers[path] = (
                        lambda payload, gid=game_id:
                        server_ref.post_game_delete(gid))
                if path != "/api/state" and path not in providers:
                    self._record("POST", error="not found")
                    self._send(404, {"ok": False, "error": "not found"})
                    return
                try:
                    length = int(self.headers.get("Content-Length", "0") or "0")
                    raw = self.rfile.read(length)
                    payload = json.loads(raw.decode("utf-8") or "{}")
                    if not isinstance(payload, dict):
                        raise ValueError("JSON object required")
                    if path == "/api/state":
                        self._record("POST", payload=payload)
                        signals.state_received.emit(payload)
                        self._send(200, {"ok": True})
                        return
                    provider = providers[path]
                    if provider is None:
                        self._send(200, {"ok": False,
                                         "error": "এই সুবিধা এখনো চালু হয়নি।"})
                        return
                    try:
                        result = provider(payload) or {"ok": False,
                                                       "error": "কোনো উত্তর আসেনি।"}
                    except Exception as exc:
                        result = {"ok": False, "error": str(exc)}
                    self._send(200, result)
                except Exception as exc:
                    self._record("POST", error=str(exc))
                    self._send(400, {"ok": False, "error": str(exc)})

            def log_message(self, fmt: str, *args: Any) -> None:
                # Keep default stderr noise out of GUI; request info is surfaced via signals.
                return

        return Handler


class MainWindow(QMainWindow):
    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle("Live Analyzer")
        self.resize(520, 520)
        self.setMinimumSize(420, 380)
        self.setWindowFlags(self.windowFlags() | Qt.WindowStaysOnTopHint)

        self.signals = BridgeSignals()
        self.signals.state_received.connect(self.on_state_received)
        self.signals.log.connect(self.append_log)
        self.signals.analysis_result.connect(self.apply_analysis_result)
        self.signals.review_result.connect(self.apply_review_result)
        self.signals.engine_ready.connect(self.on_engine_ready)
        self.signals.engine_dead.connect(self._on_engine_dead)

        self.server = BridgeServer(self.signals)
        self.engine = StockfishEngine(StockfishConfig())
        self.engine_lock = threading.Lock()
        self.review_lock = threading.Lock()
        self.review_generation = 0

        self.state = BrowserState()
        self.last_analyzed_fen = ""
        self.last_result: EngineAnalysisResult | None = None
        self.prev_result_by_ply: dict[int, EngineAnalysisResult] = {}
        self.review_rows: list[dict[str, Any]] = []
        self.user_side_override: str = "auto"  # auto | white | black
        self._closing = False
        # Fast-game safety: only ONE analysis and ONE review run at a
        # time. New moves replace the pending job instead of piling up
        # threads that fight over the engine and freeze/crash the UI.
        self._work_lock = threading.Lock()
        self._analysis_running = False
        self._analysis_pending: tuple | None = None
        self._review_running = False
        self._review_pending: tuple | None = None
        # Review cache: position -> result, so each new move only needs
        # ONE new position analyzed, not the whole game from scratch.
        self._review_cache: dict[tuple[str, int], EngineAnalysisResult] = {}
        self._fen_cache: dict[str, tuple[str, int]] = {}

        self._last_analysis_payload: dict[str, Any] = {"ok": False}
        self._learning_cache: dict[tuple[str, str], dict[str, Any]] = {}
        self._last_learning: dict[str, Any] | None = None
        self._review_requested_text = ""
        self._review_completed_text = ""
        self._review_applied_gen = 0
        # Incremental review: classified rows keyed by ply, published
        # one by one as positions finish (latest moves first), so
        # Learning feedback advances during live play instead of
        # waiting for a whole-game pass that every new move aborted.
        self._review_rows_by_index: dict[int, dict[str, Any]] = {}
        self._pending_since: dict[int, float] = {}
        # Engine watchdog: track every search job so a hung Stockfish
        # search can be stopped / the process restarted automatically
        # instead of freezing analysis+review until app restart.
        self._search_jobs: dict[int, dict[str, Any]] = {}
        self._search_job_seq = 0
        self._engine_restarting = False
        self._worker_token = 0
        self._analysis_running_since = 0.0
        self.WATCHDOG_ANALYSIS_TIMEOUT = 20.0
        self.WATCHDOG_REVIEW_TIMEOUT = 15.0
        self.WATCHDOG_NO_PROGRESS = 15.0
        self.WATCHDOG_STOP_GRACE = 5.0
        self._seen_first_state = False
        self._last_recovery_at = 0.0
        self._engine_failures = 0
        self._review_started_at = 0.0
        # Phase 1 game archive (SQLite beside this script; env override
        # lets tests point at a temp DB without touching real games).
        self.archive_db_path = os.environ.get(
            "CHESS_AI_DB_PATH",
            str(Path(__file__).resolve().parent / "chess_ai.sqlite3"))
        self.archive = GameArchive(self.archive_db_path)
        self._archived_fingerprints: set[str] = set()
        self.server.get_analysis = self.api_analysis
        self.server.get_review = self.api_review
        self.server.post_pgn = self.api_pgn
        self.server.post_legal = self.api_legal
        self.server.post_move = self.api_move
        self.server.post_hint = self.api_hint
        self.server.get_games = self.api_games
        self.server.get_game = self.api_game
        self.server.post_games_import = self.api_games_import
        self.server.post_game_delete = self.api_game_delete
        self.server.get_weaknesses = self.api_weaknesses
        self.server.get_dashboard = self.api_dashboard
        self.server.get_training = self.api_training
        self.server.post_training_attempt = self.api_training_attempt
        self.server.get_openings = self.api_openings
        self.server.get_opponents = self.api_opponents
        self.server.get_progress = self.api_progress
        self.server.get_state = lambda: {
            "fen": self.state.fen,
            "ply": self.state.ply,
            "movesText": self.state.moves_text,
        }
        self._build_ui()
        self._deferred_started = False
        # Engine process + HTTP bind AFTER the window is visible, so
        # startup feels instant and a slow/locked resource can never
        # freeze the first paint or the first clicks.
        QTimer.singleShot(60, self._deferred_startup)

        self.tick = QTimer(self)
        self.tick.timeout.connect(self.refresh_status)
        self.tick.start(1000)

    def _build_ui(self) -> None:
        # --- new UI only: same widgets/features, new look and layout ---
        self.setWindowTitle("Live Chess Analyzer")
        self.resize(UI_PANEL_WIDTH, 980)
        self.setFixedWidth(UI_PANEL_WIDTH)  # locked: no left/right jumping
        self.setMinimumHeight(560)
        self.setStyleSheet(
            f"""
            QMainWindow {{ background: {UI_CREAM}; }}
            QWidget {{ font-family: "Segoe UI"; font-size: 13px; color: #1c1712; }}
            QWidget#content {{ background: {UI_CREAM}; }}
            QFrame#card {{ background: {UI_INK}; border-radius: 16px; }}
            QScrollArea {{ border: none; background: {UI_CREAM}; }}
            QScrollBar:vertical {{
                background: #e2d3b8; width: {UI_SCROLLBAR_WIDTH}px;
                margin: 0; border-radius: 7px;
            }}
            QScrollBar::handle:vertical {{
                background: {UI_ACCENT}; border-radius: 7px; min-height: 40px;
            }}
            QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{
                height: 0;
            }}
            QComboBox {{
                background: {UI_INK_SOFT}; color: {UI_TEXT_ON_DARK};
                border: 1px solid {UI_LINE}; border-radius: 10px;
                padding: 7px 10px;
            }}
            QComboBox QAbstractItemView {{
                background: {UI_INK}; color: {UI_TEXT_ON_DARK};
                selection-background-color: {UI_INK_SOFT};
            }}
            QSpinBox {{
                background: {UI_CREAM_LIGHT}; color: #1c1712;
                border: 1px solid #e0d0b4; border-radius: 10px;
                padding: 7px 9px; font-weight: 700;
            }}
            QPushButton {{
                background: {UI_INK}; color: {UI_TEXT_ON_DARK}; border: none;
                border-radius: 11px; padding: 11px 12px;
                font-size: 13px; font-weight: 800;
            }}
            QPushButton:hover {{ background: {UI_INK_SOFT}; }}
            QPushButton#accent {{ background: {UI_ACCENT}; color: #ffffff; }}
            QPushButton#accent:hover {{ background: #ff6c3d; }}
            QPushButton#ghost {{
                background: transparent; color: {UI_MUTED_ON_CREAM};
                padding: 4px 6px; font-size: 11px; font-weight: 700;
            }}
            QPlainTextEdit#debug {{
                background: {UI_INK}; color: {UI_MUTED_ON_DARK};
                border: none; border-radius: 12px; padding: 8px;
                font-family: Consolas; font-size: 11px;
            }}
            """
        )

        content = QWidget()
        content.setObjectName("content")
        # Panel width minus the always-visible scrollbar: content can
        # never become wider than the panel and shift sideways.
        content.setFixedWidth(UI_PANEL_WIDTH - UI_SCROLLBAR_WIDTH)
        main = QVBoxLayout(content)
        main.setContentsMargins(12, 12, 12, 12)
        main.setSpacing(8)

        # --- header ---
        header = QHBoxLayout()
        title_box = QVBoxLayout()
        title_box.setSpacing(1)
        title_box.addWidget(_ui_label(
            "Live Chess Analyzer", "font-size:16px; font-weight:800;"))
        title_box.addWidget(_ui_label(
            "AUTO ANALYSIS · LIVE",
            f"font-family:Consolas; font-size:9px; font-weight:700;"
            f" letter-spacing:1px; color:{UI_MUTED_ON_CREAM};"))
        header.addLayout(title_box)
        header.addStretch(1)
        self.live_pill = _ui_label(
            f'<span style="color:{UI_GREEN}">●</span> LIVE · AUTO',
            f"background:{UI_INK}; color:{UI_TEXT_ON_DARK};"
            " border-radius:11px; padding:5px 11px;"
            " font-size:11px; font-weight:800;")
        self.live_pill.setFixedWidth(152)
        self.live_pill.setAlignment(Qt.AlignCenter)
        header.addWidget(self.live_pill, alignment=Qt.AlignTop)
        main.addLayout(header)

        # --- 01 players ---
        players_card, players_layout = _ui_card("01", "Players")
        self.players_label = _ui_label(
            "", f"color:{UI_TEXT_ON_DARK}; font-size:14px;", wrap=True)
        self.players_label.setFixedHeight(42)
        players_layout.addWidget(self.players_label)
        side_row = QHBoxLayout()
        side_row.addWidget(_ui_label(
            "You play", f"color:{UI_MUTED_ON_DARK}; font-size:12px;"))
        self.side_select = QComboBox()
        self.side_select.addItems(["Auto (from board)", "White", "Black"])
        self.side_select.currentIndexChanged.connect(
            self.on_side_override_changed)
        side_row.addWidget(self.side_select, 1)
        players_layout.addLayout(side_row)
        main.addWidget(players_card)

        # --- 02 evaluation ---
        eval_card, eval_layout = _ui_card("02", "Evaluation · Stockfish")
        eval_row = QHBoxLayout()
        self.eval = _ui_label(
            "--",
            f"color:{UI_TEXT_ON_DARK}; font-family:Consolas;"
            " font-size:38px; font-weight:800;")
        self.eval.setFixedWidth(152)
        self.eval_text = _ui_label(
            "Waiting for extension...",
            f"color:{UI_MUTED_ON_DARK}; font-size:12px;", wrap=True)
        self.depth_note = _ui_label(
            "DEPTH 10",
            f"color:{UI_MUTED_ON_DARK}; font-family:Consolas; font-size:10px;")
        eval_row.addWidget(self.eval)
        eval_row.addWidget(self.eval_text, 1)
        eval_row.addWidget(self.depth_note, alignment=Qt.AlignTop)
        eval_layout.addLayout(eval_row)

        self.eval_bar = EvalBar()
        eval_layout.addWidget(self.eval_bar)
        bar_labels = QHBoxLayout()
        for text, align in (("Black", Qt.AlignLeft),
                            ("0.00", Qt.AlignCenter),
                            ("White", Qt.AlignRight)):
            lbl = _ui_label(text, f"color:{UI_MUTED_ON_DARK}; font-size:10px;")
            lbl.setAlignment(align)
            bar_labels.addWidget(lbl, 1)
        eval_layout.addLayout(bar_labels)

        eval_layout.addWidget(_ui_label(
            "BEST MOVE",
            f"color:{UI_MUTED_ON_DARK}; font-family:Consolas; font-size:10px;"
            " font-weight:700; letter-spacing:2px;"))
        self.best = _ui_label("", wrap=True)
        self.best.setFixedHeight(34)
        eval_layout.addWidget(self.best)

        last_row = QHBoxLayout()
        self.your_move = _ui_label(
            "Last move: -", f"color:{UI_TEXT_ON_DARK}; font-size:13px;",
            wrap=True)
        self.your_move.setFixedHeight(24)
        self.quality = _ui_label("UNKNOWN")
        self.quality.setAlignment(Qt.AlignCenter)
        self._set_quality_chip("Unknown")
        last_row.addWidget(self.your_move, 1)
        last_row.addWidget(self.quality, alignment=Qt.AlignTop)
        eval_layout.addLayout(last_row)
        main.addWidget(eval_card)

        # --- 03 top 3 best moves ---
        top_card, top_layout = _ui_card("03", "Top 3 best moves")
        self.top_table = QTableWidget(0, 4)
        self.top_table.setHorizontalHeaderLabels(["#", "MOVE", "EVAL", "LINE"])
        top_header = self.top_table.horizontalHeader()
        for col in range(4):
            top_header.setSectionResizeMode(col, QHeaderView.Fixed)
        self.top_table.setColumnWidth(0, 30)
        self.top_table.setColumnWidth(1, 78)
        self.top_table.setColumnWidth(2, 58)
        self.top_table.setColumnWidth(3, 196)
        self.top_table.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.top_table.setFixedHeight(3 * 30 + 32)
        _style_ui_table(self.top_table)
        top_layout.addWidget(self.top_table)
        main.addWidget(top_card)

        # --- 04 move review ---
        review_card, review_layout = _ui_card("04", "Move review")
        self.table = QTableWidget(0, 5)
        self.table.setHorizontalHeaderLabels(
            ["#", "MOVE", "SIDE", "EVAL", "QUALITY"])
        review_header = self.table.horizontalHeader()
        for col in range(5):
            review_header.setSectionResizeMode(col, QHeaderView.Fixed)
        self.table.setColumnWidth(0, 40)
        self.table.setColumnWidth(1, 78)
        self.table.setColumnWidth(2, 44)
        self.table.setColumnWidth(3, 52)
        self.table.setColumnWidth(4, 134)
        self.table.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOn)
        self.table.setFixedHeight(150)
        _style_ui_table(self.table)
        review_layout.addWidget(self.table)
        main.addWidget(review_card)

        # --- controls (same features as before) ---
        controls = QGridLayout()
        controls.setSpacing(8)
        depth_box = QHBoxLayout()
        depth_box.addWidget(_ui_label("Depth", "font-weight:700;"))
        self.depth = QSpinBox()
        self.depth.setRange(4, 24)
        self.depth.setValue(10)
        self.depth.valueChanged.connect(self._on_depth_changed)
        depth_box.addWidget(self.depth, 1)
        pv_box = QHBoxLayout()
        pv_box.addWidget(_ui_label("PV lines", "font-weight:700;"))
        self.multipv = QSpinBox()
        self.multipv.setRange(1, 3)
        self.multipv.setValue(3)
        pv_box.addWidget(self.multipv, 1)
        controls.addLayout(depth_box, 0, 0)
        controls.addLayout(pv_box, 0, 1)

        self.analyze_btn = QPushButton("Analyze")
        self.analyze_btn.setObjectName("accent")
        self.analyze_btn.clicked.connect(self.analyze_current)
        controls.addWidget(self.analyze_btn, 1, 0, 1, 2)

        self.copy_fen_btn = QPushButton("Copy FEN")
        self.copy_fen_btn.clicked.connect(self.copy_fen)
        self.copy_moves_btn = QPushButton("Copy Moves")
        self.copy_moves_btn.clicked.connect(self.copy_moves)
        controls.addWidget(self.copy_fen_btn, 2, 0)
        controls.addWidget(self.copy_moves_btn, 2, 1)
        main.addLayout(controls)

        # --- status + log + collapsed debug ---
        status_row = QHBoxLayout()
        self.status = _ui_label(
            "Waiting for extension...",
            f"color:{UI_MUTED_ON_CREAM}; font-size:11px;", wrap=True)
        self.status.setFixedHeight(26)
        status_row.addWidget(self.status, 1)
        self.debug_btn = QPushButton("Debug ▾")
        self.debug_btn.setObjectName("ghost")
        self.debug_btn.clicked.connect(self._toggle_debug)
        status_row.addWidget(self.debug_btn, alignment=Qt.AlignTop)
        main.addLayout(status_row)

        self.log = _ui_label(
            "", f"color:{UI_MUTED_ON_CREAM}; font-size:10px;", wrap=True)
        self.log.setFixedHeight(14)
        main.addWidget(self.log)

        self.debug = QPlainTextEdit()
        self.debug.setObjectName("debug")
        self.debug.setReadOnly(True)
        self.debug.setFont(QFont("Consolas", 8))
        self.debug.setMaximumBlockCount(60)
        self.debug.setFixedHeight(84)
        self.debug.setPlaceholderText(
            "Debug: last HTTP request/payload will appear here...")
        self.debug.hide()
        main.addWidget(self.debug)
        main.addStretch(1)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        # Scrollbar always reserves space: content width never changes
        # when the bar appears/disappears between moves.
        scroll.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOn)
        scroll.setWidget(content)
        self.setCentralWidget(scroll)

        self.update_perspective()
        self._dock_right()

    def _dock_right(self) -> None:
        """Open as a narrow panel at the right edge, clear of the board."""
        screen = QGuiApplication.primaryScreen()
        if screen is None:
            return
        geo = screen.availableGeometry()
        self.resize(UI_PANEL_WIDTH, max(560, geo.height() - 16))
        self.move(geo.right() - self.width() - 8, geo.top() + 8)

    def _set_live_pill(self, ply: int) -> None:
        self.live_pill.setText(
            f'<span style="color:{UI_GREEN}">●</span> LIVE · AUTO · Ply {ply}')

    def _set_quality_chip(self, quality: str) -> None:
        bg, fg = QUALITY_CHIP_COLORS.get(
            str(quality), QUALITY_CHIP_COLORS["Unknown"])
        self.quality.setText(str(quality).upper())
        self.quality.setStyleSheet(
            f"background:{bg}; color:{fg}; border-radius:9px;"
            " padding:2px 9px; font-size:10px; font-weight:800;")

    @safe_slot
    def _on_depth_changed(self, v: int) -> None:
        self.depth_note.setText(f"DEPTH {v}")

    @safe_slot
    def _toggle_debug(self) -> None:
        visible = not self.debug.isVisible()
        self.debug.setVisible(visible)
        self.debug_btn.setText("Debug ▴" if visible else "Debug ▾")

    def effective_user_side(self) -> str:
        """Return 'W' or 'B' for the user's side (manual override wins)."""
        if self.user_side_override == "black":
            return "B"
        if self.user_side_override == "white":
            return "W"
        orient = (self.state.orientation or "white").lower()
        return "B" if orient == "black" else "W"

    @safe_slot
    def on_side_override_changed(self) -> None:
        choice = self.side_select.currentText()
        if "Black" in choice:
            self.user_side_override = "black"
        elif "White" in choice:
            self.user_side_override = "white"
        else:
            self.user_side_override = "auto"
        self.update_perspective()
        # Re-render review so "your last move" + row highlight follow selection.
        if self.review_rows:
            self.apply_review_result(self.review_generation, list(self.review_rows))
        else:
            tokens = parse_moves_text(self.state.moves_text)
            if tokens:
                self.refresh_review_table(tokens)

    def update_perspective(self) -> None:
        """Show which color the user is playing and whose turn it is."""
        user_side = self.effective_user_side()
        user_is_black = user_side == "B"
        your_side = "Black" if user_is_black else "White"
        your_name = self.state.black_name if user_is_black else self.state.white_name
        opp_name = self.state.white_name if user_is_black else self.state.black_name
        mode = "auto" if self.user_side_override == "auto" else "manual"
        parts = self.state.fen.split()
        turn = "White" if len(parts) > 1 and parts[1] == "w" else "Black"
        self.players_label.setText(
            f'You: <b><span style="color:#7ee787">{your_side} · {your_name}'
            f'</span></b> <span style="color:{UI_MUTED_ON_DARK}">[{mode}]</span>'
            f'<br>Opponent: <b>{opp_name}</b>'
            f' &nbsp;<span style="background:{UI_ACCENT}; color:#ffffff;">'
            f"&nbsp;Turn: {turn}&nbsp;</span>"
        )

    def _review_cell(self, value: str, side: str, quality: str | None = None,
                     raw: str | None = None) -> QTableWidgetItem:
        """Table cell with user-side highlight and quality colors.

        The raw SAN is kept in UserRole so move comparison still works
        even though the cell displays the piece icon + SAN.
        """
        item = QTableWidgetItem(str(value))
        item.setForeground(QColor(UI_TEXT_ON_DARK))
        if raw is not None:
            item.setData(Qt.UserRole, raw)
        user_side = self.effective_user_side()
        if quality is not None:
            color = QUALITY_COLORS.get(str(quality))
            if color:
                item.setForeground(QColor(color))
                font = item.font()
                font.setBold(True)
                item.setFont(font)
        elif side == user_side:
            item.setBackground(QColor(UI_INK_SOFT))
            font = item.font()
            font.setBold(True)
            item.setFont(font)
        return item

    @safe_slot
    def append_log(self, msg: str) -> None:
        self.log.setText(msg)
        if "Engine" in msg or "Bridge" in msg:
            self.status.setText(msg)
        if self.debug.isVisible():
            self._refresh_debug(msg)

    def _refresh_debug(self, last_event: str = "") -> None:
        info = getattr(self.server, "last_request", {}) or {}
        parts = [
            f"bridge=http://{HOST}:{PORT}  event={last_event or '-'}",
            f"last_http={info.get('time','-')} {info.get('method','-')} {info.get('path','-')} origin={info.get('origin') or '-'} err={info.get('error') or '-'}",
        ]
        payload = info.get("payload") if isinstance(info, dict) else None
        if isinstance(payload, dict) and payload:
            moves = str(payload.get("movesText") or "").replace("\n", " ").strip()
            fen = str(payload.get("fen") or "").strip()
            if len(moves) > 120:
                moves = moves[:120] + "..."
            if len(fen) > 90:
                fen = fen[:90] + "..."
            parts.append(f"payload.ply={payload.get('ply')} orientation={payload.get('orientation') or '-'} moves=\"{moves}\"")
            parts.append(f"payload.fen={fen or '-'}")
        else:
            parts.append("payload=(none)")
        parts.append(f"state.ply={self.state.ply} moves_chars={len(self.state.moves_text)} fen={'yes' if self.state.fen else 'no'} updated={int(self.state.updated_at or 0)}")
        self.debug.setPlainText("\n".join(parts))

    def _analyse(self, board, *, depth: int, multipv: int, kind: str):
        """Run one engine search under watchdog tracking.

        Records start + last-progress time; the watchdog stops or
        restarts the engine if a search hangs. Uses the CURRENT
        engine_lock object so a watchdog restart (which swaps the
        lock) frees new searches even if the hung thread never
        returns.
        """
        lock = self.engine_lock
        engine = self.engine
        with self._work_lock:
            self._search_job_seq += 1
            job_id = self._search_job_seq
        job = {"kind": kind, "started": time.time(),
               "progress": time.time(), "stop_at": 0.0,
               "engine": engine}
        with lock:
            with self._work_lock:
                self._search_jobs[job_id] = job
            try:
                return engine.analyse_position(
                    board, depth=depth, multipv=multipv,
                    on_progress=lambda _r: job.__setitem__(
                        "progress", time.time()))
            finally:
                with self._work_lock:
                    self._search_jobs.pop(job_id, None)

    def _watchdog_tick(self) -> None:
        """Self-recovery for a hung engine search (GUI timer)."""
        if self._closing or self._engine_restarting:
            return
        now = time.time()
        with self._work_lock:
            jobs = list(self._search_jobs.values())
            analysis_running = self._analysis_running
            running_since = self._analysis_running_since
        for job in jobs:
            timeout = (self.WATCHDOG_REVIEW_TIMEOUT
                       if job["kind"] == "review"
                       else self.WATCHDOG_ANALYSIS_TIMEOUT)
            age = now - job["started"]
            idle = now - job["progress"]
            if age <= timeout and idle <= self.WATCHDOG_NO_PROGRESS:
                continue
            if not job["stop_at"]:
                job["stop_at"] = now
                self.append_log(
                    f"Watchdog: {job['kind']} search {age:.0f}s, stopping")
                try:
                    job["engine"].request_stop()
                except Exception:
                    pass
                continue
            if now - job["stop_at"] >= self.WATCHDOG_STOP_GRACE:
                self._restart_engine_async(job["engine"])
                return
        # _analysis_running stuck with no live search job.
        if analysis_running and not jobs and running_since \
                and now - running_since > 30:
            self.append_log("Watchdog: analysis flag stuck, resetting")
            with self._work_lock:
                self._analysis_running = False
                self._analysis_pending = None
            self.last_analyzed_fen = ""
            if self.state.fen:
                self.analyze_current(auto=True)
            if self.state.moves_text:
                self._review_requested_text = ""
                self.start_full_review()

    @safe_slot
    def _on_engine_dead(self, old_engine) -> None:
        """Engine process died / search failed: auto-restart + requeue.

        Previously a dead Stockfish left analysis silently off until
        the user toggled the app off/on. Restart swaps engine+lock and
        engine_ready requeues analysis+review for the current state.
        """
        if self._closing or self._engine_restarting:
            return
        if old_engine is not self.engine:
            return  # stale failure from an already-replaced engine
        self.status.setText("Engine বন্ধ হয়ে গেছে — আবার চালু করছি…")
        self._restart_engine_async(old_engine)

    def _note_engine_failure(self, exc: Exception, kind: str) -> None:
        self._engine_failures += 1
        log_error(f"engine {kind} failure #{self._engine_failures}", exc)
        try:
            self.signals.log.emit(
                f"Engine সমস্যা ({kind}): {exc} — auto-recovery চলছে")
            self.signals.engine_dead.emit(self.engine)
        except Exception:
            pass

    def _restart_engine_async(self, old_engine) -> None:
        if self._engine_restarting or self._closing:
            return
        self._engine_restarting = True
        self.status.setText("Engine আবার চালু হচ্ছে…")
        self.append_log("Watchdog: restarting Stockfish engine")

        def run():
            try:
                # Close old process without blocking forever on it.
                closer = threading.Thread(
                    target=lambda: _safe_close(old_engine), daemon=True)
                closer.start()
                closer.join(timeout=3.0)
                new_engine = StockfishEngine(StockfishConfig())
                # Swap engine + lock first: new searches are freed
                # even if the hung thread never releases the old lock.
                self.engine = new_engine
                self.engine_lock = threading.Lock()
                with self._work_lock:
                    self._worker_token += 1
                    self._search_jobs = {
                        k: v for k, v in self._search_jobs.items()
                        if v.get("engine") is not old_engine}
                    self._analysis_running = False
                    self._analysis_pending = None
                    self._review_running = False
                    self._review_pending = None
                self.last_analyzed_fen = ""
                self._review_requested_text = ""
                if self._review_completed_text != self.state.moves_text:
                    self._review_completed_text = ""
                name = new_engine.start()
                self.signals.log.emit(f"Engine আবার চালু হয়েছে: {name}")
                self.signals.engine_ready.emit()
            except Exception as exc:
                self.signals.log.emit(f"Engine restart failed: {exc}")
            finally:
                self._engine_restarting = False

        def _safe_close(eng):
            try:
                eng.close()
            except Exception:
                pass

        threading.Thread(target=run, daemon=True).start()

    @safe_slot
    def _deferred_startup(self) -> None:
        if self._deferred_started or self._closing:
            return
        self._deferred_started = True
        self._start_engine_async()
        try:
            self.server.start()
        except Exception as exc:
            log_error("bridge server start", exc)
            self.status.setText(f"Bridge চালু হয়নি: {exc}")

    def _start_engine_async(self) -> None:
        def run():
            try:
                name = self.engine.start()
                self.signals.log.emit(f"Engine: {name}")
                self.signals.engine_ready.emit()
            except Exception as exc:
                self.signals.log.emit(f"Engine failed: {exc}")
        threading.Thread(target=run, daemon=True).start()

    @safe_slot
    def on_engine_ready(self) -> None:
        self.status.setText("Engine ready")
        # State may have arrived before the engine (restart mid-game):
        # rebuild analysis + review now instead of waiting for a move.
        if self.state.fen:
            self.analyze_current(auto=False)
        if self.state.moves_text:
            self.start_full_review()

    @safe_slot
    def on_state_received(self, payload: dict) -> None:
        moves_text = str(payload.get("movesText") or "").strip()
        incoming_fen = str(payload.get("fen") or "").strip()
        if not moves_text and not incoming_fen:
            self.append_log("Ignored empty state payload")
            return
        fen = incoming_fen
        inferred_ply = 0
        if not fen and moves_text:
            cached = self._fen_cache.get(moves_text)
            if cached is not None:
                fen, inferred_ply = cached
            else:
                try:
                    fen, inferred_ply = fen_from_moves(moves_text, incoming_fen)
                    if len(self._fen_cache) > 60:
                        self._fen_cache.clear()
                    self._fen_cache[moves_text] = (fen, inferred_ply)
                except Exception as exc:
                    self.append_log(f"FEN rebuild from moves failed: {exc}")
                    fen = ""
        ply_raw = payload.get("ply")
        try:
            ply = int(ply_raw) if ply_raw is not None and str(ply_raw) != "" else 0
        except Exception:
            ply = 0
        if ply <= 0:
            ply = inferred_ply or len(parse_moves_text(moves_text))
        game_result = str(payload.get("gameResult") or "").strip()
        changed = ((moves_text != self.state.moves_text)
                   or (fen != self.state.fen) or (ply != self.state.ply)
                   or (game_result != self.state.game_result))
        # Self-healing after a Python restart mid-game: the first
        # state push (even if the extension considers it unchanged)
        # and any push while we have no classified rows must trigger
        # a full analysis + review rebuild.
        if not self._seen_first_state:
            changed = True
            self._seen_first_state = True
        elif moves_text and not self.review_rows and not self._review_running:
            changed = True
        elif moves_text and int(self._last_analysis_payload.get("ply") or 0) < ply \
                and not self._analysis_running:
            changed = True
        self.state = BrowserState(
            fen=fen,
            moves_text=moves_text,
            ply=ply,
            source=str(payload.get("source") or ""),
            updated_at=time.time(),
            orientation=str(payload.get("orientation") or "white").strip().lower(),
            white_name=str(payload.get("whiteName") or "White").strip(),
            black_name=str(payload.get("blackName") or "Black").strip(),
            game_result=str(payload.get("gameResult") or "").strip(),
        )
        self.update_perspective()
        self.append_log(f"Got state: ply {ply}, moves={len(parse_moves_text(moves_text))}, fen={'yes' if fen else 'no'}")
        if not changed:
            self.status.setText(f"Live ply {ply} (no change)")
            return

        tokens = parse_moves_text(moves_text)
        if tokens:
            last_side = "W" if len(tokens) % 2 == 1 else "B"
            self.your_move.setText(
                f"Last move on board: {move_with_icon(tokens[-1], last_side)}")
        self._set_live_pill(ply)
        self.status.setText(f"Live ply {ply}")
        self.refresh_review_table(tokens)
        game_over = self._game_over_info()
        if game_over is not None:
            # Final review still runs once; no best-move analysis needed.
            self._show_game_over(game_over)
            self._archive_live_game()
            self.start_full_review()
            return
        if fen:
            self.analyze_current(auto=True)
            self.start_full_review()
        elif moves_text:
            # Move list arrived but board FEN could not be reconstructed by extension.
            # Still show moves and attempt to compute FEN locally from SAN.
            local_fen, _ = fen_from_moves(moves_text, self.state.fen)
            if local_fen and local_fen != chess.Board().fen():
                self.state.fen = local_fen
                self.append_log(f"Local FEN reconstructed from moves (ply {ply})")
                game_over = self._game_over_info()
                if game_over is not None:
                    self._show_game_over(game_over)
                    self._archive_live_game()
                    self.start_full_review()
                    return
                self.analyze_current(auto=True)
                self.start_full_review()

    def refresh_review_table(self, tokens: list[str]) -> None:
        """Add new move rows without wiping existing eval/quality."""
        existing = self.table.rowCount()
        self.table.setRowCount(len(tokens))
        for r in range(len(tokens)):
            self.table.setRowHeight(r, 30)
        for i, san in enumerate(tokens, start=1):
            row = i - 1
            side = "W" if i % 2 == 1 else "B"
            num = str((i + 1) // 2) + ("." if i % 2 == 1 else "...")
            existing_item = self.table.item(row, 1) if row < existing else None
            existing_move = None
            if existing_item is not None:
                existing_move = existing_item.data(Qt.UserRole) or existing_item.text()
            # Keep already-reviewed rows intact when same move; only add new rows.
            if row < existing and existing_move == san:
                self.table.setItem(row, 0, self._review_cell(num, side))
                self.table.setItem(row, 2, self._review_cell(side, side))
                if self.table.item(row, 3) is None:
                    self.table.setItem(row, 3, self._review_cell("--", side))
                if self.table.item(row, 4) is None:
                    self.table.setItem(row, 4, self._review_cell("...", side))
                continue
            self.table.setItem(row, 0, self._review_cell(num, side))
            self.table.setItem(row, 1, self._review_cell(
                move_with_icon(san, side), side, raw=san))
            self.table.setItem(row, 2, self._review_cell(side, side))
            self.table.setItem(row, 3, self._review_cell("--", side))
            self.table.setCellWidget(row, 4, None)
            self.table.setItem(row, 4, self._review_cell("...", side))
        if tokens:
            self.table.scrollToBottom()
        self.table.viewport().update()

    def _game_over_info(self) -> tuple[str, str] | None:
        """Return (headline, reason) if the game is finished, else None.

        Checkmate/draw are detected from the FEN; resignation/timeout
        come from the extension's game-result text when available.
        """
        user_side = self.effective_user_side()  # "W" or "B"
        result_text = (self.state.game_result or "").strip()
        low = result_text.lower()

        def headline_for(winner_side: str | None) -> str:
            if winner_side is None:
                return "🤝 ড্র হয়েছে"
            if winner_side == user_side:
                return "🏆 আপনি জিতে গেছেন!"
            return "আপনি হেরে গেছেন"

        # 1) Extension saw the Chess.com game-over dialog.
        if low:
            reason = result_text
            if "you won" in low or "you win" in low:
                return headline_for(user_side), reason
            if "you lost" in low or "you lose" in low:
                other = "B" if user_side == "W" else "W"
                return headline_for(other), reason
            if "draw" in low or "stalemate" in low:
                return headline_for(None), reason
            # "<name> won ..." forms
            for name, side in ((self.state.white_name, "W"),
                               (self.state.black_name, "B")):
                if name and name.lower() in low and "won" in low:
                    return headline_for(side), reason
            if "won" in low or "resign" in low or "timeout" in low \
                    or "checkmate" in low:
                return "🏁 খেলা শেষ", reason

        # 2) Detect from the position itself.
        fen = self.state.fen.strip()
        if fen:
            try:
                board = chess.Board(fen)
            except Exception:
                board = None
            if board is not None:
                if board.is_checkmate():
                    winner = "B" if board.turn == chess.WHITE else "W"
                    return headline_for(winner), "Checkmate"
                if board.is_stalemate():
                    return headline_for(None), "Stalemate"
                if board.is_insufficient_material():
                    return headline_for(None), "Insufficient material"
                if board.is_seventyfive_moves() or board.is_fivefold_repetition():
                    return headline_for(None), "Draw"
        return None

    def _show_game_over(self, info: tuple[str, str]) -> None:
        headline, reason = info
        self.best.setText(
            f'<span style="color:{UI_ACCENT_SOFT}; font-size:21px;'
            f' font-weight:800;">{headline}</span>')
        self.eval_text.setText(reason)
        self.live_pill.setText(
            f'<span style="color:{UI_ACCENT}">●</span> GAME OVER · '
            f'Ply {self.state.ply}')
        self.status.setText(f"Game over: {reason}")

    @safe_slot
    def refresh_status(self) -> None:
        if self._closing:
            return
        self._watchdog_tick()
        self._heartbeat_recovery()
        if self.state.updated_at:
            age = time.time() - self.state.updated_at
            if age > 4 and self._game_over_info() is None:
                self.status.setText(f"No data {int(age)}s (bridge listening)")
        if self.debug.isVisible():
            self._refresh_debug(
                "waiting" if not self.state.updated_at else "")

    @safe_slot
    def _heartbeat_recovery(self) -> None:
        """State pushes are a heartbeat: if they keep arriving but the
        analysis pipeline is not covering the current ply (engine died,
        worker exited, start failed), revive it automatically."""
        if self._closing or self._engine_restarting:
            return
        now = time.time()
        if now - self._last_recovery_at < 5:
            return
        if not self.state.updated_at or now - self.state.updated_at > 10:
            return
        if not self.state.fen or not self.state.ply:
            return
        if self._game_over_info() is not None:
            return
        covered = int(self._last_analysis_payload.get("ply") or 0)
        with self._work_lock:
            running = self._analysis_running
        if not self.engine.is_running:
            if getattr(self, "_deferred_started", False):
                self._last_recovery_at = now
                self.status.setText("Engine আবার চালু করছি…")
                self._restart_engine_async(self.engine)
            return
        if covered < int(self.state.ply) and not running:
            self._last_recovery_at = now
            self.status.setText("Analysis আবার চালু করছি…")
            self.append_log(
                f"Heartbeat recovery: ply {self.state.ply} not covered "
                f"(payload ply {covered}), requeueing")
            self.last_analyzed_fen = ""
            self.analyze_current(auto=True)
            self._review_requested_text = ""
            self.start_full_review()

    @safe_slot
    def copy_fen(self) -> None:
        if self.state.fen:
            QApplication.clipboard().setText(self.state.fen)
            self.append_log("FEN copied")

    @safe_slot
    def copy_moves(self) -> None:
        if self.state.moves_text:
            QApplication.clipboard().setText(self.state.moves_text)
            self.append_log("Moves copied")

    @safe_slot
    def analyze_current(self, auto: bool = False) -> None:
        fen = self.state.fen.strip()
        if not fen:
            if not auto:
                self.status.setText("No FEN")
            return
        if not self.engine.is_running:
            if not auto:
                self.status.setText("Engine not ready yet... (wait)")
                self.append_log("Engine not ready yet")
            return
        ply_now = int(self.state.ply or 0)
        if auto and fen == self.last_analyzed_fen and \
                int(self._last_analysis_payload.get("ply") or 0) >= ply_now > 0:
            return
        self.last_analyzed_fen = fen
        ply = int(self.state.ply or len(parse_moves_text(self.state.moves_text)))
        depth = int(self.depth.value())
        multipv = int(self.multipv.value())
        self.status.setText("Analyzing...")

        # Latest-only queue: in a fast game, stale positions are dropped
        # and the running search is stopped instead of piling up threads
        # that fight over the engine (that was freezing/crashing the UI).
        with self._work_lock:
            self._analysis_pending = (fen, ply, depth, multipv)
            already_running = self._analysis_running
            if not already_running:
                self._analysis_running = True
                self._analysis_running_since = time.time()
        if already_running:
            try:
                self.engine.request_stop()
            except Exception:
                pass
            return
        threading.Thread(target=self._analysis_worker, daemon=True).start()

    def _analysis_worker(self) -> None:
        token = self._worker_token
        while True:
            if token != self._worker_token:
                return
            with self._work_lock:
                job = self._analysis_pending
                self._analysis_pending = None
                if job is None or self._closing:
                    self._analysis_running = False
                    return
            fen, ply, depth, multipv = job
            try:
                board = chess.Board(fen)
            except Exception:
                continue
            try:
                result = self._analyse(
                    board, depth=depth, multipv=multipv, kind="analysis")
            except Exception as exc:
                if not self._closing:
                    self._note_engine_failure(exc, "analysis")
                with self._work_lock:
                    self._analysis_running = False
                    self._analysis_pending = None
                return
            # A newer move arrived while searching: drop this stale
            # result, the loop will analyze the latest position next.
            with self._work_lock:
                superseded = self._analysis_pending is not None
            if superseded or self._closing:
                continue
            # Seed the review cache: the current position's analysis
            # is exactly what classifying the last move needs, so the
            # review worker / learning fast path can reuse it free.
            if len(self._review_cache) > 600:
                self._review_cache.clear()
            self._review_cache[(fen, depth)] = result
            quality = "Unknown"
            prev = self.prev_result_by_ply.get(ply - 1)
            curr_cp = score_to_white_cp(result)
            prev_cp = score_to_white_cp(prev)
            if prev and curr_cp is not None and prev_cp is not None and ply > 0:
                quality = classify_move(prev_cp, curr_cp, ply % 2 == 1)
            self._engine_failures = 0
            self.prev_result_by_ply[ply] = result
            if len(self.prev_result_by_ply) > 300:
                self.prev_result_by_ply = {
                    k: v for k, v in self.prev_result_by_ply.items()
                    if k >= ply - 5
                }
            # Emit to GUI thread through a queued signal. QTimer.singleShot from
            # this worker thread has no Qt event loop, so UI updates never ran.
            # Guarded: an exception here must not kill the worker with
            # _analysis_running stuck True (that froze review forever).
            try:
                self.signals.analysis_result.emit(result, quality, ply)
            except Exception:
                pass

    @safe_slot
    def apply_analysis_result(self, result: EngineAnalysisResult, quality: str, ply: int) -> None:
        if self._closing:
            return
        # Game already finished: keep the game-over banner, but still
        # advance the shared payload ply/fen so the overlay does not
        # keep showing feedback for the move before mate.
        if self._game_over_info() is not None:
            payload = dict(self._last_analysis_payload)
            payload.update({"ok": True, "ply": int(self.state.ply or ply),
                            "fen": self.state.fen, "bestMove": "",
                            "bestUci": "", "quality": quality})
            self._last_analysis_payload = payload
            return
        self.last_result = result
        self.eval.setText(result.evaluation_text)
        cp = score_to_white_cp(result)
        self.eval_bar.set_eval_cp(cp)
        if result.best_line is not None and result.best_line.mate is not None:
            mate = result.best_line.mate
            self.eval_text.setText(
                f"White mates in {mate}" if mate > 0
                else f"Black mates in {abs(mate)}")
        elif cp is None:
            self.eval_text.setText("")
        elif cp >= 150:
            self.eval_text.setText("White is much better")
        elif cp >= 20:
            self.eval_text.setText("White slightly better")
        elif cp > -20:
            self.eval_text.setText("Equal position")
        elif cp > -150:
            self.eval_text.setText("Black slightly better")
        else:
            self.eval_text.setText("Black is much better")
        best_move = result.best_line.pv_san[0] if result.best_line and result.best_line.pv_san else "-"
        fen_parts = self.state.fen.split()
        turn_side = "W" if len(fen_parts) > 1 and fen_parts[1] == "w" else "B"
        best_line_text = ""
        if result.best_line is not None and result.best_line.pv_san:
            best_line_text = " ".join(result.best_line.pv_san[:6])
        self.best.setText(
            f'<span style="color:{UI_TEXT_ON_DARK}; font-size:26px;">'
            f'{piece_icon(best_move, turn_side)}</span> '
            f'<span style="color:{UI_ACCENT_SOFT}; font-size:22px;'
            f' font-weight:800;">{best_move}</span>'
            f' &nbsp;<span style="color:{UI_MUTED_ON_DARK}; font-size:13px;">'
            f"{best_line_text}</span>"
        )
        self._set_quality_chip(quality)
        self._set_live_pill(ply)

        # Fill Top 3 table. Rank 1 is the engine's best move and is highlighted.
        self.top_table.setRowCount(0)
        for line in result.lines:
            rank = int(getattr(line, "rank", 0) or 0)
            move = line.pv_san[0] if line.pv_san else "-"
            pv = " ".join(line.pv_san[:6])
            row = self.top_table.rowCount()
            self.top_table.insertRow(row)
            self.top_table.setRowHeight(row, 30)
            cells = [str(rank or row + 1), move_with_icon(move, turn_side),
                     line.score_text, pv]
            is_best = rank == 1 or (rank == 0 and row == 0)
            for c, val in enumerate(cells):
                item = QTableWidgetItem(val)
                item.setForeground(QColor(UI_TEXT_ON_DARK))
                if is_best:
                    font = item.font()
                    font.setBold(True)
                    item.setFont(font)
                    item.setBackground(QColor(UI_INK_SOFT))
                    item.setForeground(
                        QColor(UI_ACCENT_SOFT if c == 1 else "#7ee787"))
                elif c == 3:
                    item.setForeground(QColor(UI_MUTED_ON_DARK))
                self.top_table.setItem(row, c, item)

        # Share with the browser overlay so it does not need to run its
        # own slow Stockfish search for the same position.
        best_line = result.best_line
        self._last_analysis_payload = {
            "ok": True,
            "ply": ply,
            "fen": self.state.fen,
            "evalText": result.evaluation_text,
            "whiteCp": cp,
            "bestMove": best_move,
            "bestUci": (best_line.pv_uci[0]
                        if best_line is not None and best_line.pv_uci else ""),
            "turn": turn_side,
            "quality": quality,
            "depth": result.depth,
            "lines": [
                {"move": (line.pv_san[0] if line.pv_san else "-"),
                 "eval": line.score_text,
                 "pv": " ".join(line.pv_san[:6])}
                for line in result.lines
            ],
        }
        self.status.setText(f"Ready ply {ply} d{result.depth} ({result.engine_name})")
        self.append_log(f"Analysis ready: ply {ply}, best={best_move}, eval={result.evaluation_text}")

    def start_full_review(self) -> None:
        """Classify every move (Best/Good/Mistake/Blunder) in the table.

        Incremental + single-flight: results are cached per position, so
        a new move only analyzes the ONE new position instead of the
        whole game again, and rapid moves replace the pending review
        instead of spawning competing threads. This was the main cause
        of slowness/freezing in fast games.
        """
        moves_text = self.state.moves_text.strip()
        if not moves_text:
            return
        # Repeated identical state pushes (game-over dialog text churn,
        # overlay re-pushes) must not invalidate a running/finished
        # review — that left rows stuck at eval '--' / quality '...'.
        if moves_text == self._review_completed_text:
            return
        with self._work_lock:
            pending_text = self._review_pending[1] if self._review_pending else ""
        if moves_text == self._review_requested_text and (
                pending_text == moves_text
                or (self._review_running
                    and time.time() - self._review_started_at < 120)):
            return
        self._review_requested_text = moves_text
        self._review_started_at = time.time()
        gen = self.review_generation + 1
        self.review_generation = gen
        # Depth 8: one position must finish in ~1s so the latest
        # move's verdict lands during live play.
        depth = max(6, min(8, int(self.depth.value())))
        # Drop classified rows that no longer match this move list
        # (new game); rows for the same moves survive across jobs.
        tokens = parse_moves_text(moves_text)
        with self.review_lock:
            self._review_rows_by_index = {
                i: r for i, r in self._review_rows_by_index.items()
                if 1 <= i <= len(tokens) and r.get("move") == tokens[i - 1]}
            self.review_rows = [self._review_rows_by_index[i]
                                for i in sorted(self._review_rows_by_index)]
        with self._work_lock:
            self._review_pending = (gen, moves_text, self.state.fen, depth)
            already_running = self._review_running
            if not already_running:
                self._review_running = True
        if already_running:
            return
        threading.Thread(target=self._review_worker, daemon=True).start()

    def _make_review_row(self, i: int, san: str, boards, played_moves,
                         results) -> dict[str, Any]:
        moved_by_white = boards[i - 1].turn == chess.WHITE
        info = self._classify_row(
            index=i, san=san, board_before=boards[i - 1],
            board_after=boards[i], played=played_moves[i - 1],
            result_before=results.get(i - 1),
            result_after=results.get(i))
        return {
            "index": i, "move": san,
            "side": "W" if moved_by_white else "B",
            "eval": self._eval_text(results.get(i), boards[i]),
            "quality": info["simpleQuality"],
            "label": info["quality"],
            "explanation": info["explanation"],
            "bestMove": info["bestMove"],
            "bestUci": info["bestUci"],
            "cpLoss": info["cpLoss"],
            "category": info["category"],
        }

    def _publish_review_rows(self, gen: int,
                             new_rows: list[dict[str, Any]]) -> None:
        """Merge freshly classified rows and emit a snapshot.

        Called from the review worker after EACH position finishes,
        so classifiedPly advances move by move during live play.
        Already-classified rows are never discarded by a new move.
        """
        if not new_rows or self._closing:
            return
        tokens = parse_moves_text(self.state.moves_text or "")
        with self.review_lock:
            for row in new_rows:
                i = int(row.get("index") or 0)
                if 1 <= i <= len(tokens) and row.get("move") == tokens[i - 1]:
                    self._review_rows_by_index[i] = row
            self.review_rows = [self._review_rows_by_index[i]
                                for i in sorted(self._review_rows_by_index)]
            snapshot = list(self.review_rows)
        try:
            self.signals.review_result.emit(gen, snapshot)
        except Exception:
            pass

    def _review_worker(self) -> None:
        token = self._worker_token
        while True:
            if token != self._worker_token:
                return
            with self._work_lock:
                job = self._review_pending
                self._review_pending = None
                if job is None or self._closing:
                    self._review_running = False
                    return
            gen, moves_text, target_fen, depth = job
            if not self.engine.is_running:
                # Do not lose the job: retry shortly once engine is up.
                time.sleep(0.5)
                with self._work_lock:
                    if self._review_pending is None and not self._closing:
                        self._review_pending = job
                        continue
                continue
            try:
                fens, sans = fens_from_moves(moves_text, target_fen)
            except Exception:
                continue
            if not sans:
                continue
            boards = [chess.Board()]
            played_moves: list[chess.Move | None] = []
            board = chess.Board()
            for san in sans:
                try:
                    mv = board.parse_san(san)
                except Exception:
                    mv = None
                played_moves.append(mv)
                if mv is not None:
                    board.push(mv)
                boards.append(board.copy())
            n = len(sans)
            results: dict[int, EngineAnalysisResult | None] = {}
            published: set[int] = set()
            with self.review_lock:
                already = {i for i, r in self._review_rows_by_index.items()
                           if i <= n and r.get("move") == sans[i - 1]}

            def publish_ready() -> None:
                ready = []
                for i in range(1, n + 1):
                    if i in published or i in already:
                        continue
                    # Move i needs the position before it (best move /
                    # eval) and after it; game-over after needs none.
                    if (i - 1) in results and (
                            i in results or boards[i].is_game_over()):
                        if results.get(i - 1) is None and not boards[i].is_game_over():
                            continue
                        ready.append(self._make_review_row(
                            i, sans[i - 1], boards, played_moves, results))
                        published.add(i)
                if ready:
                    self._publish_review_rows(gen, ready)

            # Latest positions first: classifying the last move needs
            # boards[n] + boards[n-1]; the move before needs n-2.
            # Then backfill earlier positions in order. A newer job
            # switches us over between searches, but rows published
            # so far stay published (that was the stuck-pending bug:
            # aborting discarded everything and emitted nothing).
            order = [n, n - 1, n - 2] + list(range(0, max(0, n - 2)))
            seen_pos: set[int] = set()
            superseded = False
            for pos in order:
                if pos in seen_pos or pos < 0 or pos > n:
                    continue
                seen_pos.add(pos)
                if self._closing:
                    superseded = True
                    break
                board_i = boards[pos]
                if board_i.is_game_over():
                    results[pos] = None
                    publish_ready()
                    continue
                fen_i = board_i.fen()
                cached = self._cached_result(fen_i)
                if cached is not None:
                    results[pos] = cached
                    publish_ready()
                    continue
                # No analysis-priority wait: engine_lock serializes
                # searches, and waiting up to 1.5s per position while
                # analysis ran every move starved classification.
                try:
                    cached = self._cached_result(fen_i)
                    if cached is not None:
                        results[pos] = cached
                    else:
                        r = self._analyse(
                            board_i, depth=depth, multipv=1, kind="review")
                        if len(self._review_cache) > 600:
                            self._review_cache.clear()
                        self._review_cache[(fen_i, depth)] = r
                        results[pos] = r
                except Exception as exc:
                    results[pos] = None
                    if not self._closing:
                        self._note_engine_failure(exc, "review")
                    superseded = True
                    break
                publish_ready()
                with self._work_lock:
                    newer = (self._review_pending is not None
                             and self._review_pending[1] != moves_text)
                if newer:
                    # Latest move changed: go classify that instead.
                    # Backfill resumes in the newer job from cache.
                    superseded = True
                    break
            if not superseded:
                publish_ready()
                with self.review_lock:
                    complete = all(
                        i in self._review_rows_by_index
                        for i in range(1, n + 1))
                if complete:
                    self._review_completed_text = moves_text

    @safe_slot
    def apply_review_result(self, gen: int, rows: list[dict[str, Any]]) -> None:
        if self._closing:
            return
        # Incremental snapshots may have gaps (latest classified,
        # earlier backfill pending): merge by ply, never shrink.
        tokens = parse_moves_text(self.state.moves_text or "")
        with self.review_lock:
            for row in rows:
                i = int(row.get("index") or 0)
                if 1 <= i <= len(tokens) and row.get("move") == tokens[i - 1]:
                    self._review_rows_by_index[i] = row
            self.review_rows = [self._review_rows_by_index[i]
                                for i in sorted(self._review_rows_by_index)]
            rows = list(self.review_rows)
        self._review_applied_gen = max(self._review_applied_gen, gen)
        user_side = self.effective_user_side()
        self.table.setRowCount(max(len(tokens),
                                   max((r["index"] for r in rows), default=0)))
        for row in rows:
            j = int(row["index"]) - 1
            self.table.setRowHeight(j, 30)
            num = str((row["index"] + 1) // 2) + ("." if row["index"] % 2 == 1 else "...")
            vals = [num, move_with_icon(row["move"], row["side"]),
                    row["side"], row["eval"], row["quality"]]
            for c, v in enumerate(vals):
                quality = str(v) if c == 4 else None
                raw = row["move"] if c == 1 else None
                self.table.setItem(
                    j, c, self._review_cell(v, row["side"], quality, raw=raw))
            # Quality as a coloured chip (item text kept underneath so
            # refresh_review_table can still see the row is reviewed).
            bg, fg = QUALITY_CHIP_COLORS.get(
                str(row["quality"]), QUALITY_CHIP_COLORS["Unknown"])
            chip = QLabel(str(row["quality"]).upper())
            chip.setAlignment(Qt.AlignCenter)
            chip.setStyleSheet(
                f"background:{bg}; color:{fg}; border-radius:9px;"
                " padding:2px 9px; font-size:10px; font-weight:800;")
            holder = QWidget()
            holder.setStyleSheet("background: transparent;")
            holder_layout = QHBoxLayout(holder)
            holder_layout.setContentsMargins(2, 4, 6, 4)
            holder_layout.addWidget(chip)
            holder_layout.addStretch(1)
            self.table.setCellWidget(j, 4, holder)

        # Auto-scroll to latest move so user doesn't have to scroll manually.
        if rows:
            self.table.scrollToBottom()
        self.table.viewport().update()

        # Directly answer "amar move best hoice naki" using the user's own last move.
        own = [r for r in rows if r["side"] == user_side]
        if own:
            last = own[-1]
            self.your_move.setText(
                f"Your last move: {move_with_icon(last['move'], last['side'])}"
                f"  (move {last['index']})")
            self._set_quality_chip(str(last["quality"]))

        game_over = self._game_over_info()
        if game_over is not None:
            self._show_game_over(game_over)
        elif tokens and len(rows) >= len(tokens):
            self.status.setText(f"Review ready ({len(rows)} moves)")
            self.append_log(f"Review ready: {len(rows)} moves classified")

    # ------------------------------------------------ post-game review API
    # Called from HTTP handler threads. Engine access is serialized with
    # engine_lock and results reuse _review_cache; GUI state is only read.

    def _analyse_cached(self, fen: str, depth: int = 8) -> EngineAnalysisResult | None:
        cached = self._review_cache.get((fen, depth))
        if cached is not None:
            return cached
        try:
            board = chess.Board(fen)
        except Exception:
            return None
        if board.is_game_over():
            return None
        try:
            cached = self._review_cache.get((fen, depth))
            if cached is not None:
                return cached
            result = self._analyse(board, depth=depth, multipv=1,
                                   kind="review")
        except Exception:
            return None
        if len(self._review_cache) > 600:
            self._review_cache.clear()
        self._review_cache[(fen, depth)] = result
        return result

    @staticmethod
    def _capped_white_cp(result: EngineAnalysisResult | None,
                         board: chess.Board) -> int:
        if board.is_checkmate():
            return -1500 if board.turn == chess.WHITE else 1500
        if board.is_stalemate() or board.is_insufficient_material() \
                or board.is_seventyfive_moves() or board.is_fivefold_repetition():
            return 0
        cp = score_to_white_cp(result)
        if cp is None:
            return 0
        return max(-1500, min(1500, cp))

    @staticmethod
    def _eval_text(result: EngineAnalysisResult | None, board: chess.Board) -> str:
        if board.is_checkmate():
            return "-M0" if board.turn == chess.WHITE else "M0"
        if board.is_stalemate() or board.is_insufficient_material():
            return "0.00"
        return result.evaluation_text if result is not None else "--"

    @staticmethod
    def _win_percent(cp_mover: int) -> float:
        return 50.0 + 50.0 * (2.0 / (1.0 + math.exp(-0.00368208 * cp_mover)) - 1.0)

    @classmethod
    def _move_accuracy(cls, cp_before: int, cp_after: int, moved_by_white: bool) -> float:
        sign = 1 if moved_by_white else -1
        win_before = cls._win_percent(sign * cp_before)
        win_after = cls._win_percent(sign * cp_after)
        acc = 103.1668 * math.exp(-0.04354 * max(0.0, win_before - win_after)) - 3.1669
        return max(0.0, min(100.0, acc))

    @staticmethod
    def _phase_of(index: int, board: chess.Board) -> str:
        if index <= 16:
            return "opening"
        queens = len(board.pieces(chess.QUEEN, chess.WHITE)) \
            + len(board.pieces(chess.QUEEN, chess.BLACK))
        values = {chess.KNIGHT: 300, chess.BISHOP: 300,
                  chess.ROOK: 500, chess.QUEEN: 900}
        material = sum(
            values[pt] * (len(board.pieces(pt, chess.WHITE))
                          + len(board.pieces(pt, chess.BLACK)))
            for pt in values
        )
        if queens == 0 or material <= 3000:
            return "endgame"
        return "middlegame"

    @staticmethod
    def _explain_move(*, san: str, quality: str, cp_loss: int, best_san: str,
                      board_before: chess.Board, board_after: chess.Board,
                      played: chess.Move,
                      result_before: EngineAnalysisResult | None,
                      result_after: EngineAnalysisResult | None,
                      moved_by_white: bool) -> tuple[str, str]:
        """Return (category slug, Bangla explanation)."""
        best_text = best_san or "-"
        mate_before = result_before.best_line.mate if result_before and result_before.best_line else None
        mate_after = result_after.best_line.mate if result_after and result_after.best_line else None
        if board_after.is_checkmate():
            # Mover delivered mate; sign from White's perspective.
            mate_after = 1 if moved_by_white else -1
        mate_for_mover_before = mate_before is not None and (
            (moved_by_white and mate_before > 0)
            or (not moved_by_white and mate_before < 0))
        mate_for_mover_after = mate_after is not None and (
            (moved_by_white and mate_after > 0)
            or (not moved_by_white and mate_after < 0))
        mate_for_opp_after = mate_after is not None and mate_after != 0 and (
            (moved_by_white and mate_after < 0)
            or (not moved_by_white and mate_after > 0))
        played_is_best = bool(best_san) and san == best_san

        if quality in ("Best", "Good") and not (
                mate_for_mover_before and not mate_for_mover_after):
            if quality == "Best":
                return "best", f"দারুণ চাল! {san} প্রায় engine-এর সেরা চালের মতোই ভালো ছিল।"
            return "good", f"ভালো চাল। {san} position-টা ঠিকঠাক ধরে রেখেছে; সেরা ছিল {best_text}।"

        if mate_for_mover_before and not mate_for_mover_after and not played_is_best:
            return ("missed-mate",
                    f"এখানে checkmate-এর সুযোগ ছিল, কিন্তু {san} দিয়ে সেটা মিস হয়েছে। "
                    f"সঠিক চাল ছিল {best_text}।")
        if mate_for_opp_after and cp_loss >= 80:
            return ("allowed-mate",
                    f"{san} চালের পর প্রতিপক্ষ checkmate-এর আক্রমণ পেয়ে গেছে। "
                    f"এর বদলে {best_text} খেললে রাজা নিরাপদ থাকত।")

        # Hung piece: opponent's best reply captures the piece just moved.
        if result_after is not None and result_after.best_line is not None \
                and result_after.best_line.pv_uci and cp_loss >= 80:
            try:
                reply = chess.Move.from_uci(result_after.best_line.pv_uci[0])
                if reply.to_square == played.to_square \
                        and board_after.is_capture(reply):
                    captured = board_after.piece_at(played.to_square)
                    if captured is not None and captured.piece_type != chess.PAWN:
                        return ("hung-piece",
                                f"{san} দিয়ে piece-টা অরক্ষিত জায়গায় গেছে, প্রতিপক্ষ "
                                f"সেটা ফ্রি খেয়ে নিতে পারে। সেরা চাল ছিল {best_text}।")
            except Exception:
                pass

        # Missed capture: the best move won material by capturing.
        if result_before is not None and result_before.best_line is not None \
                and result_before.best_line.pv_uci and not played_is_best \
                and cp_loss >= 80:
            try:
                best_move = chess.Move.from_uci(result_before.best_line.pv_uci[0])
                if board_before.is_capture(best_move):
                    victim = board_before.piece_at(best_move.to_square)
                    if victim is not None and victim.piece_type != chess.PAWN:
                        return ("missed-capture",
                                f"এখানে ফ্রি piece খাওয়ার সুযোগ ছিল, কিন্তু {san} "
                                f"দিয়ে সেটা নেওয়া হয়নি। সঠিক চাল ছিল {best_text}।")
            except Exception:
                pass

        pawns = cp_loss / 100.0
        if quality == "Blunder":
            return ("blunder",
                    f"{san} বড় ভুল ছিল; এতে প্রায় {pawns:.1f} pawn-এর সুবিধা "
                    f"নষ্ট হয়েছে। সেরা চাল ছিল {best_text}।")
        if quality == "Mistake":
            return ("mistake",
                    f"{san} ঠিক চাল ছিল না; প্রায় {pawns:.1f} pawn পিছিয়ে "
                    f"গেছেন। এর বদলে {best_text} ভালো ছিল।")
        return ("inaccuracy",
                f"{san} একটু দুর্বল চাল; সুবিধা কিছুটা কমে গেছে। "
                f"সেরা চাল ছিল {best_text}।")

    @staticmethod
    def _puzzle_hint(category: str) -> str:
        return {
            "missed-mate": "ইঙ্গিত: check দিয়ে শুরু হয় এমন চাল খুঁজুন, রাজার পালানোর ঘরগুলো দেখুন।",
            "allowed-mate": "ইঙ্গিত: আগে নিজের রাজার নিরাপত্তা দেখুন, তারপর পাল্টা আক্রমণ খুঁজুন।",
            "hung-piece": "ইঙ্গিত: কোন piece আক্রান্ত আছে দেখুন; সেটা বাঁচান বা রক্ষা করুন।",
            "missed-capture": "ইঙ্গিত: প্রতিপক্ষের কোন piece অরক্ষিত আছে, সেটা খুঁজুন।",
        }.get(category, "ইঙ্গিত: সব check, capture আর threat একে একে পরীক্ষা করুন।")

    # ------------------------------------------------ Learning Mode data
    _PIECE_BN = {chess.KING: "রাজা", chess.QUEEN: "মন্ত্রী",
                 chess.ROOK: "নৌকা", chess.BISHOP: "গজ",
                 chess.KNIGHT: "ঘোড়া", chess.PAWN: "প্যাদা"}
    _GOOD_LABELS = ("Brilliant", "Great", "Best", "Excellent", "Good", "Book")
    _BAD_LABELS = ("Mistake", "Miss", "Blunder")

    def _cached_result(self, fen: str) -> EngineAnalysisResult | None:
        """Best cached analysis for a fen at any depth (review worker
        caches at the UI depth, learning asks at depth 8)."""
        best: EngineAnalysisResult | None = None
        best_depth = -1
        for (cached_fen, depth), result in list(self._review_cache.items()):
            if cached_fen == fen and depth > best_depth:
                best, best_depth = result, depth
        return best

    def _hint_for_best(self, board: chess.Board,
                       best_uci: str) -> tuple[str, str]:
        """(Bangla hint without naming the move, Bangla piece name)."""
        try:
            move = chess.Move.from_uci(best_uci)
            piece = board.piece_at(move.from_square)
        except Exception:
            return "সব check, capture আর threat একে একে পরীক্ষা করো।", ""
        if piece is None or move not in board.legal_moves:
            return "সব check, capture আর threat একে একে পরীক্ষা করো।", ""
        piece_bn = self._PIECE_BN.get(piece.piece_type, "")
        after = board.copy()
        after.push(move)
        if board.is_castling(move):
            return "রাজাকে নিরাপদ জায়গায় নেওয়ার সময় হয়েছে।", piece_bn
        if move.promotion:
            return "প্যাদাটাকে শেষ সারিতে পৌঁছে বড় piece বানাও।", piece_bn
        if after.is_checkmate():
            return "প্রতিপক্ষের রাজা আটকে আছে — শেষ আঘাতটা খুঁজো।", piece_bn
        if after.is_check():
            return f"{piece_bn} দিয়ে check দেওয়ার সুযোগ আছে, রাজার পালানোর ঘরগুলো দেখো।", piece_bn
        victim = board.piece_at(move.to_square)
        if victim is not None:
            if victim.piece_type == chess.PAWN:
                return f"{piece_bn} দিয়ে একটা প্যাদা ফ্রি পাওয়া যাচ্ছে কিনা দেখো।", piece_bn
            return f"প্রতিপক্ষের একটা piece অরক্ষিত আছে — {piece_bn} দিয়ে সেটা ধরো।", piece_bn
        if piece.piece_type in (chess.KNIGHT, chess.BISHOP) \
                and chess.square_rank(move.from_square) in (0, 7):
            return f"পেছনে পড়ে থাকা {piece_bn}-টাকে খেলায় আনো, মাঝখানের দিকে।", piece_bn
        if piece.piece_type == chess.PAWN \
                and chess.square_file(move.to_square) in (3, 4):
            return "মাঝখান দখল করার প্যাদা চালটা খুঁজো।", piece_bn
        # Attack: best move creates a threat on an opponent piece.
        opp = chess.BLACK if board.turn == chess.WHITE else chess.WHITE
        for sq in after.attacks(move.to_square):
            target = after.piece_at(sq)
            if target is not None and target.color == opp \
                    and target.piece_type != chess.PAWN:
                return f"{piece_bn} দিয়ে প্রতিপক্ষের piece-কে আক্রমণ করার চাল আছে।", piece_bn
        if piece.piece_type == chess.KING:
            return "রাজার নিরাপত্তা আগে — রাজাকে সুরক্ষিত জায়গায় রাখো।", piece_bn
        return f"{piece_bn}-এর সবচেয়ে সক্রিয় জায়গাটা খুঁজো, যেখান থেকে সে বেশি ঘর নিয়ন্ত্রণ করে।", piece_bn

    def _learning_payload(self, payload: dict[str, Any]) -> dict[str, Any]:
        """Learning feedback built ONLY from already-classified review
        rows + the last analysis result. This runs on an HTTP thread
        on every overlay poll: it must never run engine searches or
        take engine_lock (that starved current analysis + review and
        froze everything in long games). Unclassified latest moves
        are reported as pending instead of being computed here."""
        user_side = self.effective_user_side()
        tokens = parse_moves_text(self.state.moves_text or "")
        ply = int(payload.get("ply") or self.state.ply or len(tokens))
        rows = list(self.review_rows)
        by_index = {int(r.get("index") or 0): r for r in rows}
        base: dict[str, Any] = {
            "ply": ply, "userSide": user_side, "lastUserMove": None,
            "lastMove": None, "opponentMistakes": 0, "moves": [],
            "streak": 0, "mistakes": 0, "hintText": "", "hintPiece": "",
            "classifiedPly": 0,
            "pendingPly": 1 if tokens else None,
        }
        # Hint from the payload's existing best move (no search here),
        # only on the user's own turn.
        try:
            board_now = chess.Board(str(payload.get("fen") or self.state.fen))
            if (board_now.turn == chess.WHITE) == (user_side == "W") \
                    and not board_now.is_game_over():
                hint_text, hint_piece = self._hint_for_best(
                    board_now, str(payload.get("bestUci") or ""))
                base["hintText"], base["hintPiece"] = hint_text, hint_piece
        except Exception:
            pass
        if not tokens:
            return base

        # Fast path: classify the last two moves from cached results
        # only (previous-position best/eval + current analysis, both
        # already in _review_cache). No engine search here; this just
        # avoids waiting for the review worker's next emit.
        try:
            boards = [chess.Board()]
            played: list[chess.Move | None] = []
            b = chess.Board()
            for san in tokens:
                try:
                    mv = b.parse_san(san)
                except Exception:
                    mv = None
                played.append(mv)
                if mv is not None:
                    b.push(mv)
                boards.append(b.copy())
            results: dict[int, EngineAnalysisResult | None] = {}
            fresh: list[dict[str, Any]] = []
            for i in range(max(1, len(tokens) - 1), len(tokens) + 1):
                if i in by_index and by_index[i].get("move") == tokens[i - 1]:
                    continue
                for pos in (i - 1, i):
                    if pos not in results:
                        results[pos] = (None if boards[pos].is_game_over()
                                        else self._cached_result(boards[pos].fen()))
                if results.get(i - 1) is None and not boards[i].is_game_over():
                    continue
                if results.get(i) is None and not boards[i].is_game_over():
                    continue
                row = self._make_review_row(
                    i, tokens[i - 1], boards, played, results)
                by_index[i] = row
                fresh.append(row)
            if fresh:
                with self.review_lock:
                    for row in fresh:
                        self._review_rows_by_index[int(row["index"])] = row
                    self.review_rows = [
                        self._review_rows_by_index[k]
                        for k in sorted(self._review_rows_by_index)]
        except Exception:
            pass

        move_list: list[dict[str, Any]] = []
        classified: list[dict[str, Any]] = []
        for i, san in enumerate(tokens, start=1):
            side = "W" if i % 2 == 1 else "B"
            row = by_index.get(i)
            label = None
            if row is not None and row.get("move") == san:
                label = row.get("label") or row.get("quality")
                if label in ("?", "Unknown"):
                    label = None
            move_list.append({
                "ply": i, "moveNo": (i + 1) // 2,
                "side": "user" if side == user_side else "opponent",
                "san": san, "quality": label})
            if label is not None and row is not None:
                classified.append(row)
        # classifiedPly = highest classified ply (latest-first
        # review may leave earlier gaps backfilling; the verdict for
        # the last move must not wait for those). pendingPly = first
        # unclassified ply, pendingSince = when it was first seen.
        classified_ply = max(
            (e["ply"] for e in move_list if e["quality"] is not None),
            default=0)
        first_pending = next(
            (e["ply"] for e in move_list if e["quality"] is None), None)
        base["moves"] = move_list
        base["classifiedPly"] = classified_ply
        base["latestClassifiedPly"] = classified_ply
        base["pendingPly"] = first_pending
        if first_pending is None:
            self._pending_since.clear()
            base["pendingSince"] = None
        else:
            since = self._pending_since.setdefault(first_pending, time.time())
            base["pendingSince"] = since

        def entry_of(row: dict[str, Any]) -> dict[str, Any]:
            return {
                "ply": int(row.get("index") or 0),
                "san": row.get("move") or "",
                "quality": row.get("label") or row.get("quality"),
                "explanation": row.get("explanation") or "",
                "bestMove": row.get("bestMove") or "",
                "bestUci": row.get("bestUci") or "",
                "cpLoss": int(row.get("cpLoss") or 0),
            }

        user_rows = [r for r in classified if r.get("side") == user_side]
        opp_rows = [r for r in classified if r.get("side") != user_side]
        if classified:
            last = classified[-1]
            entry = entry_of(last)
            if last.get("side") != user_side and \
                    entry["quality"] in self._BAD_LABELS:
                entry = dict(entry)
                entry["explanation"] = (
                    "প্রতিপক্ষ ভুল করেছে — সুযোগটা কাজে লাগাও! "
                    + str(entry["explanation"]))
            base["lastMove"] = {
                "side": "user" if last.get("side") == user_side else "opponent",
                **entry}
        if user_rows:
            base["lastUserMove"] = entry_of(user_rows[-1])
        streak = 0
        for row in reversed(user_rows):
            if (row.get("label") or row.get("quality")) in self._GOOD_LABELS:
                streak += 1
            else:
                break
        base["streak"] = streak
        base["mistakes"] = sum(
            1 for r in user_rows
            if (r.get("label") or r.get("quality")) in self._BAD_LABELS)
        base["opponentMistakes"] = sum(
            1 for r in opp_rows
            if (r.get("label") or r.get("quality")) in self._BAD_LABELS)
        return base

    def api_analysis(self) -> dict[str, Any]:
        payload = dict(self._last_analysis_payload)
        try:
            payload["learning"] = self._learning_payload(payload)
        except Exception:
            payload.setdefault("learning", {
                "ply": int(payload.get("ply") or 0),
                "userSide": self.effective_user_side(),
                "lastUserMove": None, "lastMove": None,
                "opponentMistakes": 0, "moves": [],
                "streak": 0, "mistakes": 0,
                "hintText": "", "hintPiece": "",
                "classifiedPly": 0, "pendingPly": None,
            })
        return payload

    @staticmethod
    def _moves_text(sans: list[str]) -> str:
        parts = []
        for i in range(0, len(sans), 2):
            chunk = f"{i // 2 + 1}. {sans[i]}"
            if i + 1 < len(sans):
                chunk += f" {sans[i + 1]}"
            parts.append(chunk)
        return " ".join(parts)

    REVIEW_LABELS = ("Brilliant", "Great", "Best", "Excellent", "Good",
                     "Book", "Inaccuracy", "Mistake", "Miss", "Blunder")

    @staticmethod
    def _is_sacrifice(board_before: chess.Board, board_after: chess.Board,
                      played: chess.Move, moved_by_white: bool) -> bool:
        """Moved piece is left en prise to a cheaper/equal attacker."""
        piece = board_after.piece_at(played.to_square)
        if piece is None or piece.piece_type in (chess.PAWN, chess.KING):
            return False
        values = {chess.PAWN: 100, chess.KNIGHT: 300, chess.BISHOP: 300,
                  chess.ROOK: 500, chess.QUEEN: 900, chess.KING: 10000}
        opp = chess.BLACK if moved_by_white else chess.WHITE
        own = chess.WHITE if moved_by_white else chess.BLACK
        attackers = board_after.attackers(opp, played.to_square)
        if not attackers:
            return False
        cheapest = min(values[board_after.piece_at(sq).piece_type]
                       for sq in attackers
                       if board_after.piece_at(sq) is not None)
        defenders = board_after.attackers(own, played.to_square)
        captured = board_before.piece_at(played.to_square)
        capture_sac = (captured is not None
                       and values[captured.piece_type] < values[piece.piece_type])
        return bool(capture_sac or cheapest <= values[piece.piece_type]) \
            and (not defenders or cheapest < values[piece.piece_type])

    @staticmethod
    def _mate_white(result: EngineAnalysisResult | None,
                    board: chess.Board) -> tuple[int, int] | None:
        """(sign, distance): sign +1 White mates, -1 Black mates."""
        if board.is_checkmate():
            return (-1, 0) if board.turn == chess.WHITE else (1, 0)
        if result is not None and result.best_line is not None \
                and result.best_line.mate:
            mate = result.best_line.mate
            return (1, mate) if mate > 0 else (-1, -mate)
        return None

    @classmethod
    def _effective_cp_loss(cls, *, cp_before: int, cp_after: int,
                           moved_by_white: bool,
                           result_before: EngineAnalysisResult | None,
                           result_after: EngineAnalysisResult | None,
                           board_before: chess.Board,
                           board_after: chess.Board) -> int:
        """Mate-aware cp loss. Capped cp alone labels every move of a
        forced-mate sequence Blunder (mate score jumps); this does not."""
        if board_after.is_checkmate():
            return 0
        sign = 1 if moved_by_white else -1
        raw = (cp_before - cp_after) if moved_by_white else (cp_after - cp_before)
        capped = min(1500, max(0, raw))
        mate_b = cls._mate_white(result_before, board_before)
        mate_a = cls._mate_white(result_after, board_after)
        for_b = mate_b is not None and mate_b[0] == sign
        for_a = mate_a is not None and mate_a[0] == sign
        against_b = mate_b is not None and mate_b[0] == -sign
        against_a = mate_a is not None and mate_a[0] == -sign
        if for_b and for_a:
            extra = mate_a[1] - max(0, mate_b[1] - 1)
            return min(120, max(0, extra) * 30)
        if against_b and against_a:
            shortened = mate_b[1] - mate_a[1]
            return 0 if shortened <= 0 else min(150, shortened * 40)
        if against_a and not against_b:
            # Walked into forced mate: blunder unless already crushed.
            return 1500 if sign * cp_before > -700 else 300
        if for_b and not for_a:
            return max(capped, 300)
        return capped

    @classmethod
    def _classify_row(cls, *, index: int, san: str,
                      board_before: chess.Board, board_after: chess.Board,
                      played: chess.Move | None,
                      result_before: EngineAnalysisResult | None,
                      result_after: EngineAnalysisResult | None) -> dict[str, Any]:
        """Full classification for one move from existing results only."""
        moved_by_white = board_before.turn == chess.WHITE
        cp_before = cls._capped_white_cp(result_before, board_before)
        cp_after = cls._capped_white_cp(result_after, board_after)
        cp_loss = cls._effective_cp_loss(
            cp_before=cp_before, cp_after=cp_after,
            moved_by_white=moved_by_white, result_before=result_before,
            result_after=result_after, board_before=board_before,
            board_after=board_after)
        best_san, best_uci = "", ""
        if result_before is not None and result_before.best_line is not None:
            if result_before.best_line.pv_san:
                best_san = result_before.best_line.pv_san[0]
            if result_before.best_line.pv_uci:
                best_uci = result_before.best_line.pv_uci[0]
        simple = classify_move(cp_before, cp_after, moved_by_white)
        if board_after.is_checkmate():
            simple = "Best"
        elif cp_loss <= 20:
            simple = "Best"
        elif cp_loss <= 60 and simple in ("Mistake", "Blunder"):
            simple = "Good"
        if played is None:
            return {"quality": simple, "simpleQuality": simple,
                    "explanation": "", "bestMove": best_san,
                    "bestUci": best_uci, "cpLoss": cp_loss,
                    "category": ""}
        provisional = simple
        category, explanation = cls._explain_move(
            san=san, quality=provisional, cp_loss=cp_loss,
            best_san=best_san, board_before=board_before,
            board_after=board_after, played=played,
            result_before=result_before, result_after=result_after,
            moved_by_white=moved_by_white)
        quality = cls._classify_review_move(
            index=index, cp_loss=cp_loss, cp_before=cp_before,
            cp_after=cp_after, moved_by_white=moved_by_white,
            played_uci=played.uci(), best_uci=best_uci, category=category,
            board_before=board_before, board_after=board_after,
            played=played)
        played_best = bool(best_uci) and played.uci() == best_uci
        if board_after.is_checkmate():
            category = "checkmate"
            explanation = f"Checkmate! {san} দিয়ে খেলা শেষ করে দিলে।"
        elif quality == "Brilliant":
            category = "brilliant"
            explanation = (f"অসাধারণ! {san} piece উৎসর্গ করেও position "
                           f"শক্ত রেখেছে — এটা engine-এর সেরা চাল ছিল।")
        elif played_best and quality in cls._GOOD_LABELS:
            explanation = f"দারুণ চাল! {san} engine-এর সেরা চালটাই ছিল।"
        elif quality == "Great":
            category = "great"
            explanation = f"দারুণ চাল! {san} কঠিন position-এ সেরা সিদ্ধান্ত ছিল।"
        elif quality == "Book":
            category = "book"
            explanation = f"{san} opening theory-র চাল, position সমান আছে।"
        elif quality == "Excellent":
            category = "excellent"
            explanation = (f"খুব ভালো চাল। {san} প্রায় সেরা চালের মতোই "
                           f"ছিল; সেরা ছিল {best_san or '-'}।")
        elif quality == "Miss":
            explanation = ("সুযোগটা মিস হয়েছে, তবে position এখনো খারাপ "
                           f"হয়নি। সঠিক চাল ছিল {best_san or '-'}। "
                           + explanation)
        return {"quality": quality, "simpleQuality": simple,
                "explanation": explanation,
                "bestMove": "" if played_best else best_san,
                "bestUci": best_uci, "cpLoss": cp_loss,
                "category": category}

    @classmethod
    def _classify_review_move(cls, *, index: int, cp_loss: int,
                              cp_before: int, cp_after: int,
                              moved_by_white: bool, played_uci: str,
                              best_uci: str, category: str,
                              board_before: chess.Board,
                              board_after: chess.Board,
                              played: chess.Move) -> str:
        """Chess.com-style label approximation for the review page."""
        sign = 1 if moved_by_white else -1
        cp_before_mover = sign * cp_before
        cp_after_mover = sign * cp_after
        played_best = bool(best_uci) and played_uci == best_uci

        if board_after.is_checkmate():
            return "Great" if played_best or cp_before_mover < 300 else "Best"
        if category in ("missed-mate", "missed-capture") \
                and cp_loss >= 100 and cp_after_mover >= -80:
            return "Miss"
        if played_best and cp_loss <= 10 and cp_after_mover >= -50 \
                and cp_before_mover <= 300 \
                and cls._is_sacrifice(board_before, board_after, played,
                                      moved_by_white):
            return "Brilliant"
        if index <= 14 and cp_loss <= 35 and cp_after_mover >= -100:
            return "Book"
        if cp_loss <= 10:
            gives_check = board_after.is_check()
            captured = board_before.piece_at(played.to_square)
            values = {chess.PAWN: 100, chess.KNIGHT: 300, chess.BISHOP: 300,
                      chess.ROOK: 500, chess.QUEEN: 900}
            mover_piece = board_before.piece_at(played.from_square)
            winning_capture = (
                captured is not None and mover_piece is not None
                and values.get(captured.piece_type, 0)
                >= values.get(mover_piece.piece_type, 0)
                and cp_after_mover >= 100)
            saved = cp_before_mover <= -100 and cp_after_mover >= -50
            swing = cp_after_mover - cp_before_mover >= 80
            if saved or swing or (played_best and (gives_check or winning_capture)
                                  and cp_after_mover >= 100):
                return "Great"
        if played_best:
            return "Best"
        if cp_loss <= 20:
            return "Excellent"
        if cp_loss <= 60:
            return "Good"
        if cp_loss <= 120:
            return "Inaccuracy"
        if cp_loss <= 250:
            return "Mistake"
        return "Blunder"

    @staticmethod
    def _game_rating(accuracy: float | None) -> int | None:
        if accuracy is None:
            return None
        rating = 30.86 * accuracy - 1143
        rating = max(400.0, min(2800.0, rating))
        return int(round(rating / 50.0) * 50)

    @staticmethod
    def _stat_label(value: float | None) -> str | None:
        if value is None:
            return None
        if value >= 90:
            return "great"
        if value >= 80:
            return "good"
        if value >= 65:
            return "ok"
        return "bad"

    def _build_review_payload(self, *, source: str, boards: list[chess.Board],
                              moves: list[chess.Move], sans: list[str],
                              white_name: str, black_name: str, result: str,
                              user_side: str, pgn_text: str) -> dict[str, Any]:
        if not self.engine.is_running:
            return {"ok": False, "error": "Engine not ready yet... (wait)"}
        depth = 8
        results = [self._analyse_cached(b.fen(), depth) for b in boards]
        cps = [self._capped_white_cp(r, b) for r, b in zip(results, boards)]
        evals = [self._eval_text(r, b) for r, b in zip(results, boards)]

        rows: list[dict[str, Any]] = []
        counts = {side: {label: 0 for label in self.REVIEW_LABELS}
                  for side in ("white", "black")}
        tactic_sum = {"white": 0.0, "black": 0.0}
        tactic_n = {"white": 0, "black": 0}
        strategy_sum = {"white": 0.0, "black": 0.0}
        strategy_n = {"white": 0, "black": 0}
        acc_sum = {"white": 0.0, "black": 0.0}
        acc_n = {"white": 0, "black": 0}
        phase_sum = {ph: {"white": 0.0, "black": 0.0}
                     for ph in ("opening", "middlegame", "endgame")}
        phase_n = {ph: {"white": 0, "black": 0}
                   for ph in ("opening", "middlegame", "endgame")}

        for i, (move, san) in enumerate(zip(moves, sans), start=1):
            moved_by_white = boards[i - 1].turn == chess.WHITE
            side = "W" if moved_by_white else "B"
            side_key = "white" if moved_by_white else "black"
            cp_before, cp_after = cps[i - 1], cps[i]
            cp_loss = self._effective_cp_loss(
                cp_before=cp_before, cp_after=cp_after,
                moved_by_white=moved_by_white,
                result_before=results[i - 1], result_after=results[i],
                board_before=boards[i - 1], board_after=boards[i])
            provisional = classify_move(cp_before, cp_after, moved_by_white)
            acc = self._move_accuracy(cp_before, cp_after, moved_by_white)
            acc_sum[side_key] += acc
            acc_n[side_key] += 1
            phase = self._phase_of(i, boards[i - 1])
            phase_sum[phase][side_key] += acc
            phase_n[phase][side_key] += 1

            best_san, best_uci = "", ""
            rb = results[i - 1]
            if rb is not None and rb.best_line is not None:
                if rb.best_line.pv_san:
                    best_san = rb.best_line.pv_san[0]
                if rb.best_line.pv_uci:
                    best_uci = rb.best_line.pv_uci[0]
            category, explanation = self._explain_move(
                san=san, quality=provisional, cp_loss=cp_loss,
                best_san=best_san,
                board_before=boards[i - 1], board_after=boards[i], played=move,
                result_before=rb, result_after=results[i],
                moved_by_white=moved_by_white)
            quality = self._classify_review_move(
                index=i, cp_loss=cp_loss, cp_before=cp_before,
                cp_after=cp_after, moved_by_white=moved_by_white,
                played_uci=move.uci(), best_uci=best_uci, category=category,
                board_before=boards[i - 1], board_after=boards[i],
                played=move)
            counts[side_key][quality] += 1
            if quality == "Brilliant":
                category = "brilliant"
                explanation = (f"অসাধারণ! {san} piece উৎসর্গ করেও position "
                               f"শক্ত রেখেছে — এটা engine-এর সেরা চাল ছিল।")
            elif quality == "Great":
                category = "great"
                explanation = (f"দারুণ চাল! {san} কঠিন position-এ সেরা "
                               f"সিদ্ধান্ত ছিল।")
            elif quality == "Book":
                category = "book"
                explanation = f"{san} opening theory-র চাল, position সমান আছে।"
            elif quality == "Excellent":
                category = "excellent"
                explanation = (f"খুব ভালো চাল। {san} প্রায় সেরা চালের "
                               f"মতোই ছিল; সেরা ছিল {best_san or '-'}।")
            elif quality == "Miss":
                explanation = ("সুযোগটা মিস হয়েছে, তবে position এখনো "
                               f"খারাপ হয়নি। সঠিক চাল ছিল {best_san or '-'}। "
                               + explanation)
            is_tactical = (boards[i - 1].is_capture(move)
                           or boards[i].is_check()
                           or category in ("hung-piece", "missed-capture",
                                           "missed-mate", "allowed-mate",
                                           "brilliant"))
            if is_tactical:
                tactic_sum[side_key] += acc
                tactic_n[side_key] += 1
            elif phase == "middlegame":
                strategy_sum[side_key] += acc
                strategy_n[side_key] += 1
            rows.append({
                "index": i,
                "moveNo": (i + 1) // 2,
                "san": san,
                "side": side,
                "quality": quality,
                "evalBefore": evals[i - 1],
                "evalAfter": evals[i],
                "cpBefore": cp_before,
                "cpAfter": cp_after,
                "cpLoss": cp_loss,
                "bestMove": best_san,
                "bestUci": best_uci,
                "playedUci": move.uci(),
                "fenBefore": boards[i - 1].fen(),
                "fenAfter": boards[i].fen(),
                "category": category,
                "explanation": explanation,
                "phase": phase,
            })

        def avg(total: float, n: int) -> float | None:
            return round(max(0.0, min(100.0, total / n)), 1) if n else None

        turning = None
        if rows:
            worst = max(rows, key=lambda r: r["cpLoss"])
            if worst["cpLoss"] > 0:
                turning = {"index": worst["index"], "san": worst["san"],
                           "side": worst["side"], "cpLoss": worst["cpLoss"],
                           "quality": worst["quality"]}

        candidates = [r for r in rows if r["cpLoss"] >= 120 and r["bestUci"]]
        if source == "live":
            own = [r for r in candidates if r["side"] == user_side]
            pool = own if own else candidates
        else:
            pool = candidates
        chosen = sorted(pool, key=lambda r: -r["cpLoss"])[:5]
        puzzles = [{
            "id": f"p{r['index']}",
            "index": r["index"],
            "san": r["san"],
            "side": r["side"],
            "fen": r["fenBefore"],
            "solutionUci": r["bestUci"],
            "solutionSan": r["bestMove"],
            "cpLoss": r["cpLoss"],
            "category": r["category"],
            "hint": self._puzzle_hint(r["category"]),
        } for r in sorted(chosen, key=lambda r: r["index"])]

        accuracy = {"white": avg(acc_sum["white"], acc_n["white"]),
                    "black": avg(acc_sum["black"], acc_n["black"])}
        phases_acc = {ph: {"white": avg(phase_sum[ph]["white"], phase_n[ph]["white"]),
                           "black": avg(phase_sum[ph]["black"], phase_n[ph]["black"])}
                      for ph in ("opening", "middlegame", "endgame")}
        advanced_stats = {
            "opening": {side: self._stat_label(phases_acc["opening"][side])
                        for side in ("white", "black")},
            "tactics": {side: self._stat_label(
                avg(tactic_sum[side], tactic_n[side]))
                for side in ("white", "black")},
            "strategy": {side: self._stat_label(
                avg(strategy_sum[side], strategy_n[side])
                if strategy_n[side] else phases_acc["middlegame"][side])
                for side in ("white", "black")},
            "endgame": {side: self._stat_label(phases_acc["endgame"][side])
                        for side in ("white", "black")},
        }
        skills = {side: max(0, counts[side]["Great"]
                             + counts[side]["Brilliant"]
                             - counts[side]["Blunder"])
                  for side in ("white", "black")}
        user_key = "white" if user_side == "W" else "black"
        user_phases = [(ph, phases_acc[ph][user_key])
                       for ph in ("opening", "middlegame", "endgame")
                       if phases_acc[ph][user_key] is not None]
        strongest = max(user_phases, key=lambda item: item[1])[0] \
            if user_phases else "middlegame"
        user_acc = accuracy[user_key]
        acc_text = f"{user_acc:.1f}" if user_acc is not None else "-"
        won = (result == "1-0" and user_side == "W") or \
            (result == "0-1" and user_side == "B")
        lost = (result == "0-1" and user_side == "W") or \
            (result == "1-0" and user_side == "B")
        if won:
            coach = (f"জয়টা এসেছে {strongest}-এ চাপ ধরে রেখে; "
                     f"accuracy {acc_text}।")
        elif lost:
            coach = (f"এই game-টা হাতছাড়া হয়েছে, তবে {strongest}-এ "
                     f"খেলাটা ভালো ছিল; accuracy {acc_text}।")
        elif result == "1/2-1/2":
            coach = (f"ড্র হয়েছে; {strongest}-এ সবচেয়ে শক্ত "
                     f"খেলেছেন, accuracy {acc_text}।")
        else:
            coach = (f"{strongest.capitalize()}-এ সবচেয়ে ভালো "
                     f"খেলেছেন; accuracy {acc_text}।")
        user_bad = counts[user_key]["Blunder"] + counts[user_key]["Mistake"] \
            + counts[user_key]["Miss"]
        if turning is not None and turning["side"] == user_side \
                and turning["cpLoss"] >= 250:
            coach += (f" সবচেয়ে বড় ক্ষতি হয়েছে {turning['san']} চালে — "
                      f"ওই position-টা puzzle-এ অনুশীলন করুন।")
        elif user_bad:
            coach += f" {user_bad}টা বড় ভুল/মিস কমাতে পারলেই rating বাড়বে।"
        else:
            coach += " বড় ভুল প্রায় ছিলই না, এভাবেই চালিয়ে যান।"

        return {
            "ok": True,
            "source": source,
            "result": result,
            "whiteName": white_name,
            "blackName": black_name,
            "userSide": user_side,
            "pgn": pgn_text,
            "movesText": self._moves_text(sans),
            "accuracy": accuracy,
            "counts": counts,
            "phases": phases_acc,
            "gameRating": {"white": self._game_rating(accuracy["white"]),
                           "black": self._game_rating(accuracy["black"])},
            "advancedStats": advanced_stats,
            "coachSummary": coach,
            "skills": skills,
            "turningPoint": turning,
            "evalGraph": cps,
            "rows": rows,
            "puzzles": puzzles,
        }

    def _live_result_text(self, final_board: chess.Board | None,
                          user_side: str) -> str:
        if final_board is not None:
            if final_board.is_checkmate():
                return "0-1" if final_board.turn == chess.WHITE else "1-0"
            if final_board.is_stalemate() or final_board.is_insufficient_material() \
                    or final_board.is_seventyfive_moves() \
                    or final_board.is_fivefold_repetition():
                return "1/2-1/2"
        low = (self.state.game_result or "").lower()
        if "draw" in low or "stalemate" in low:
            return "1/2-1/2"
        if "you won" in low or "you win" in low:
            return "1-0" if user_side == "W" else "0-1"
        if "you lost" in low or "you lose" in low:
            return "0-1" if user_side == "W" else "1-0"
        for name, res in ((self.state.white_name, "1-0"),
                          (self.state.black_name, "0-1")):
            if name and name.lower() in low and "won" in low:
                return res
        return "*"

    # ------------------------------------------------------ game archive
    def _archive_live_game(self, accuracy: float | None = None,
                           analyzed: int = 0,
                           rows: list[dict[str, Any]] | None = None) -> None:
        """Auto-save finished game in a background thread (never GUI)."""
        snapshot = (self.state.moves_text, self.state.white_name,
                    self.state.black_name, self.state.game_result,
                    self.state.fen, self.effective_user_side())
        threading.Thread(
            target=self._archive_live_game_worker,
            args=(snapshot, accuracy, analyzed, rows), daemon=True).start()

    def _archive_live_game_worker(self, snapshot, accuracy=None,
                                  analyzed: int = 0, rows=None) -> None:
        moves_text, white_name, black_name, game_result, fen, user_side = snapshot
        try:
            if self._game_over_info() is None:
                return
            sans = parse_moves_text(moves_text)
            if not sans:
                return
            board = chess.Board()
            moves: list[chess.Move] = []
            for san in sans:
                try:
                    move = board.parse_san(san)
                except Exception:
                    break
                moves.append(move)
                board.push(move)
            sans = sans[:len(moves)]
            if not sans:
                return
            result = self._live_result_text(board, user_side)
            if result == "*":
                headline = (self._game_over_info() or ("", ""))[0]
                if "জিতে" in headline:
                    result = "1-0" if user_side == "W" else "0-1"
                elif "হেরে" in headline:
                    result = "0-1" if user_side == "W" else "1-0"
                elif "ড্র" in headline:
                    result = "1/2-1/2"
                else:
                    return
            white = white_name or "White"
            black = black_name or "Black"
            fingerprint = _game_fingerprint(
                " ".join(sans), white, black, result)
            if fingerprint in self._archived_fingerprints \
                    and accuracy is None and not rows:
                return
            game = chess.pgn.Game()
            game.headers["Event"] = "ChessLiveAnalyzer live game"
            game.headers["White"] = white
            game.headers["Black"] = black
            game.headers["Result"] = result
            game.headers["Date"] = datetime.now().strftime("%Y.%m.%d")
            node = game
            for move in moves:
                node = node.add_variation(move)
            pgn_text = game.accept(chess.pgn.StringExporter(
                headers=True, variations=False, comments=False))
            opening, eco = detect_opening(sans)
            game_id, inserted = self.archive.save_game(
                fingerprint=fingerprint, white=white, black=black,
                opponent=black if user_side == "W" else white,
                user_side=user_side, result=result,
                date_iso=datetime.now(timezone.utc).isoformat(),
                time_control="", opening=opening, eco=eco,
                moves_count=len(sans), pgn=pgn_text, source="live",
                accuracy=accuracy, analyzed=analyzed)
            if game_id is not None:
                if rows:
                    self.archive.store_game_moves(
                        game_id, rows, user_side, accuracy=accuracy)
                self._archived_fingerprints.add(fingerprint)
                if inserted:
                    self.signals.log.emit(f"Game archive-এ save হয়েছে (#{game_id})")
        except Exception as exc:
            try:
                log_error("archive save", exc)
                self.signals.log.emit(f"Game archive save ব্যর্থ: {exc}")
            except Exception:
                pass

    def api_games(self, query: dict[str, str]) -> dict[str, Any]:
        try:
            limit = int(query.get("limit") or 100)
        except Exception:
            limit = 100
        result_filter = str(query.get("result") or "all").lower()
        if result_filter not in ("win", "loss", "draw", "all"):
            result_filter = "all"
        color = str(query.get("color") or "all").upper()
        if color not in ("W", "B"):
            color = "all"
        return self.archive.list_games(
            q=str(query.get("q") or ""), result_filter=result_filter,
            color=color, limit=limit)

    def api_game(self, game_id: int) -> dict[str, Any]:
        return self.archive.get_game(int(game_id))

    def api_game_delete(self, game_id: int) -> dict[str, Any]:
        return self.archive.delete_game(int(game_id))

    def api_weaknesses(self) -> dict[str, Any]:
        return self.archive.weaknesses()

    def api_dashboard(self) -> dict[str, Any]:
        return self.archive.dashboard()

    def api_training(self, theme: str = "all") -> dict[str, Any]:
        return self.archive.training(theme)

    def api_training_attempt(self, payload: dict[str, Any]) -> dict[str, Any]:
        return self.archive.training_attempt(
            str(payload.get("puzzleId") or payload.get("id") or ""),
            bool(payload.get("correct")))

    def api_openings(self) -> dict[str, Any]:
        return self.archive.openings()

    def api_opponents(self) -> dict[str, Any]:
        return self.archive.opponents()

    def api_progress(self, range_key: str = "all") -> dict[str, Any]:
        return self.archive.progress(range_key)

    def api_games_import(self, payload: dict[str, Any]) -> dict[str, Any]:
        pgn_text = str(payload.get("pgn") or "").strip()
        if not pgn_text:
            return {"ok": False, "error": "PGN খালি।"}
        user_side = str(payload.get("userSide") or "W").upper()
        if user_side not in ("W", "B"):
            user_side = "W"
        imported = skipped = 0
        ids: list[int] = []
        stream = io.StringIO(pgn_text)
        while True:
            try:
                game = chess.pgn.read_game(stream)
            except Exception:
                break
            if game is None:
                break
            moves = list(game.mainline_moves())
            if not moves or game.errors:
                skipped += 1
                continue
            board = game.board()
            sans: list[str] = []
            for move in moves:
                sans.append(board.san(move))
                board.push(move)
            white = game.headers.get("White", "White") or "White"
            black = game.headers.get("Black", "Black") or "Black"
            result = game.headers.get("Result", "*") or "*"
            # If the user's known name appears, infer their side.
            known = {self.state.white_name.lower(),
                     self.state.black_name.lower()} - {"white", "black", ""}
            side = user_side
            if black.lower() in known and white.lower() not in known:
                side = "B"
            elif white.lower() in known and black.lower() not in known:
                side = "W"
            opening = game.headers.get("Opening", "") or ""
            eco = game.headers.get("ECO", "") or ""
            if not opening:
                opening, eco = detect_opening(sans)
            date_raw = game.headers.get("UTCDate") or game.headers.get("Date") or ""
            date_iso = date_raw.replace(".", "-") \
                if date_raw and "?" not in date_raw else \
                datetime.now(timezone.utc).isoformat()
            fingerprint = _game_fingerprint(
                " ".join(sans), white, black, result)
            game_id, inserted = self.archive.save_game(
                fingerprint=fingerprint, white=white, black=black,
                opponent=black if side == "W" else white,
                user_side=side, result=result, date_iso=date_iso,
                time_control=game.headers.get("TimeControl", "") or "",
                opening=opening, eco=eco, moves_count=len(sans),
                pgn=game.accept(chess.pgn.StringExporter(
                    headers=True, variations=False, comments=False)),
                source="import")
            if game_id is not None:
                ids.append(game_id)
            if inserted:
                imported += 1
            else:
                skipped += 1
        return {"ok": True, "imported": imported, "skipped": skipped,
                "ids": ids}

    def api_review(self) -> dict[str, Any]:
        if not self.engine.is_running:
            return {"ok": False, "error": "Engine not ready yet... (wait)"}
        moves_text = self.state.moves_text.strip()
        if not moves_text:
            return {"ok": False, "error": "এখনো কোনো চাল পাওয়া যায়নি।"}
        fens, sans = fens_from_moves(moves_text, self.state.fen)
        if not sans:
            return {"ok": False, "error": "চালগুলো পড়া যায়নি।"}
        boards = [chess.Board()]
        moves: list[chess.Move] = []
        board = chess.Board()
        for san in sans:
            try:
                move = board.parse_san(san)
            except Exception:
                break
            moves.append(move)
            board.push(move)
            boards.append(board.copy())
        sans = sans[:len(moves)]
        user_side = self.effective_user_side()
        result = self._live_result_text(boards[-1] if boards else None, user_side)
        game = chess.pgn.Game()
        game.headers["Event"] = "ChessLiveAnalyzer live game"
        game.headers["White"] = self.state.white_name or "White"
        game.headers["Black"] = self.state.black_name or "Black"
        game.headers["Result"] = result
        node = game
        for move in moves:
            node = node.add_variation(move)
        exporter = chess.pgn.StringExporter(headers=True, variations=False,
                                            comments=False)
        pgn_text = game.accept(exporter)
        payload = self._build_review_payload(
            source="live", boards=boards, moves=moves, sans=sans,
            white_name=self.state.white_name or "White",
            black_name=self.state.black_name or "Black",
            result=result, user_side=user_side, pgn_text=pgn_text)
        if payload.get("ok") and result != "*":
            acc = (payload.get("accuracy") or {}).get(
                "white" if user_side == "W" else "black")
            self._archive_live_game(accuracy=acc, analyzed=1,
                                    rows=payload.get("rows"))
        return payload

    def api_pgn(self, payload: dict[str, Any]) -> dict[str, Any]:
        if not self.engine.is_running:
            return {"ok": False, "error": "Engine not ready yet... (wait)"}
        pgn_text = str(payload.get("pgn") or "").strip()
        if not pgn_text:
            return {"ok": False, "error": "PGN খালি। PGN paste করে আবার চেষ্টা করুন।"}
        try:
            game = chess.pgn.read_game(io.StringIO(pgn_text))
        except Exception as exc:
            return {"ok": False, "error": f"PGN পড়া যায়নি: {exc}"}
        if game is None:
            return {"ok": False, "error": "PGN পড়া যায়নি। ঠিকমতো PGN paste করুন।"}
        moves = list(game.mainline_moves())
        if not moves:
            return {"ok": False, "error": "PGN-এ কোনো চাল পাওয়া যায়নি।"}
        if game.errors:
            return {"ok": False,
                    "error": f"PGN-এ ভুল আছে: {game.errors[0]}"}
        board = game.board()
        boards = [board.copy()]
        sans: list[str] = []
        for move in moves:
            sans.append(board.san(move))
            board.push(move)
            boards.append(board.copy())
        white_name = game.headers.get("White", "White") or "White"
        black_name = game.headers.get("Black", "Black") or "Black"
        result = game.headers.get("Result", "*") or "*"
        # If this PGN is a saved game, review it from the user's side.
        game_id = payload.get("gameId")
        saved = None
        if game_id:
            got = self.archive.get_game(int(game_id))
            saved = got.get("game") if got.get("ok") else None
        if saved is None:
            saved = self.archive.find_by_fingerprint(
                _game_fingerprint(" ".join(sans), white_name,
                                  black_name, result))
        user_side = (saved or {}).get("userSide") or "W"
        review = self._build_review_payload(
            source="pgn", boards=boards, moves=moves, sans=sans,
            white_name=white_name, black_name=black_name,
            result=result, user_side=user_side, pgn_text=pgn_text)
        if review.get("ok") and saved:
            acc = (review.get("accuracy") or {}).get(
                "white" if user_side == "W" else "black")
            threading.Thread(
                target=self.archive.store_game_moves,
                args=(int(saved["id"]), review.get("rows") or [],
                      user_side),
                kwargs={"accuracy": acc}, daemon=True).start()
        return review

    @staticmethod
    def _board_from_fen(fen: Any) -> chess.Board | None:
        try:
            board = chess.Board(str(fen or "").strip())
        except Exception:
            return None
        if board.status() != chess.STATUS_VALID:
            return None
        return board

    def api_legal(self, payload: dict[str, Any]) -> dict[str, Any]:
        board = self._board_from_fen(payload.get("fen"))
        if board is None:
            return {"ok": False, "error": "FEN ঠিক নয়।"}
        return {"ok": True, "legalMoves": [
            {"uci": m.uci(),
             "from": chess.square_name(m.from_square),
             "to": chess.square_name(m.to_square),
             "san": board.san(m)}
            for m in board.legal_moves
        ]}

    def api_move(self, payload: dict[str, Any]) -> dict[str, Any]:
        board = self._board_from_fen(payload.get("fen"))
        if board is None:
            return {"ok": False, "error": "FEN ঠিক নয়।"}
        try:
            from_sq = chess.parse_square(str(payload.get("from") or ""))
            to_sq = chess.parse_square(str(payload.get("to") or ""))
        except Exception:
            return {"ok": False, "error": "ঘর ঠিক নয় (যেমন e2 থেকে e4)।"}
        promo_raw = str(payload.get("promotion") or "").strip().lower()
        promotion = {"q": chess.QUEEN, "r": chess.ROOK,
                     "b": chess.BISHOP, "n": chess.KNIGHT}.get(promo_raw)
        move = chess.Move(from_sq, to_sq, promotion=promotion)
        if move not in board.legal_moves and promotion is None:
            queen_move = chess.Move(from_sq, to_sq, promotion=chess.QUEEN)
            if queen_move in board.legal_moves:
                move = queen_move
        if move not in board.legal_moves:
            return {"ok": False, "error": "এই চালটা বৈধ নয়।"}
        san = board.san(move)
        board.push(move)
        game_over = board.is_game_over()
        headline = ""
        if board.is_checkmate():
            headline = "🏆 চেকমেট! কালো জিতেছে" if board.turn == chess.WHITE \
                else "🏆 চেকমেট! সাদা জিতেছে"
        elif game_over:
            headline = "🤝 ড্র হয়েছে"
        return {
            "ok": True,
            "san": san,
            "uci": move.uci(),
            "fen": board.fen(),
            "legalMoves": [m.uci() for m in board.legal_moves],
            "gameOver": game_over,
            "headline": headline,
        }

    def api_hint(self, payload: dict[str, Any]) -> dict[str, Any]:
        board = self._board_from_fen(payload.get("fen"))
        if board is None:
            return {"ok": False, "error": "FEN ঠিক নয়।"}
        turn = "W" if board.turn == chess.WHITE else "B"
        if board.is_game_over():
            return {"ok": True,
                    "evalText": self._eval_text(None, board),
                    "whiteCp": self._capped_white_cp(None, board),
                    "bestMove": "", "bestUci": "", "turn": turn, "lines": []}
        if not self.engine.is_running:
            return {"ok": False, "error": "Engine not ready yet... (wait)"}
        try:
            result = self._analyse(board, depth=12, multipv=3,
                                   kind="analysis")
        except Exception as exc:
            return {"ok": False, "error": f"Hint পাওয়া যায়নি: {exc}"}
        best = result.best_line
        return {
            "ok": True,
            "evalText": result.evaluation_text,
            "whiteCp": self._capped_white_cp(result, board),
            "bestMove": best.pv_san[0] if best is not None and best.pv_san else "",
            "bestUci": best.pv_uci[0] if best is not None and best.pv_uci else "",
            "turn": turn,
            "lines": [
                {"move": line.pv_san[0] if line.pv_san else "-",
                 "eval": line.score_text,
                 "pv": " ".join(line.pv_san[:6])}
                for line in result.lines
            ],
        }

    def closeEvent(self, event):  # noqa: N802
        # Never block closing on engine/server shutdown: a hung close
        # left a zombie process holding port 8765, so the next launch
        # lagged and talked to the dead instance.
        self._closing = True
        engine, server = self.engine, self.server
        def _shutdown():
            for fn in (getattr(engine, "request_stop", None),
                       getattr(server, "stop", None),
                       getattr(engine, "close", None)):
                try:
                    if fn is not None:
                        fn()
                except Exception:
                    pass
        threading.Thread(target=_shutdown, daemon=True).start()
        super().closeEvent(event)


def main() -> int:
    _install_excepthooks()
    app = QApplication([])
    try:
        win = MainWindow()
    except Exception as exc:
        log_error("MainWindow init", exc)
        raise
    win.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
