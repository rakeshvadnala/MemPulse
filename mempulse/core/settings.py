"""User settings, stored as JSON. Bad files or values fall back to safe ones."""
import json
import logging
import os
from dataclasses import asdict, dataclass, fields
from pathlib import Path
from typing import ClassVar

log = logging.getLogger(__name__)

INTERVALS = (1, 2, 5, 10)


def data_dir() -> Path:
    base = os.environ.get("MEMPULSE_DATA_DIR")
    path = Path(base) if base else Path(os.environ["LOCALAPPDATA"]) / "MemPulse"
    path.mkdir(parents=True, exist_ok=True)
    return path


@dataclass(frozen=True)
class Settings:
    interval: int = 2
    thresholds: tuple = (80, 90)
    low_memory_gb: float = 1.0
    notifications: bool = True
    leak_detection: bool = True
    leak_window_min: int = 15
    leak_growth_mb: int = 100
    high_process_pct: float = 5.0
    minimize_to_tray: bool = True
    close_to_tray: bool = False

    LIMITS: ClassVar[dict] = {"low_memory_gb": (0.1, 64.0), "leak_window_min": (5, 120),
                              "leak_growth_mb": (10, 10240), "high_process_pct": (1.0, 90.0)}

    @classmethod
    def from_dict(cls, raw: dict) -> "Settings":
        clean = {}
        for f in fields(cls):
            if f.name not in raw:
                continue
            value = raw[f.name]
            try:
                if f.name == "thresholds":
                    value = tuple(sorted({int(v) for v in value if 10 <= int(v) <= 99}))
                elif f.name == "interval":
                    value = min(INTERVALS, key=lambda i: abs(i - float(value)))
                elif isinstance(f.default, bool):
                    if not isinstance(value, bool):
                        continue
                else:
                    low, high = cls.LIMITS[f.name]
                    value = type(f.default)(max(low, min(high, float(value))))
            except (TypeError, ValueError, OverflowError):
                continue
            clean[f.name] = value
        return cls(**clean)

    @classmethod
    def load(cls, path: Path) -> "Settings":
        try:
            raw = json.loads(path.read_text("utf-8"))
            return cls.from_dict(raw) if isinstance(raw, dict) else cls()
        except FileNotFoundError:
            return cls()
        except (OSError, ValueError):
            log.exception("Settings could not be read; using defaults")
            return cls()

    def save(self, path: Path) -> None:
        temporary = path.with_suffix(".tmp")
        temporary.write_text(json.dumps(asdict(self), indent=2), "utf-8")
        os.replace(temporary, path)
