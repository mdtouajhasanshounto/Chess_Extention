"""
Live Chess Analyzer - UI PREVIEW (separate file, demo data only)

This file does NOT touch live_browser_analyzer.py.
Run it, check the look on your PC, then decide if this design
should be merged into the main file.

Run from D:\\ChessLiveAnalyzer:
    .venv\\Scripts\\python.exe ui_preview.py
"""

from __future__ import annotations

import math
import sys

from PySide6.QtCore import Qt, QTimer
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

# ---------------------------------------------------------------- palette
CREAM = "#f2e7d3"
CREAM_LIGHT = "#fff8ec"
INK = "#171310"
INK_SOFT = "#2b231c"
LINE = "#3a2f24"
TEXT_ON_DARK = "#f6ead6"
MUTED_ON_DARK = "#b7a68c"
MUTED_ON_CREAM = "#6d5c46"
ACCENT = "#ff5a26"
ACCENT_SOFT = "#ff8a4c"
GREEN = "#58d68a"

QUALITY_COLORS = {
    "BRILLIANT": ("#3aa7c9", "#ffffff"),
    "BEST": ("#2f9e63", "#ffffff"),
    "GOOD": ("#7fa650", "#ffffff"),
    "INACCURACY": ("#e3aa1e", "#2a1e00"),
    "MISTAKE": ("#e07a2f", "#ffffff"),
    "BLUNDER": ("#d94a4a", "#ffffff"),
    "UNKNOWN": ("#5a4f47", "#ffffff"),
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
    token = (san or "").strip()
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


# Demo positions auto-cycled every few seconds (no engine, no extension),
# the same way the real UI auto-analyzes whenever a new move arrives.
DEMO_STATES = [
    {
        "ply": 4,
        "turn": "White",
        "eval_cp": 24,
        "best": "c4",
        "line": "c4 dxc4 e3 Nf6 Bxc4",
        "last_board": "Nf6",
        "last_yours": "Nc3",
        "quality": "GOOD",
        "top": [
            ("c4", "+0.24", "c4 dxc4 e3 Nf6"),
            ("Bf4", "+0.18", "Bf4 e6 e3 Bd6"),
            ("e3", "+0.12", "e3 e6 Nf3 c5"),
        ],
    },
    {
        "ply": 9,
        "turn": "Black",
        "eval_cp": 84,
        "best": "Nf3",
        "line": "Nf3 d6 d4 exd4 Nxd4",
        "last_board": "Bc4",
        "last_yours": "Bc4",
        "quality": "GOOD",
        "top": [
            ("Nf3", "+0.84", "Nf3 d6 d4 exd4"),
            ("d3", "+0.61", "d3 Nf6 O-O d5"),
            ("c3", "+0.55", "c3 Nf6 d3 d5"),
        ],
    },
    {
        "ply": 14,
        "turn": "White",
        "eval_cp": -132,
        "best": "Qd2",
        "line": "Qd2 Be6 O-O-O Qd7",
        "last_board": "Qh4+",
        "last_yours": "g3",
        "quality": "MISTAKE",
        "top": [
            ("Qd2", "-1.32", "Qd2 Be6 O-O-O Qd7"),
            ("Kf1", "-1.58", "Kf1 Bg4 Nf3 O-O"),
            ("Be2", "-1.91", "Be2 Qxe4 Nf3 Qc6"),
        ],
    },
]

DEMO_REVIEW = [
    ("1.", "d4", "W", "+0.21", "BEST"),
    ("1...", "d5", "B", "+0.25", "BEST"),
    ("2.", "Nc3", "W", "+0.19", "GOOD"),
    ("2...", "Nf6", "B", "+0.24", "BEST"),
    ("3.", "Bf4", "W", "+0.31", "GOOD"),
    ("3...", "e6", "B", "+0.28", "BEST"),
    ("4.", "e3", "W", "+0.10", "INACCURACY"),
    ("4...", "c5", "B", "+0.44", "GOOD"),
]

DEMO_FEN = "rnbqkb1r/ppp1pppp/5n2/3p4/3P4/2N5/PPP1PPPP/R1BQKBNR w KQkq - 2 3"
DEMO_MOVES = "1. d4 d5 2. Nc3 Nf6"


# ---------------------------------------------------------------- helpers
def make_label(text: str, style: str = "", wrap: bool = False) -> QLabel:
    label = QLabel(text)
    label.setWordWrap(wrap)
    if style:
        label.setStyleSheet(style)
    return label


def card(number: str, title: str) -> tuple[QFrame, QVBoxLayout]:
    """Near-black rounded card with an orange number and a small label."""
    frame = QFrame()
    frame.setObjectName("card")
    layout = QVBoxLayout(frame)
    layout.setContentsMargins(14, 12, 14, 13)
    layout.setSpacing(6)

    head = QHBoxLayout()
    head.setSpacing(8)
    head.addWidget(
        make_label(
            number,
            f"color:{ACCENT}; font-family:Consolas; font-size:12px; font-weight:800;",
        )
    )
    head.addWidget(
        make_label(
            title.upper(),
            f"color:{MUTED_ON_DARK}; font-family:Consolas; font-size:10px;"
            " font-weight:700; letter-spacing:2px;",
        )
    )
    head.addStretch(1)
    layout.addLayout(head)
    return frame, layout


def quality_chip(quality: str) -> QLabel:
    bg, fg = QUALITY_COLORS.get(quality.upper(), QUALITY_COLORS["UNKNOWN"])
    chip = QLabel(quality.upper())
    chip.setAlignment(Qt.AlignCenter)
    chip.setStyleSheet(
        f"background:{bg}; color:{fg}; border-radius:9px;"
        " padding:2px 9px; font-size:10px; font-weight:800;"
    )
    return chip


def style_table(table: QTableWidget) -> None:
    table.verticalHeader().setVisible(False)
    table.setSelectionBehavior(QTableWidget.SelectRows)
    table.setEditTriggers(QTableWidget.NoEditTriggers)
    table.setShowGrid(False)
    table.setFocusPolicy(Qt.NoFocus)
    table.setStyleSheet(
        f"""
        QTableWidget {{
            background: transparent;
            color: {TEXT_ON_DARK};
            border: none;
            font-size: 13px;
        }}
        QTableWidget::item {{
            border-bottom: 1px solid {INK_SOFT};
            padding: 4px 5px;
        }}
        QTableWidget::item:selected {{
            background: {INK_SOFT};
            color: {TEXT_ON_DARK};
        }}
        QHeaderView {{ background: transparent; border: none; }}
        QHeaderView::section {{
            background: {INK};
            color: {MUTED_ON_DARK};
            border: none;
            border-bottom: 1px solid {LINE};
            padding: 4px 5px;
            font-family: Consolas;
            font-size: 10px;
            font-weight: 700;
        }}
        QScrollBar:vertical {{
            background: {INK_SOFT};
            width: 14px;
            margin: 0;
            border-radius: 7px;
        }}
        QScrollBar::handle:vertical {{
            background: {ACCENT};
            border-radius: 7px;
            min-height: 36px;
        }}
        QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{
            height: 0;
        }}
        """
    )


def set_cell(table: QTableWidget, row: int, col: int, text: str,
             color: str = TEXT_ON_DARK, bold: bool = False) -> None:
    item = QTableWidgetItem(text)
    item.setForeground(QColor(color))
    if bold:
        font = QFont()
        font.setBold(True)
        item.setFont(font)
    item.setFlags(Qt.ItemIsEnabled | Qt.ItemIsSelectable)
    table.setItem(row, col, item)


class EvalBar(QWidget):
    """Black share on the left, cream on the right, orange divider."""

    def __init__(self) -> None:
        super().__init__()
        self.setFixedHeight(14)
        self._white_share = 0.5

    def set_eval_cp(self, cp: int) -> None:
        # Logistic curve, same idea as lichess win% (roughly).
        self._white_share = 1.0 / (1.0 + math.exp(-0.00368208 * cp))
        self.update()

    def paintEvent(self, _event) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        rect = self.rect()
        radius = rect.height() / 2

        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(CREAM_LIGHT))
        painter.drawRoundedRect(rect, radius, radius)

        black_width = int(rect.width() * (1.0 - self._white_share))
        if black_width > 0:
            painter.setBrush(QColor("#000000"))
            painter.save()
            painter.setClipRect(0, 0, black_width, rect.height())
            painter.drawRoundedRect(rect, radius, radius)
            painter.restore()

        painter.setBrush(QColor(ACCENT))
        painter.drawRect(black_width - 1, 0, 3, rect.height())
        painter.end()


# ---------------------------------------------------------------- window
class PreviewWindow(QMainWindow):
    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle("Live Chess Analyzer - UI Preview")
        self.setWindowFlags(self.windowFlags() | Qt.WindowStaysOnTopHint)
        self.resize(440, 980)
        self.setFixedWidth(440)  # panel width locked: no left/right jumping
        self.setMinimumHeight(560)
        self._demo_index = 0

        self.setStyleSheet(
            f"""
            QMainWindow {{ background: {CREAM}; }}
            QWidget#content {{ background: {CREAM}; }}
            QWidget {{ font-family: "Segoe UI"; font-size: 13px; color: #1c1712; }}
            QFrame#card {{ background: {INK}; border-radius: 16px; }}
            QScrollArea {{ border: none; background: {CREAM}; }}
            QScrollBar:vertical {{
                background: #e2d3b8; width: 14px; margin: 0; border-radius: 7px;
            }}
            QScrollBar::handle:vertical {{
                background: {ACCENT}; border-radius: 7px; min-height: 40px;
            }}
            QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{
                height: 0;
            }}
            QComboBox {{
                background: {INK_SOFT}; color: {TEXT_ON_DARK};
                border: 1px solid {LINE}; border-radius: 10px; padding: 7px 10px;
            }}
            QComboBox QAbstractItemView {{
                background: {INK}; color: {TEXT_ON_DARK};
                selection-background-color: {INK_SOFT};
            }}
            QSpinBox {{
                background: {CREAM_LIGHT}; color: #1c1712;
                border: 1px solid #e0d0b4; border-radius: 10px; padding: 7px 9px;
                font-weight: 700;
            }}
            QPushButton {{
                background: {INK}; color: {TEXT_ON_DARK}; border: none;
                border-radius: 11px; padding: 11px 12px;
                font-size: 13px; font-weight: 800;
            }}
            QPushButton:hover {{ background: {INK_SOFT}; }}
            QPushButton#accent {{ background: {ACCENT}; color: #ffffff; }}
            QPushButton#accent:hover {{ background: #ff6c3d; }}
            QPushButton#ghost {{
                background: transparent; color: {MUTED_ON_CREAM};
                padding: 4px 6px; font-size: 11px; font-weight: 700;
            }}
            QPlainTextEdit {{
                background: {INK}; color: {MUTED_ON_DARK};
                border: none; border-radius: 12px; padding: 8px;
                font-family: Consolas; font-size: 11px;
            }}
            """
        )

        content = QWidget()
        content.setObjectName("content")
        content.setFixedWidth(440 - 14)  # panel minus scrollbar
        main = QVBoxLayout(content)
        main.setContentsMargins(12, 12, 12, 12)
        main.setSpacing(10)

        main.addLayout(self._build_header())
        main.addWidget(self._build_players_card())
        main.addWidget(self._build_eval_card())
        main.addWidget(self._build_top_card())
        main.addWidget(self._build_review_card())
        main.addLayout(self._build_controls())
        main.addLayout(self._build_status())
        main.addStretch(1)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        scroll.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOn)
        scroll.setWidget(content)
        self.setCentralWidget(scroll)

        self._apply_demo_state(DEMO_STATES[0])
        self._dock_right()

        # Auto analysis demo: the real UI re-analyzes by itself on every
        # new move; here a timer cycles demo positions to show that flow.
        self.auto_timer = QTimer(self)
        self.auto_timer.timeout.connect(self._auto_next_demo)
        self.auto_timer.start(4000)

    # ---------------------------------------------------------- sections
    def _build_header(self) -> QHBoxLayout:
        row = QHBoxLayout()
        title_box = QVBoxLayout()
        title_box.setSpacing(1)
        title_box.addWidget(
            make_label("Live Chess Analyzer",
                       "font-size:16px; font-weight:800; color:#1c1712;")
        )
        title_box.addWidget(
            make_label("UI PREVIEW · DEMO DATA",
                       f"font-family:Consolas; font-size:9px; font-weight:700;"
                       f" letter-spacing:1px; color:{MUTED_ON_CREAM};")
        )
        row.addLayout(title_box)
        row.addStretch(1)
        self.live_pill = make_label(
            f'<span style="color:{GREEN}">●</span> LIVE · AUTO · Ply 4',
            f"background:{INK}; color:{TEXT_ON_DARK}; border-radius:11px;"
            " padding:5px 11px; font-size:11px; font-weight:800;",
        )
        self.live_pill.setFixedWidth(152)
        self.live_pill.setAlignment(Qt.AlignCenter)
        row.addWidget(self.live_pill, alignment=Qt.AlignTop)
        return row

    def _build_players_card(self) -> QFrame:
        frame, layout = card("01", "Players")
        self.players_label = make_label("", f"color:{TEXT_ON_DARK}; font-size:14px;",
                                        wrap=True)
        self.players_label.setFixedHeight(46)
        layout.addWidget(self.players_label)

        side_row = QHBoxLayout()
        side_row.addWidget(make_label("You play",
                                      f"color:{MUTED_ON_DARK}; font-size:12px;"))
        self.side_select = QComboBox()
        self.side_select.addItems(["Auto (from board)", "White", "Black"])
        self.side_select.currentIndexChanged.connect(self._on_side_changed)
        side_row.addWidget(self.side_select, 1)
        layout.addLayout(side_row)
        return frame

    def _build_eval_card(self) -> QFrame:
        frame, layout = card("02", "Evaluation · Stockfish")
        self.depth_note = make_label(
            "DEPTH 10",
            f"color:{MUTED_ON_DARK}; font-family:Consolas; font-size:10px;",
        )

        eval_row = QHBoxLayout()
        self.eval_label = make_label(
            "+0.24",
            f"color:{TEXT_ON_DARK}; font-family:Consolas;"
            " font-size:38px; font-weight:800;",
        )
        self.eval_label.setFixedWidth(152)
        self.eval_text = make_label("", f"color:{MUTED_ON_DARK}; font-size:12px;",
                                    wrap=True)
        eval_row.addWidget(self.eval_label)
        eval_row.addWidget(self.eval_text, 1)
        eval_row.addWidget(self.depth_note, alignment=Qt.AlignTop)
        layout.addLayout(eval_row)

        self.eval_bar = EvalBar()
        layout.addWidget(self.eval_bar)
        bar_labels = QHBoxLayout()
        for text, align in (("Black", Qt.AlignLeft), ("0.00", Qt.AlignCenter),
                            ("White", Qt.AlignRight)):
            lbl = make_label(text, f"color:{MUTED_ON_DARK}; font-size:10px;")
            lbl.setAlignment(align)
            bar_labels.addWidget(lbl, 1)
        layout.addLayout(bar_labels)

        layout.addWidget(
            make_label("BEST MOVE",
                       f"color:{MUTED_ON_DARK}; font-family:Consolas;"
                       " font-size:10px; font-weight:700; letter-spacing:2px;")
        )
        self.best_label = make_label("", wrap=True)
        self.best_label.setFixedHeight(38)
        layout.addWidget(self.best_label)
        self.last_label = make_label("", f"color:{TEXT_ON_DARK}; font-size:13px;",
                                     wrap=True)
        self.last_label.setFixedHeight(24)
        layout.addWidget(self.last_label)
        return frame

    def _build_top_card(self) -> QFrame:
        frame, layout = card("03", "Top 3 best moves")
        self.top_table = QTableWidget(0, 4)
        self.top_table.setHorizontalHeaderLabels(["#", "MOVE", "EVAL", "LINE"])
        header = self.top_table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.Fixed)
        header.setSectionResizeMode(1, QHeaderView.Fixed)
        header.setSectionResizeMode(2, QHeaderView.Fixed)
        header.setSectionResizeMode(3, QHeaderView.Fixed)
        self.top_table.setColumnWidth(0, 30)
        self.top_table.setColumnWidth(1, 78)
        self.top_table.setColumnWidth(2, 58)
        self.top_table.setColumnWidth(3, 196)
        self.top_table.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.top_table.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.top_table.setFixedHeight(3 * 32 + 34)
        style_table(self.top_table)
        layout.addWidget(self.top_table)
        return frame

    def _build_review_card(self) -> QFrame:
        frame, layout = card("04", "Move review")
        self.review_table = QTableWidget(0, 5)
        self.review_table.setHorizontalHeaderLabels(
            ["#", "MOVE", "SIDE", "EVAL", "QUALITY"])
        header = self.review_table.horizontalHeader()
        for col in range(5):
            header.setSectionResizeMode(col, QHeaderView.Fixed)
        self.review_table.setColumnWidth(0, 40)
        self.review_table.setColumnWidth(1, 78)
        self.review_table.setColumnWidth(2, 44)
        self.review_table.setColumnWidth(3, 52)
        self.review_table.setColumnWidth(4, 134)
        self.review_table.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.review_table.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOn)
        self.review_table.setFixedHeight(190)
        style_table(self.review_table)

        self.review_table.setRowCount(len(DEMO_REVIEW))
        for row, (num, move, side, ev, quality) in enumerate(DEMO_REVIEW):
            self.review_table.setRowHeight(row, 32)
            set_cell(self.review_table, row, 0, num, MUTED_ON_DARK)
            set_cell(self.review_table, row, 1, move_with_icon(move, side), bold=True)
            set_cell(self.review_table, row, 2, side, MUTED_ON_DARK)
            set_cell(self.review_table, row, 3, ev)
            holder = QWidget()
            holder.setStyleSheet("background: transparent;")
            holder_layout = QHBoxLayout(holder)
            holder_layout.setContentsMargins(2, 4, 6, 4)
            holder_layout.addWidget(quality_chip(quality))
            holder_layout.addStretch(1)
            self.review_table.setCellWidget(row, 4, holder)
        layout.addWidget(self.review_table)
        return frame

    def _build_controls(self) -> QGridLayout:
        grid = QGridLayout()
        grid.setSpacing(8)

        depth_box = QHBoxLayout()
        depth_box.addWidget(make_label("Depth", "font-weight:700;"))
        self.depth_spin = QSpinBox()
        self.depth_spin.setRange(4, 24)
        self.depth_spin.setValue(10)
        self.depth_spin.valueChanged.connect(
            lambda v: self.depth_note.setText(f"DEPTH {v}"))
        depth_box.addWidget(self.depth_spin, 1)

        pv_box = QHBoxLayout()
        pv_box.addWidget(make_label("PV lines", "font-weight:700;"))
        self.pv_spin = QSpinBox()
        self.pv_spin.setRange(1, 3)
        self.pv_spin.setValue(3)
        pv_box.addWidget(self.pv_spin, 1)

        grid.addLayout(depth_box, 0, 0)
        grid.addLayout(pv_box, 0, 1)

        analyze_btn = QPushButton("Analyze")
        analyze_btn.setObjectName("accent")
        analyze_btn.clicked.connect(self._on_analyze_demo)
        grid.addWidget(analyze_btn, 1, 0, 1, 2)

        copy_fen_btn = QPushButton("Copy FEN")
        copy_fen_btn.clicked.connect(lambda: self._copy(DEMO_FEN, "FEN copied"))
        copy_moves_btn = QPushButton("Copy Moves")
        copy_moves_btn.clicked.connect(
            lambda: self._copy(DEMO_MOVES, "Moves copied"))
        grid.addWidget(copy_fen_btn, 2, 0)
        grid.addWidget(copy_moves_btn, 2, 1)
        return grid

    def _build_status(self) -> QVBoxLayout:
        box = QVBoxLayout()
        box.setSpacing(4)
        row = QHBoxLayout()
        self.status_label = make_label(
            f'<span style="color:{GREEN}">●</span> Auto analysis on · '
            "demo position nije nije bodlabe",
            f"color:{MUTED_ON_CREAM}; font-size:11px;",
            wrap=True,
        )
        self.status_label.setFixedHeight(30)
        row.addWidget(self.status_label, 1)
        self.debug_btn = QPushButton("Debug ▾")
        self.debug_btn.setObjectName("ghost")
        self.debug_btn.clicked.connect(self._toggle_debug)
        row.addWidget(self.debug_btn)
        box.addLayout(row)

        self.debug_box = QPlainTextEdit()
        self.debug_box.setReadOnly(True)
        self.debug_box.setFixedHeight(84)
        self.debug_box.setPlainText(
            "bridge=http://127.0.0.1:8765  event=demo\n"
            "payload.ply=4 orientation=white\n"
            'payload.moves="1. d4 d5 2. Nc3 Nf6"'
        )
        self.debug_box.hide()
        box.addWidget(self.debug_box)
        return box

    # ---------------------------------------------------------- behaviour
    def _dock_right(self) -> None:
        """Open as a narrow panel at the right edge of the screen."""
        screen = QGuiApplication.primaryScreen()
        if screen is None:
            return
        geo = screen.availableGeometry()
        height = geo.height() - 16
        self.resize(440, height)
        self.move(geo.right() - self.width() - 8, geo.top() + 8)

    def _players_html(self, turn: str) -> str:
        side = self.side_select.currentText()
        you_side = "White" if side.startswith("Auto") else side
        mode = "auto" if side.startswith("Auto") else "manual"
        return (
            f'You: <b><span style="color:#7ee787">{you_side} · THSSHANTO</span></b>'
            f' <span style="color:{MUTED_ON_DARK}">[{mode}]</span><br>'
            f'Opponent: <b>Fhork (1400)</b>'
            f' &nbsp;<span style="background:{ACCENT}; color:#ffffff;">'
            f"&nbsp;Turn: {turn}&nbsp;</span>"
        )

    def _apply_demo_state(self, state: dict) -> None:
        self.live_pill.setText(
            f'<span style="color:{GREEN}">●</span> LIVE · AUTO · '
            f'Ply {state["ply"]}')
        self.players_label.setText(self._players_html(state["turn"]))

        cp = state["eval_cp"]
        self.eval_label.setText(f"{cp / 100:+.2f}")
        if cp >= 150:
            text = "White is much better"
        elif cp >= 20:
            text = "White slightly better"
        elif cp > -20:
            text = "Equal position"
        elif cp > -150:
            text = "Black slightly better"
        else:
            text = "Black is much better"
        self.eval_text.setText(text)
        self.eval_bar.set_eval_cp(cp)

        best_icon = piece_icon(state["best"], state["turn"])
        self.best_label.setText(
            f'<span style="color:{TEXT_ON_DARK}; font-size:26px;">'
            f'{best_icon}</span> '
            f'<span style="color:{ACCENT_SOFT}; font-size:22px;'
            f' font-weight:800;">{state["best"]}</span>'
            f' &nbsp;<span style="color:{MUTED_ON_DARK}; font-size:13px;">'
            f'{state["line"]}</span>'
        )
        bg, fg = QUALITY_COLORS.get(state["quality"], QUALITY_COLORS["UNKNOWN"])
        board_side = "Black" if state["turn"] == "White" else "White"
        side_choice = self.side_select.currentText()
        your_side = "White" if side_choice.startswith("Auto") else side_choice
        self.last_label.setText(
            f'Last move on board: '
            f'<b>{move_with_icon(state["last_board"], board_side)}</b>'
            f' · Your last: '
            f'<b>{move_with_icon(state["last_yours"], your_side)}</b>'
            f' &nbsp;<span style="background:{bg}; color:{fg};">'
            f'&nbsp;{state["quality"]}&nbsp;</span>'
        )

        self.top_table.setRowCount(len(state["top"]))
        for row, (move, ev, line) in enumerate(state["top"]):
            self.top_table.setRowHeight(row, 32)
            set_cell(self.top_table, row, 0, str(row + 1),
                     ACCENT if row == 0 else MUTED_ON_DARK, bold=(row == 0))
            set_cell(self.top_table, row, 1,
                     move_with_icon(move, state["turn"]), bold=True)
            set_cell(self.top_table, row, 2, ev)
            set_cell(self.top_table, row, 3, line, MUTED_ON_DARK)

    def _advance_demo(self, source: str) -> None:
        self._demo_index = (self._demo_index + 1) % len(DEMO_STATES)
        self._apply_demo_state(DEMO_STATES[self._demo_index])
        self.status_label.setText(
            f'<span style="color:{GREEN}">●</span> Auto analysis · '
            f'demo position {self._demo_index + 1}/{len(DEMO_STATES)} '
            f'({source})'
        )

    def _auto_next_demo(self) -> None:
        self._advance_demo("auto")

    def _on_analyze_demo(self) -> None:
        self._advance_demo("manual")
        self.auto_timer.start(4000)  # restart the auto cycle

    def _on_side_changed(self) -> None:
        state = DEMO_STATES[self._demo_index]
        self.players_label.setText(self._players_html(state["turn"]))

    def _copy(self, text: str, message: str) -> None:
        QApplication.clipboard().setText(text)
        self.status_label.setText(
            f'<span style="color:{GREEN}">●</span> {message} (demo)')

    def _toggle_debug(self) -> None:
        visible = not self.debug_box.isVisible()
        self.debug_box.setVisible(visible)
        self.debug_btn.setText("Debug ▴" if visible else "Debug ▾")


def main() -> int:
    app = QApplication(sys.argv)
    window = PreviewWindow()
    window.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
