"""Formatter registry for metadata sidecar export.

Formatters turn the normalized `SidecarMetadata` model into concrete files for
one downstream consumer each. The registry mirrors the output-handler registry
in `shelfmark.download.outputs` so both extension points behave the same way.

Adding a new target format means adding one module under `formatters/` with a
`@register_sidecar_formatter(...)` function; nothing else in the pipeline needs
to change.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING

from shelfmark.core.logger import setup_logger

if TYPE_CHECKING:
    from pathlib import Path

    from .model import SidecarMetadata

logger = setup_logger(__name__)


@dataclass(frozen=True)
class SidecarOutput:
    """A single sidecar file to write."""

    path: Path
    content: bytes


SidecarFormatterFunc = Callable[["SidecarMetadata"], list[SidecarOutput]]


@dataclass(frozen=True)
class SidecarFormatter:
    """Registered formatter for one downstream metadata format."""

    name: str
    label: str
    description: str
    formatter: SidecarFormatterFunc


_FORMATTER_REGISTRY: dict[str, SidecarFormatter] = {}
_FORMATTERS_LOADED = False


def register_sidecar_formatter(
    name: str,
    *,
    label: str,
    description: str = "",
) -> Callable[[SidecarFormatterFunc], SidecarFormatterFunc]:
    """Register a sidecar formatter under a stable config name."""

    def decorator(func: SidecarFormatterFunc) -> SidecarFormatterFunc:
        _FORMATTER_REGISTRY[name] = SidecarFormatter(
            name=name,
            label=label,
            description=description,
            formatter=func,
        )
        return func

    return decorator


def load_sidecar_formatters() -> None:
    """Load built-in sidecar formatters exactly once."""
    global _FORMATTERS_LOADED
    if _FORMATTERS_LOADED:
        return

    from .formatters import audiobookshelf as audiobookshelf
    from .formatters import cwa as cwa

    _FORMATTERS_LOADED = True


def get_sidecar_formatter(name: str) -> SidecarFormatter | None:
    """Return a registered formatter by name, or None when unknown."""
    load_sidecar_formatters()
    return _FORMATTER_REGISTRY.get(name.strip().lower())


def available_sidecar_formats() -> list[SidecarFormatter]:
    """Return every registered formatter, ordered by name."""
    load_sidecar_formatters()
    return [_FORMATTER_REGISTRY[key] for key in sorted(_FORMATTER_REGISTRY)]


__all__ = [
    "SidecarFormatter",
    "SidecarOutput",
    "available_sidecar_formats",
    "get_sidecar_formatter",
    "load_sidecar_formatters",
    "register_sidecar_formatter",
]
