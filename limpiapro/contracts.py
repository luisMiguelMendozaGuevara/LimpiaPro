"""Structural contracts shared by pages and application services.

This module defines Protocol classes (PEP 544 - Structural Subtyping)
that serve as interfaces between the UI pages and the application core.

Design Principles:
1. Decoupling: Pages depend on Protocols, not concrete classes.
2. Minimal Surface: Each Protocol exposes only the methods/attributes
   that the consumer actually needs, preventing tight coupling.
3. Type Safety: Enables static type checkers (mypy, pyright) to verify
   that the UI and core are compatible without runtime inheritance.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any, Protocol


class CacheStore(Protocol):
    """Protocol for a cache backend that stores category scan results.

    Implementations: CacheService (services/cache_service.py)
    """

    def load(self) -> dict[str, Any]:
        """Load cached data from storage."""
        ...

    def save(self, data: dict[str, dict[str, int]], platform_name: str) -> None:
        """Persist data to storage.

        Args:
            data: Dictionary mapping category keys to {size, files}.
            platform_name: Identifier for the current OS platform.
        """
        ...

    def age_seconds(self, now: float | None = None) -> float | None:
        """Age of the cached snapshot in seconds (None when absent).

        Consumed by the incremental startup (B1): the UI shows how old
        the applied cache is (main_window._auto_analyze_startup).
        """
        ...

    def is_fresh(self, max_age_seconds: float = ..., now: float | None = None) -> bool:
        """True when the cache can stand in for a fresh analysis."""
        ...


class CleanCategoryProtocol(Protocol):
    """Protocol for a cleaning category.

    This defines the interface that all category objects must implement
    to be compatible with the controller and pages.

    Implementations: CleanCategory (categories.py)
    """

    # Attributes
    key: str
    label: str
    description: str
    icon: str
    needs_admin: bool
    size: int
    files: int
    recycle_bin: bool
    rules: list
    is_rule_based: bool

    def scan(
        self,
        on_progress: Callable[[int], None] | None = None,
        should_cancel: Callable[[], bool] | None = None,
    ) -> int:
        """Scan the category to compute size and file count.

        Args:
            on_progress: Callback invoked periodically with the running
                file count.
            should_cancel: Callback that returns True if the scan should abort.

        Returns:
            int: The total size in BYTES of all matched targets (the file
                 count lands in the category's ``files`` attribute).
        """
        ...

    def list_files(self, limit: int = 1000) -> tuple[list[str], int]:
        """Collect a list of files to be cleaned (preview).

        Args:
            limit: Maximum number of files to collect.

        Returns:
            tuple: (list_of_file_paths, total_scanned_count).
        """
        ...

    def clean(
        self,
        on_file: Callable[[str], None] | None = None,
        on_progress: Callable[[float], None] | None = None,
        target_bytes: int = 0,
        should_cancel: Callable[[], bool] | None = None,
        to_recycle: bool = False,
    ) -> tuple[int, int, int]:
        """Execute the deletion operation (signature mirrors the core).

        Args:
            on_file: Callback invoked with each target path before
                deletion (UI logging).
            on_progress: Callback invoked with progress fraction (0.0 to 1.0).
            target_bytes: Expected total bytes to free (for progress calculation).
            should_cancel: Callback that returns True if the clean should abort.
            to_recycle: Move targets to the recycle bin instead of
                deleting them permanently (Lote B2 opt-in).

        Returns:
            tuple: (removed_count, error_count, freed_bytes).
        """
        ...
