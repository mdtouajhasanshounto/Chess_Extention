from __future__ import annotations

import threading
import time
from dataclasses import dataclass, field
from typing import Any, Callable

import chess
import chess.engine

from .stockfish_config import StockfishConfig


class StockfishEngineError(RuntimeError):
    """Raised when the Stockfish process cannot be used safely."""


@dataclass(frozen=True)
class EngineLine:
    """One engine analysis line normalized for UI display."""

    rank: int
    score_cp: int | None
    mate: int | None
    depth: int | None
    pv_uci: list[str]
    pv_san: list[str]

    @property
    def score_text(self) -> str:
        if self.mate is not None:
            return f"M{self.mate}" if self.mate > 0 else f"-M{abs(self.mate)}"
        if self.score_cp is None:
            return "--"
        pawns = self.score_cp / 100.0
        if abs(pawns) < 0.005:
            return "0.00"
        return f"{pawns:+.2f}"


@dataclass(frozen=True)
class EngineAnalysisResult:
    """Structured Stockfish analysis for one FEN position."""

    fen: str
    depth: int
    multipv: int
    lines: list[EngineLine] = field(default_factory=list)
    engine_name: str = "Stockfish"
    raw_info_count: int = 0

    @property
    def best_line(self) -> EngineLine | None:
        return self.lines[0] if self.lines else None

    @property
    def evaluation_text(self) -> str:
        line = self.best_line
        return line.score_text if line is not None else "--"


class StockfishEngine:
    """Small synchronous wrapper around python-chess UCI engine APIs."""

    def __init__(self, config: StockfishConfig | None = None) -> None:
        self.config = config or StockfishConfig()
        self._engine: chess.engine.SimpleEngine | None = None
        self._engine_name = "Stockfish"
        self._analysis_lock = threading.Lock()
        self._active_analysis: chess.engine.SimpleAnalysisResult | None = None

    def request_stop(self) -> None:
        """Stop the running search now; safe to call from any thread.

        python-chess posts the UCI ``stop`` onto the engine loop with
        ``call_soon_threadsafe``, so the UI thread can cancel a search
        that is blocking the worker thread.
        """
        with self._analysis_lock:
            analysis = self._active_analysis
        if analysis is not None:
            try:
                analysis.stop()
            except Exception:
                pass

    @property
    def is_running(self) -> bool:
        return self._engine is not None

    @property
    def engine_name(self) -> str:
        return self._engine_name

    def start(self) -> str:
        if self._engine is not None:
            return self._engine_name

        path = self.config.validate_engine_path()
        try:
            engine = chess.engine.SimpleEngine.popen_uci(
                str(path),
                timeout=self.config.startup_timeout_s,
            )
        except Exception as exc:  # pragma: no cover - exact backend errors vary
            raise StockfishEngineError(
                f"Failed to start Stockfish at {path}: {exc}"
            ) from exc

        self._engine = engine
        self._engine_name = self._resolve_engine_name(engine)
        try:
            self._configure_supported_options()
        except Exception:
            self.close()
            raise
        return self._engine_name

    def _resolve_engine_name(self, engine: chess.engine.SimpleEngine) -> str:
        engine_id = getattr(engine, "id", None)
        if isinstance(engine_id, dict):
            name = str(engine_id.get("name") or "").strip()
            author = str(engine_id.get("author") or "").strip()
            if name and author:
                return f"{name}"
            if name:
                return name
        return "Stockfish"

    def supported_options(self) -> list[str]:
        engine = self._require_engine()
        return sorted(str(key) for key in engine.options.keys())

    def configure(
        self,
        *,
        threads: int | None = None,
        hash_mb: int | None = None,
        skill_level: int | None = None,
    ) -> None:
        engine = self._require_engine()
        options: dict[str, int] = {}
        if threads is not None:
            if not (1 <= int(threads) <= 8):
                raise StockfishEngineError("Threads must be between 1 and 8")
            options["Threads"] = int(threads)
        if hash_mb is not None:
            if not (16 <= int(hash_mb) <= 1024):
                raise StockfishEngineError("Hash must be between 16 and 1024 MB")
            options["Hash"] = int(hash_mb)
        if skill_level is not None:
            if not (0 <= int(skill_level) <= 20):
                raise StockfishEngineError("Skill Level must be between 0 and 20")
            options["Skill Level"] = int(skill_level)
        if not options:
            return
        safe = {k: v for k, v in options.items() if k in engine.options}
        if not safe:
            return
        try:
            engine.configure(safe)
        except Exception as exc:
            raise StockfishEngineError(f"Failed to configure Stockfish: {exc}") from exc

    def _configure_supported_options(self) -> None:
        engine = self._require_engine()
        options = self.config.uci_options()
        # python-chess manages MultiPV during analyse(multipv=...); do not set it.
        options.pop("MultiPV", None)
        safe = {k: v for k, v in options.items() if k in engine.options}
        if safe:
            engine.configure(safe)

    def analyse_position(
        self,
        board: chess.Board,
        *,
        depth: int | None = None,
        multipv: int | None = None,
        movetime_ms: int | None = None,
        on_progress: Callable[[EngineAnalysisResult], None] | None = None,
        root_moves: list[chess.Move] | None = None,
    ) -> EngineAnalysisResult:
        """Analyse with streaming MultiPV updates.

        ``on_progress`` (if given) receives a partial result whenever the
        search deepens (throttled), so the UI can show lines improving
        live. ``movetime_ms`` caps thinking time in addition to depth —
        whichever limit hits first ends the search. A concurrent
        :meth:`request_stop` ends it immediately with the best lines so
        far.
        """
        engine = self._require_engine()
        if board is None:
            raise StockfishEngineError("A chess.Board is required for analysis")

        depth_value = self.config.default_depth if depth is None else int(depth)
        multipv_value = self.config.default_multipv if multipv is None else int(multipv)
        if not (1 <= depth_value <= 40):
            raise StockfishEngineError("Depth must be between 1 and 40")
        # The settings UI offers 1-3 lines, but Video Study's bubble
        # overlay asks for one line per legal move (capped at 64) so
        # it can pick each piece's best move from a single search
        # instead of running a separate search per piece.
        if not (1 <= multipv_value <= 64):
            raise StockfishEngineError("MultiPV must be between 1 and 64")
        if movetime_ms is not None and int(movetime_ms) < 1:
            raise StockfishEngineError("Movetime must be at least 1 ms")

        analysis_board = board.copy()
        limit = chess.engine.Limit(
            depth=depth_value,
            time=(int(movetime_ms) / 1000.0) if movetime_ms else None,
        )
        latest_by_rank: dict[int, dict[str, Any]] = {}
        info_count = 0
        last_emit = 0.0
        last_emit_depth = -1

        def build_result() -> EngineAnalysisResult:
            infos = [latest_by_rank[rank] for rank in sorted(latest_by_rank)]
            lines = self._normalize_infos(analysis_board, infos, multipv_value)
            reached = max(
                (line.depth for line in lines if line.depth is not None),
                default=depth_value,
            )
            return EngineAnalysisResult(
                fen=analysis_board.fen(),
                depth=reached,
                multipv=multipv_value,
                lines=lines,
                engine_name=self._engine_name,
                raw_info_count=info_count,
            )

        try:
            with engine.analysis(
                analysis_board, limit, multipv=multipv_value,
                root_moves=root_moves or None,
            ) as analysis:
                with self._analysis_lock:
                    self._active_analysis = analysis
                try:
                    for info in analysis:
                        info_count += 1
                        if not isinstance(info, dict) or not info.get("pv"):
                            continue
                        rank = int(info.get("multipv", 1) or 1)
                        latest_by_rank[rank] = info
                        if on_progress is not None:
                            depth_now = int(info.get("depth") or 0)
                            now = time.monotonic()
                            # Emit on a new depth, throttled so the UI
                            # stays smooth instead of repainting for
                            # every UCI info line.  30ms (not 120ms):
                            # a 100ms Video Study search must still
                            # deliver a deep-enough partial result for
                            # its first arrow before it finishes; the
                            # worker throttles UI delivery further.
                            if depth_now > last_emit_depth and (
                                now - last_emit >= 0.03 or last_emit_depth < 0
                            ):
                                last_emit = now
                                last_emit_depth = depth_now
                                on_progress(build_result())
                finally:
                    with self._analysis_lock:
                        if self._active_analysis is analysis:
                            self._active_analysis = None
        except chess.engine.EngineTerminatedError as exc:
            self.close()
            raise StockfishEngineError("Stockfish process terminated during analysis") from exc
        except chess.engine.EngineError as exc:
            raise StockfishEngineError(f"Stockfish analysis failed: {exc}") from exc
        except StockfishEngineError:
            raise
        except Exception as exc:
            raise StockfishEngineError(f"Stockfish analysis failed: {exc}") from exc

        return build_result()

    def best_move(
        self,
        board: chess.Board,
        *,
        depth: int | None = None,
        movetime_ms: int | None = None,
    ) -> chess.Move | None:
        result = self.analyse_position(
            board, depth=depth, multipv=1, movetime_ms=movetime_ms
        )
        best = result.best_line
        if best is None or not best.pv_uci:
            return None
        try:
            move = chess.Move.from_uci(best.pv_uci[0])
        except ValueError as exc:
            raise StockfishEngineError(
                f"Stockfish returned invalid UCI move: {best.pv_uci[0]!r}"
            ) from exc
        if move not in board.legal_moves:
            raise StockfishEngineError(
                f"Stockfish returned illegal move {move.uci()} for {board.fen()}"
            )
        return move

    def _normalize_infos(
        self,
        board: chess.Board,
        infos: list[dict[str, Any]],
        multipv: int,
    ) -> list[EngineLine]:
        lines: list[EngineLine] = []
        for index, info in enumerate(infos, start=1):
            rank = int(info.get("multipv", index) or index) if isinstance(info, dict) else index
            if not isinstance(info, dict):
                continue
            pv = info.get("pv") or []
            if not pv:
                continue
            pv_uci: list[str] = []
            pv_san: list[str] = []
            pv_board = board.copy()
            for move in pv:
                if not isinstance(move, chess.Move):
                    continue
                if move not in pv_board.legal_moves:
                    break
                pv_uci.append(move.uci())
                pv_san.append(pv_board.san(move))
                pv_board.push(move)
            if not pv_uci:
                continue

            score_obj = info.get("score")
            mate: int | None = None
            score_cp: int | None = None
            if score_obj is not None:
                white = score_obj.white()
                mate = white.mate()
                if mate is None:
                    # Use a bounded centipawn score; python-chess may return None in rare cases.
                    cp = white.score(mate_score=100000)
                    score_cp = int(cp) if cp is not None else None

            depth_value = info.get("depth")
            lines.append(
                EngineLine(
                    rank=rank,
                    score_cp=score_cp,
                    mate=mate,
                    depth=int(depth_value) if isinstance(depth_value, int) else None,
                    pv_uci=pv_uci,
                    pv_san=pv_san,
                )
            )
            if len(lines) >= multipv:
                break
        return lines

    def close(self) -> None:
        engine = self._engine
        self._engine = None
        if engine is None:
            return
        try:
            engine.quit()
        except Exception:
            try:
                engine.close()
            except Exception:
                pass

    def _require_engine(self) -> chess.engine.SimpleEngine:
        if self._engine is None:
            raise StockfishEngineError("Stockfish engine is not started")
        return self._engine
