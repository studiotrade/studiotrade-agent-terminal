"""Where prices come from. One file per source.

To add one, copy `coinbase.py`, change it, and save it here or in your own
`~/.agent-terminal/sources/` folder. Any file there with a `Source` class is loaded,
as long as no other source has its name.
"""

import importlib.util
import pkgutil
import traceback
from pathlib import Path

from .base import Source

PARTS = ("base", "bybit_account")


def load_sources(config: dict, extra: Path | None = None) -> tuple[dict[str, Source], list[dict]]:
    """Start every source. A broken one is reported and doesn't stop the others."""
    sources: dict[str, Source] = {}
    broken: list[dict] = []
    files = [(m.name, Path(__file__).parent / f"{m.name}.py") for m in pkgutil.iter_modules(__path__) if m.name not in PARTS]
    if extra and extra.is_dir():
        files += [(path.stem, path) for path in sorted(extra.glob("*.py"))]
    for name, path in files:
        try:
            spec = importlib.util.spec_from_file_location(f"agent_terminal.sources.{name}", path)
            if not spec or not spec.loader:
                raise ImportError("Python can't load this file")
            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)
            source = module.Source(config.get(name) or {})
            if taken := next((other for other in sources if other.lower() == source.name.lower()), None):
                broken.append({"source": name, "file": str(path), "problem": (
                    f"{path} wasn't loaded, because there's already a source called {taken}. "
                    "Give it another name in that file.")})
            else:
                sources[source.name] = source
        except Exception as error:
            broken.append({"source": name, "file": str(path), "problem": _what_broke(error, path)})
    return sources, broken


def _what_broke(error: Exception, path: Path) -> str:
    """Never the error's own words, because they could quote a key from the settings, and status shows this."""
    lines = [step.lineno for step in traceback.extract_tb(error.__traceback__) if step.filename == str(path)]
    line = error.lineno if isinstance(error, SyntaxError) else lines[-1] if lines else None
    return type(error).__name__ + (f" on line {line}" if line else "")
