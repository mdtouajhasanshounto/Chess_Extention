from __future__ import annotations

import json
import math
import re
import sys
import threading
import time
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


class BridgeSignals(QObject):
    state_received = Signal(dict)
    log = Signal(str)
    analysis_result = Signal(object, str, int)
    review_result = Signal(int, list)
    engine_ready = Signal()


class BridgeServer:
    def __init__(self, signals: BridgeSignals) -> None:
        self.signals = signals
        # Set by MainWindow: returns {"fen":..., "ply":..., "movesText":...}
        # so the extension can ask for the FEN Python reconstructed from
        # moves when board capture in the browser fails.
        self.get_state = None
        self.get_analysis = None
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
                if self.path == "/api/fen":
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
                if self.path == "/api/analysis":
                    payload = {"ok": False}
                    try:
                        if server_ref.get_analysis is not None:
                            payload = server_ref.get_analysis() or payload
                    except Exception:
                        payload = {"ok": False}
                    self._send(200, payload)
                    return
                if self.path == "/api/health":
                    self._record("GET")
                    self._send(200, {"ok": True, "service": "live_browser_analyzer"})
                    return
                self._record("GET", error="not found")
                self._send(404, {"ok": False, "error": "not found"})

            def do_POST(self):  # noqa: N802
                if self.path != "/api/state":
                    self._record("POST", error="not found")
                    self._send(404, {"ok": False, "error": "not found"})
                    return
                try:
                    length = int(self.headers.get("Content-Length", "0") or "0")
                    raw = self.rfile.read(length)
                    payload = json.loads(raw.decode("utf-8") or "{}")
                    if not isinstance(payload, dict):
                        raise ValueError("JSON object required")
                    self._record("POST", payload=payload)
                    signals.state_received.emit(payload)
                    self._send(200, {"ok": True})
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
        self.server.get_analysis = lambda: self._last_analysis_payload
        self.server.get_state = lambda: {
            "fen": self.state.fen,
            "ply": self.state.ply,
            "movesText": self.state.moves_text,
        }
        self._build_ui()
        self._start_engine_async()
        self.server.start()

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
        self.depth.valueChanged.connect(
            lambda v: self.depth_note.setText(f"DEPTH {v}"))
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

    def _start_engine_async(self) -> None:
        def run():
            try:
                name = self.engine.start()
                self.signals.log.emit(f"Engine: {name}")
                self.signals.engine_ready.emit()
            except Exception as exc:
                self.signals.log.emit(f"Engine failed: {exc}")
        threading.Thread(target=run, daemon=True).start()

    def on_engine_ready(self) -> None:
        self.status.setText("Engine ready")
        if self.state.fen:
            self.analyze_current(auto=False)
            self.start_full_review()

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

    def refresh_status(self) -> None:
        if self._closing:
            return
        if self.state.updated_at:
            age = time.time() - self.state.updated_at
            if age > 4 and self._game_over_info() is None:
                self.status.setText(f"No data {int(age)}s (bridge listening)")
        if self.debug.isVisible():
            self._refresh_debug(
                "waiting" if not self.state.updated_at else "")

    def copy_fen(self) -> None:
        if self.state.fen:
            QApplication.clipboard().setText(self.state.fen)
            self.append_log("FEN copied")

    def copy_moves(self) -> None:
        if self.state.moves_text:
            QApplication.clipboard().setText(self.state.moves_text)
            self.append_log("Moves copied")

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
        if auto and fen == self.last_analyzed_fen:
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
        if already_running:
            try:
                self.engine.request_stop()
            except Exception:
                pass
            return
        threading.Thread(target=self._analysis_worker, daemon=True).start()

    def _analysis_worker(self) -> None:
        while True:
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
                with self.engine_lock:
                    result = self.engine.analyse_position(
                        board, depth=depth, multipv=multipv)
            except Exception as exc:
                if not self._closing:
                    self.signals.log.emit(f"Analysis failed: {exc}")
                continue
            # A newer move arrived while searching: drop this stale
            # result, the loop will analyze the latest position next.
            with self._work_lock:
                superseded = self._analysis_pending is not None
            if superseded or self._closing:
                continue
            quality = "Unknown"
            prev = self.prev_result_by_ply.get(ply - 1)
            curr_cp = score_to_white_cp(result)
            prev_cp = score_to_white_cp(prev)
            if prev and curr_cp is not None and prev_cp is not None and ply > 0:
                quality = classify_move(prev_cp, curr_cp, ply % 2 == 1)
            self.prev_result_by_ply[ply] = result
            if len(self.prev_result_by_ply) > 300:
                self.prev_result_by_ply = {
                    k: v for k, v in self.prev_result_by_ply.items()
                    if k >= ply - 5
                }
            # Emit to GUI thread through a queued signal. QTimer.singleShot from
            # this worker thread has no Qt event loop, so UI updates never ran.
            self.signals.analysis_result.emit(result, quality, ply)

    def apply_analysis_result(self, result: EngineAnalysisResult, quality: str, ply: int) -> None:
        if self._closing:
            return
        # Game already finished: keep the game-over banner.
        if self._game_over_info() is not None:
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
        gen = self.review_generation + 1
        self.review_generation = gen
        depth = max(6, min(10, int(self.depth.value())))
        with self._work_lock:
            self._review_pending = (gen, moves_text, self.state.fen, depth)
            already_running = self._review_running
            if not already_running:
                self._review_running = True
        if already_running:
            return
        threading.Thread(target=self._review_worker, daemon=True).start()

    def _review_worker(self) -> None:
        while True:
            with self._work_lock:
                job = self._review_pending
                self._review_pending = None
                if job is None or self._closing:
                    self._review_running = False
                    return
            gen, moves_text, target_fen, depth = job
            if not self.engine.is_running:
                continue
            try:
                fens, sans = fens_from_moves(moves_text, target_fen)
            except Exception:
                continue

            # Initial position (cached after the first game).
            initial_fen = chess.Board().fen()
            all_fens = [initial_fen] + list(fens)
            results: dict[str, EngineAnalysisResult | None] = {}
            aborted = False
            for fen_i in all_fens:
                if self._closing:
                    aborted = True
                    break
                with self._work_lock:
                    newer = self._review_pending is not None
                if newer:
                    # A newer move list is waiting; stop wasting engine
                    # time on this one. Cached positions stay cached.
                    aborted = True
                    break
                cached = self._review_cache.get((fen_i, depth))
                if cached is not None:
                    results[fen_i] = cached
                    continue
                # Current-position analysis has priority over review.
                while True:
                    with self._work_lock:
                        analysis_busy = (self._analysis_running
                                         or self._analysis_pending is not None)
                    if not analysis_busy or self._closing:
                        break
                    time.sleep(0.05)
                try:
                    b = chess.Board(fen_i)
                    with self.engine_lock:
                        r = self.engine.analyse_position(
                            b, depth=depth, multipv=1)
                    results[fen_i] = r
                    if len(self._review_cache) > 600:
                        self._review_cache.clear()
                    self._review_cache[(fen_i, depth)] = r
                except Exception:
                    results[fen_i] = None
            if aborted:
                continue

            rows: list[dict[str, Any]] = []
            prev_cp = score_to_white_cp(results.get(initial_fen))
            for i, san in enumerate(sans, start=1):
                curr = results.get(fens[i - 1]) if i - 1 < len(fens) else None
                curr_cp = score_to_white_cp(curr)
                moved_by_white = i % 2 == 1
                q = classify_move(prev_cp, curr_cp, moved_by_white) if curr_cp is not None and prev_cp is not None else "?"
                rows.append({
                    "index": i,
                    "move": san,
                    "side": "W" if moved_by_white else "B",
                    "eval": curr.evaluation_text if curr else "--",
                    "quality": q,
                })
                prev_cp = curr_cp

            if not self._closing:
                self.signals.review_result.emit(gen, rows)

    def apply_review_result(self, gen: int, rows: list[dict[str, Any]]) -> None:
        if self._closing or gen != self.review_generation:
            return
        self.review_rows = rows
        user_side = self.effective_user_side()
        self.table.setRowCount(len(rows))
        for j, row in enumerate(rows):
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
        else:
            self.status.setText(f"Review ready ({len(rows)} moves)")
        self.append_log(f"Review ready: {len(rows)} moves classified")

    def closeEvent(self, event):  # noqa: N802
        self._closing = True
        try:
            self.engine.request_stop()
        except Exception:
            pass
        try:
            self.server.stop()
        except Exception:
            pass
        try:
            self.engine.close()
        except Exception:
            pass
        super().closeEvent(event)


def main() -> int:
    app = QApplication([])
    win = MainWindow()
    win.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
