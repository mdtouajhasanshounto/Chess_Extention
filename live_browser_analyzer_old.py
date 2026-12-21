from __future__ import annotations

import json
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
from PySide6.QtGui import QColor, QFont
from PySide6.QtWidgets import (
    QApplication,
    QComboBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QMainWindow,
    QPlainTextEdit,
    QPushButton,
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


class BridgeSignals(QObject):
    state_received = Signal(dict)
    log = Signal(str)
    analysis_result = Signal(object, str, int)
    review_result = Signal(int, list)
    engine_ready = Signal()


class BridgeServer:
    def __init__(self, signals: BridgeSignals) -> None:
        self.signals = signals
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

        self._build_ui()
        self._start_engine_async()
        self.server.start()

        self.tick = QTimer(self)
        self.tick.timeout.connect(self.refresh_status)
        self.tick.start(1000)

    def _build_ui(self) -> None:
        self.setWindowTitle("Live Chess Analyzer")
        self.resize(560, 650)
        self.setMinimumSize(460, 520)
        self.setStyleSheet(
            """
            QWidget { background: #10151c; color: #e6edf3; font-size: 12px; }
            QTableWidget { background: #161d27; gridline-color: #273344; alternate-background-color: #131a23; }
            QHeaderView::section { background: #222d3c; color: #c9d5e3; padding: 4px; border: none; border-right: 1px solid #313e50; }
            QPushButton { background: #25334a; border: 1px solid #3a4d68; border-radius: 4px; padding: 4px 9px; color: #e6edf3; }
            QPushButton:hover { background: #314463; }
            QSpinBox { background: #161d27; border: 1px solid #3a4d68; border-radius: 3px; padding: 2px; }
            QPlainTextEdit#debug { background: #0b0f14; color: #8492a3; border: 1px solid #263244; }
            """
        )

        root = QWidget()
        self.setCentralWidget(root)
        main = QVBoxLayout(root)
        main.setContentsMargins(10, 10, 10, 8)
        main.setSpacing(6)

        # --- perspective: koto side-e khelchho ---
        self.you = QLabel("You: -")
        self.you.setStyleSheet("font-size:15px; font-weight:bold; color:#7ee787;")
        self.opponent = QLabel("Opponent: -")
        self.opponent.setStyleSheet("color:#9fb0c3;")
        self.turn = QLabel("Turn: -")
        self.turn.setStyleSheet("color:#ffd479; font-weight:bold;")
        bar = QHBoxLayout()
        bar.addWidget(self.you)
        bar.addStretch(1)
        bar.addWidget(self.opponent)
        bar.addWidget(self.turn)
        main.addLayout(bar)

        # manual override: board orientation detect bhul hole user nije select korbe
        side_row = QHBoxLayout()
        side_row.addWidget(QLabel("You play:"))
        self.side_select = QComboBox()
        self.side_select.addItems(["Auto (from board)", "White", "Black"])
        self.side_select.currentIndexChanged.connect(self.on_side_override_changed)
        side_row.addWidget(self.side_select)
        side_row.addStretch(1)
        main.addLayout(side_row)

        self.status = QLabel("Waiting for extension...")
        self.status.setWordWrap(True)
        self.status.setStyleSheet("color:#8fa3bb;")
        main.addWidget(self.status)

        # --- current position summary ---
        self.eval = QLabel("Eval: --")
        self.eval.setStyleSheet("font-size:14px; font-weight:bold; color:#79c0ff;")
        self.best = QLabel("Best: -")
        self.best.setWordWrap(True)
        self.best.setStyleSheet("font-size:13px; font-weight:bold; color:#ffa657;")
        summary = QHBoxLayout()
        summary.addWidget(self.eval)
        summary.addStretch(1)
        summary.addWidget(self.best)
        main.addLayout(summary)

        self.your_move = QLabel("Your last move: -")
        self.your_move.setStyleSheet("color:#d2d9e3;")
        self.quality = QLabel("Quality: Unknown")
        self.quality.setStyleSheet("font-weight:bold; color:#c9d1d9;")
        your_row = QHBoxLayout()
        your_row.addWidget(self.your_move)
        your_row.addStretch(1)
        your_row.addWidget(self.quality)
        main.addLayout(your_row)

        # --- Top 3 best moves (clear table, not raw text) ---
        top_title = QLabel("TOP 3 BEST MOVES")
        top_title.setStyleSheet("color:#8b98a8; font-size:11px; font-weight:bold;")
        main.addWidget(top_title)
        self.top_table = QTableWidget(0, 4)
        self.top_table.setHorizontalHeaderLabels(["#", "Move", "Eval", "Line"])
        self.top_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeToContents)
        self.top_table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeToContents)
        self.top_table.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeToContents)
        self.top_table.horizontalHeader().setSectionResizeMode(3, QHeaderView.Stretch)
        self.top_table.verticalHeader().setVisible(False)
        self.top_table.setSelectionBehavior(QTableWidget.SelectRows)
        self.top_table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.top_table.setFont(QFont("Consolas", 9))
        self.top_table.setMaximumHeight(120)
        main.addWidget(self.top_table, 0)

        # --- per-move review: kon move ki quality ---
        review_title = QLabel("MOVE REVIEW  (W = White, B = Black)")
        review_title.setStyleSheet("color:#8b98a8; font-size:11px; font-weight:bold;")
        main.addWidget(review_title)
        self.table = QTableWidget(0, 5)
        self.table.setHorizontalHeaderLabels(["#", "Move", "Side", "Eval", "Quality"])
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(1, QHeaderView.Stretch)
        self.table.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(3, QHeaderView.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(4, QHeaderView.ResizeToContents)
        self.table.verticalHeader().setVisible(False)
        self.table.setSelectionBehavior(QTableWidget.SelectRows)
        self.table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.table.setFont(QFont("Consolas", 9))
        main.addWidget(self.table, 1)

        controls = QHBoxLayout()
        controls.addWidget(QLabel("Depth"))
        self.depth = QSpinBox()
        self.depth.setRange(4, 24)
        self.depth.setValue(10)
        controls.addWidget(self.depth)
        controls.addWidget(QLabel("PV"))
        self.multipv = QSpinBox()
        self.multipv.setRange(1, 3)
        self.multipv.setValue(3)
        controls.addWidget(self.multipv)
        self.analyze_btn = QPushButton("Analyze")
        self.analyze_btn.clicked.connect(self.analyze_current)
        controls.addWidget(self.analyze_btn)
        self.copy_fen_btn = QPushButton("FEN")
        self.copy_fen_btn.clicked.connect(self.copy_fen)
        controls.addWidget(self.copy_fen_btn)
        self.copy_moves_btn = QPushButton("Moves")
        self.copy_moves_btn.clicked.connect(self.copy_moves)
        controls.addWidget(self.copy_moves_btn)
        controls.addStretch(1)
        main.addLayout(controls)

        self.log = QLabel("")
        self.log.setMaximumHeight(20)
        self.log.setWordWrap(True)
        self.log.setStyleSheet("color:#8fa3bb; font-size:10px;")
        main.addWidget(self.log)

        # Debug panel: proves whether extension HTTP is reaching Python.
        self.debug = QPlainTextEdit()
        self.debug.setObjectName("debug")
        self.debug.setReadOnly(True)
        self.debug.setFont(QFont("Consolas", 8))
        self.debug.setMaximumBlockCount(60)
        self.debug.setMaximumHeight(78)
        self.debug.setPlaceholderText("Debug: last HTTP request/payload will appear here...")
        main.addWidget(self.debug)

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
        self.you.setText(f"You: {your_side}  ({your_name}) [{mode}]")
        self.opponent.setText(f"Opponent: {opp_name}")
        parts = self.state.fen.split()
        turn = "White" if len(parts) > 1 and parts[1] == "w" else "Black"
        self.turn.setText(f"Turn: {turn}")

    def _review_cell(self, value: str, side: str, quality: str | None = None) -> QTableWidgetItem:
        """Table cell with user-side highlight and quality colors."""
        item = QTableWidgetItem(str(value))
        user_side = self.effective_user_side()
        if quality is not None:
            color = QUALITY_COLORS.get(str(quality))
            if color:
                item.setForeground(QColor(color))
                font = item.font()
                font.setBold(True)
                item.setFont(font)
        elif side == user_side:
            item.setBackground(QColor("#172533"))
            font = item.font()
            font.setBold(True)
            item.setFont(font)
        return item

    def append_log(self, msg: str) -> None:
        self.log.setText(msg)
        if "Engine" in msg or "Bridge" in msg:
            self.status.setText(msg)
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
            try:
                fen, inferred_ply = fen_from_moves(moves_text, incoming_fen)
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
        changed = (moves_text != self.state.moves_text) or (fen != self.state.fen) or (ply != self.state.ply)
        self.state = BrowserState(
            fen=fen,
            moves_text=moves_text,
            ply=ply,
            source=str(payload.get("source") or ""),
            updated_at=time.time(),
            orientation=str(payload.get("orientation") or "white").strip().lower(),
            white_name=str(payload.get("whiteName") or "White").strip(),
            black_name=str(payload.get("blackName") or "Black").strip(),
        )
        self.update_perspective()
        self.append_log(f"Got state: ply {ply}, moves={len(parse_moves_text(moves_text))}, fen={'yes' if fen else 'no'}")
        if not changed:
            self.status.setText(f"Live ply {ply} (no change)")
            return

        tokens = parse_moves_text(moves_text)
        if tokens:
            self.your_move.setText(f"Last move on board: {tokens[-1]}")
        self.status.setText(f"Live ply {ply}")
        self.refresh_review_table(tokens)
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
                self.analyze_current(auto=True)
                self.start_full_review()

    def refresh_review_table(self, tokens: list[str]) -> None:
        """Add new move rows without wiping existing eval/quality."""
        existing = self.table.rowCount()
        self.table.setRowCount(len(tokens))
        for i, san in enumerate(tokens, start=1):
            row = i - 1
            side = "W" if i % 2 == 1 else "B"
            num = str((i + 1) // 2) + ("." if i % 2 == 1 else "...")
            existing_move = self.table.item(row, 1).text() if row < existing and self.table.item(row, 1) is not None else None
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
            self.table.setItem(row, 1, self._review_cell(san, side))
            self.table.setItem(row, 2, self._review_cell(side, side))
            self.table.setItem(row, 3, self._review_cell("--", side))
            self.table.setItem(row, 4, self._review_cell("...", side))
        if tokens:
            self.table.scrollToBottom()

    def refresh_status(self) -> None:
        # Keep debug fresh even before first state arrives.
        if not self.state.updated_at:
            self._refresh_debug("waiting")
            return
        age = time.time() - self.state.updated_at
        if age > 4:
            self.status.setText(f"No data {int(age)}s (bridge listening)")
        self._refresh_debug()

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

        def run():
            try:
                board = chess.Board(fen)
            except Exception:
                return
            try:
                with self.engine_lock:
                    result = self.engine.analyse_position(board, depth=depth, multipv=multipv)
            except Exception as exc:
                self.signals.log.emit(f"Analysis failed: {exc}")
                return
            quality = "Unknown"
            prev = self.prev_result_by_ply.get(ply - 1)
            curr_cp = score_to_white_cp(result)
            prev_cp = score_to_white_cp(prev)
            if prev and curr_cp is not None and prev_cp is not None and ply > 0:
                quality = classify_move(prev_cp, curr_cp, ply % 2 == 1)
            self.prev_result_by_ply[ply] = result
            # Emit to GUI thread through a queued signal. QTimer.singleShot from
            # this worker thread has no Qt event loop, so UI updates never ran.
            self.signals.analysis_result.emit(result, quality, ply)
        threading.Thread(target=run, daemon=True).start()

    def apply_analysis_result(self, result: EngineAnalysisResult, quality: str, ply: int) -> None:
        self.last_result = result
        self.eval.setText(f"Eval: {result.evaluation_text}")
        best_move = result.best_line.pv_san[0] if result.best_line and result.best_line.pv_san else "-"
        self.best.setText(f"Best: {best_move}")
        self.quality.setText(f"Quality: {quality}")
        q_color = QUALITY_COLORS.get(quality, "#c9d1d9")
        self.quality.setStyleSheet(f"font-weight:bold; color:{q_color};")

        # Fill Top 3 table. Rank 1 is the engine's best move and is highlighted.
        self.top_table.setRowCount(0)
        for line in result.lines:
            rank = int(getattr(line, "rank", 0) or 0)
            move = line.pv_san[0] if line.pv_san else "-"
            pv = " ".join(line.pv_san[:6])
            row = self.top_table.rowCount()
            self.top_table.insertRow(row)
            cells = [str(rank or row + 1), move, line.score_text, pv]
            is_best = rank == 1 or (rank == 0 and row == 0)
            for c, val in enumerate(cells):
                item = QTableWidgetItem(val)
                if is_best:
                    font = item.font()
                    font.setBold(True)
                    item.setFont(font)
                    item.setBackground(QColor("#1b3a2b"))
                    item.setForeground(QColor("#7ee787"))
                self.top_table.setItem(row, c, item)

        self.status.setText(f"Ready ply {ply} d{result.depth} ({result.engine_name})")
        self.append_log(f"Analysis ready: ply {ply}, best={best_move}, eval={result.evaluation_text}")

    def start_full_review(self) -> None:
        """Analyze every move so the table shows Best/Good/Mistake/Blunder."""
        moves_text = self.state.moves_text.strip()
        if not moves_text:
            return
        gen = self.review_generation + 1
        self.review_generation = gen
        depth = max(6, min(10, int(self.depth.value())))

        def run():
            if not self.engine.is_running:
                return
            fens, sans = fens_from_moves(moves_text, self.state.fen)
            results: list[EngineAnalysisResult | None] = []
            for fen_i in fens:
                if self.review_generation != gen:
                    return
                try:
                    b = chess.Board(fen_i)
                    with self.engine_lock:
                        r = self.engine.analyse_position(b, depth=depth, multipv=1)
                    results.append(r)
                except Exception:
                    results.append(None)

            rows: list[dict[str, Any]] = []
            initial = chess.Board()
            initial_result = None
            try:
                with self.engine_lock:
                    initial_result = self.engine.analyse_position(initial, depth=depth, multipv=1)
            except Exception:
                pass
            prev_cp = score_to_white_cp(initial_result)
            for i, san in enumerate(sans, start=1):
                curr = results[i - 1] if i - 1 < len(results) else None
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

            self.signals.review_result.emit(gen, rows)
        threading.Thread(target=run, daemon=True).start()

    def apply_review_result(self, gen: int, rows: list[dict[str, Any]]) -> None:
        if gen != self.review_generation:
            return
        self.review_rows = rows
        user_side = self.effective_user_side()
        self.table.setRowCount(len(rows))
        for j, row in enumerate(rows):
            num = str((row["index"] + 1) // 2) + ("." if row["index"] % 2 == 1 else "...")
            vals = [num, row["move"], row["side"], row["eval"], row["quality"]]
            for c, v in enumerate(vals):
                quality = str(v) if c == 4 else None
                self.table.setItem(j, c, self._review_cell(v, row["side"], quality))

        # Auto-scroll to latest move so user doesn't have to scroll manually.
        if rows:
            self.table.scrollToBottom()

        # Directly answer "amar move best hoice naki" using the user's own last move.
        own = [r for r in rows if r["side"] == user_side]
        if own:
            last = own[-1]
            self.your_move.setText(f"Your last move: {last['move']}  (move {last['index']})")
            q = str(last["quality"])
            self.quality.setText(f"Quality: {q}")
            self.quality.setStyleSheet(f"font-weight:bold; color:{QUALITY_COLORS.get(q, '#c9d1d9')};")

        self.status.setText(f"Review ready ({len(rows)} moves)")
        self.append_log(f"Review ready: {len(rows)} moves classified")

    def closeEvent(self, event):  # noqa: N802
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
