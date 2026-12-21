from __future__ import annotations

import os
import shutil
from dataclasses import dataclass
from pathlib import Path


PACKAGE_ROOT = Path(__file__).resolve().parents[1]
BUNDLED_STOCKFISH_DIR = PACKAGE_ROOT / "engine" / "stockfish"


def _find_bundled_engine() -> Path:
    preferred = [
        BUNDLED_STOCKFISH_DIR / "stockfish-windows-x86-64-avx2.exe",
        BUNDLED_STOCKFISH_DIR / "stockfish-windows-x86-64-universal.exe",
        BUNDLED_STOCKFISH_DIR / "stockfish.exe",
    ]
    for p in preferred:
        if p.exists():
            return p
    if BUNDLED_STOCKFISH_DIR.exists():
        exes = sorted(BUNDLED_STOCKFISH_DIR.glob("stockfish*.exe"))
        if exes:
            return exes[0]
    # fallback to old project path only if bundled missing
    legacy = Path(r"D:\CHESS\engine\stockfish\stockfish-windows-x86-64-universal.exe")
    return legacy


DEFAULT_STOCKFISH_PATH = _find_bundled_engine()


def default_engine_path() -> Path:
    """Resolve Stockfish: env override, bundled path, then PATH lookup."""
    override = os.environ.get("SHANTO_STOCKFISH_PATH", "").strip()
    if override:
        return Path(override)
    if DEFAULT_STOCKFISH_PATH.exists():
        return DEFAULT_STOCKFISH_PATH
    found = shutil.which("stockfish")
    return Path(found) if found else DEFAULT_STOCKFISH_PATH


class StockfishConfigError(ValueError):
    """Raised when Stockfish configuration is invalid."""


@dataclass(frozen=True)
class StockfishConfig:
    """Validated configuration for the local Stockfish UCI engine."""

    engine_path: Path | None = None
    default_depth: int = 18
    default_multipv: int = 3
    startup_timeout_s: float = 30.0
    analysis_timeout_s: float = 60.0
    shutdown_timeout_s: float = 5.0
    hash_mb: int = 128
    threads: int = 2
    skill_level: int | None = None

    def __post_init__(self) -> None:
        engine_path = (
            default_engine_path() if self.engine_path is None else Path(self.engine_path)
        )
        object.__setattr__(self, "engine_path", engine_path)

        if not isinstance(self.default_depth, int) or not (1 <= self.default_depth <= 40):
            raise StockfishConfigError("default_depth must be an integer between 1 and 40")
        if not isinstance(self.default_multipv, int) or not (1 <= self.default_multipv <= 3):
            raise StockfishConfigError("default_multipv must be an integer between 1 and 3")
        if not isinstance(self.hash_mb, int) or not (16 <= self.hash_mb <= 1024):
            raise StockfishConfigError("hash_mb must be an integer between 16 and 1024")
        if not isinstance(self.threads, int) or not (1 <= self.threads <= 8):
            raise StockfishConfigError("threads must be an integer between 1 and 8")
        if self.startup_timeout_s <= 0 or self.startup_timeout_s > 120:
            raise StockfishConfigError("startup_timeout_s must be > 0 and <= 120")
        if self.analysis_timeout_s <= 0 or self.analysis_timeout_s > 300:
            raise StockfishConfigError("analysis_timeout_s must be > 0 and <= 300")
        if self.shutdown_timeout_s <= 0 or self.shutdown_timeout_s > 30:
            raise StockfishConfigError("shutdown_timeout_s must be > 0 and <= 30")
        if self.skill_level is not None and not (0 <= int(self.skill_level) <= 20):
            raise StockfishConfigError("skill_level must be between 0 and 20 when set")

    @property
    def engine_path_text(self) -> str:
        return str(self.engine_path)

    def validate_engine_path(self) -> Path:
        path = Path(self.engine_path)
        if not path.exists():
            raise FileNotFoundError(f"Stockfish executable not found: {path}")
        if not path.is_file():
            raise StockfishConfigError(f"Stockfish path is not a file: {path}")
        return path

    def uci_options(self) -> dict[str, int | bool | str]:
        options: dict[str, int | bool | str] = {
            "Threads": self.threads,
            "Hash": self.hash_mb,
        }
        if self.skill_level is not None:
            options["Skill Level"] = int(self.skill_level)
        return options
