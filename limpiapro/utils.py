"""Common utilities: paths, formatting, deletion and folder measuring.

This module provides the foundational building blocks for the entire application:

Core Responsibilities:
    - **Filesystem Operations**: Optimized folder scanning (_iter_tree_files,
      _fast_folder_stats) and safe deletion (_delete_measured) using os.scandir
      for cached stat information.
    - **Parallel Execution**: ThreadPoolExecutor wrapper (_parallel_map) for
      concurrent file operations without disk thrashing.
    - **Error Classification**: Structured deletion error reporting (DeleteError)
      with detailed error kinds (in_use, access_denied, not_found, etc.).
    - **Safety Integration**: Re-exports is_safe_delete_target from safety.py
      for backwards compatibility, ensuring all deletion operations pass through
      the central safety policy.
    - **System Utilities**: Admin privilege detection, human-readable size
      formatting, OEM code page handling for Windows console output.

Performance Optimizations:
    - Single-pass traversal: _delete_measured measures and deletes in one walk,
      avoiding the old measure-then-rmtree pattern that scanned twice.
    - Cached DirEntry stats: os.scandir provides is_dir/is_file and stat() without
      extra syscalls, critical for 20k+ file scans.
    - Chunked progress reporting: Updates every N files to avoid UI flooding.

Safety Guarantees:
    - All destructive operations pass through is_safe_delete_target() before
      touching the filesystem (P0-2).
    - Junctions/reparse points are never descended into during walks.
    - Read-only files are made writable before deletion attempts.
    - Symlinks/junctions are removed without following their targets.
"""

import contextlib
import ctypes
import errno
import glob as globmod
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import threading
import time
from collections.abc import Callable, Generator
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass

# Recycle-bin backend (send2trash): optional at import time so exotic
# environments can still import utils; recycle_path reports a clear error
# when the backend is missing instead of crashing the app.
try:
    from send2trash import send2trash as _send2trash
except ImportError:  # pragma: no cover - backend is a pinned dependency
    _send2trash = None

from .paths import get_logs_dir
from .safety import SafetyGuard, is_safe_delete_target

# ---------------------------------------------------------------------------
# Junction detection (Lote E1.1: os.path.isjunction is Python 3.12+)
# ---------------------------------------------------------------------------
# The project supports Python 3.10/3.11 (pyproject requires-python), where
# os.path.isjunction() does not exist. Every junction check in the codebase
# MUST go through this single abstraction; the Windows fallback reads the
# reparse tag with a non-following stat, which is exactly what the native
# implementation does (and what keeps broken junctions detectable).

_IO_REPARSE_TAG_MOUNT_POINT = 0xA000_0003


def _entry_is_junction(entry) -> bool:
    """True when a DirEntry is an NTFS junction, using its cached stat.

    SECURITY: junctions are never descended into nor followed (the callers
    check both this and entry.is_symlink()).

    PERFORMANCE: os.path.isjunction(path) pays one lstat per call, which in
    a winapp2 walk is tens of thousands of syscalls (3.4 s of a 14.7 s
    preview). On Windows the DirEntry stat is already cached from
    FindNextFile, so the reparse tag can be read without a syscall.

    Args:
        entry: An os.DirEntry (from os.scandir).

    Returns:
        bool: True for a junction (a symlink is NOT a junction: check
            entry.is_symlink() separately).
    """
    if entry.is_symlink():
        return False
    try:
        st = entry.stat(follow_symlinks=False)
    except OSError:
        return False
    return getattr(st, "st_reparse_tag", 0) == _IO_REPARSE_TAG_MOUNT_POINT


def _isjunction_reparse(path: str) -> bool:
    """Python 3.10/3.11 Windows fallback for os.path.isjunction().

    Reads the reparse tag from a non-following stat, exactly what the
    native 3.12+ implementation does, so broken junctions (deleted
    target) are still detected: the reparse point itself stats fine.
    SECURITY: this is NOT an islink() substitute — a junction is not a
    symlink; walk/delete call sites check both and must never descend
    into either.
    """
    try:
        st = os.stat(path, follow_symlinks=False)
    except OSError:
        return False
    return getattr(st, "st_reparse_tag", 0) == _IO_REPARSE_TAG_MOUNT_POINT


if hasattr(os.path, "isjunction"):  # Python >= 3.12: native, exact.
    def is_junction(path: str) -> bool:
        """True when `path` is a junction (native os.path.isjunction, 3.12+).

        Kept as a thin wrapper so call sites never reference
        os.path.isjunction directly: on 3.10/3.11 that attribute does not
        exist and every delete/scan path would crash with AttributeError.
        """
        return os.path.isjunction(path)
elif sys.platform == "win32":
    is_junction = _isjunction_reparse
else:
    def is_junction(path: str) -> bool:
        """POSIX filesystems have no junctions: always False.

        Symlinks keep their own os.path.islink() checks at every call
        site, so the never-descend guarantee is unchanged."""
        return False

# Progress reporting intervals: how many files between notifications.
# Tuned to balance UI responsiveness with performance overhead.
PROGRESS_STATS = 500      # For fast folder stats (scandir-based scans)
PROGRESS_DELETE = 20      # For deletion operations
DEFAULT_WORKERS = 4       # Default thread pool size for parallel operations

# Log-hygiene limits: the error log must never grow unbounded, and free-text
# written to logs must never carry the user's home path in plaintext.
_ERRLOG_MAX_BYTES = 2 * 1024 * 1024  # rotate limpiapro_error.log at 2 MB
_LOG_BACKUPS = 2                     # kept generations (.1 / .2)


# Windows error codes (winerror) used to classify deletion failures.
# These map OSError.winerror values to semantic error kinds.
_WINERROR_IN_USE = 32          # ERROR_SHARING_VIOLATION: file locked by another process
_WINERROR_ACCESS_DENIED = 5    # ERROR_ACCESS_DENIED: insufficient permissions
_WINERROR_NOT_FOUND = 2        # ERROR_FILE_NOT_FOUND: file doesn't exist
_WINERROR_PATH_NOT_FOUND = 3   # ERROR_PATH_NOT_FOUND: directory doesn't exist
_WINERROR_DIR_NOT_EMPTY = 145  # ERROR_DIR_NOT_EMPTY: rmdir on non-empty dir


@dataclass
class DeleteError:
    """One failed deletion with enough detail to diagnose it.
    
    This structured error object captures all relevant information about a
    deletion failure, enabling the UI to report exactly which path failed,
    why it failed, and what type of failure occurred (instead of a bare
    "n errors" counter).
    
    Attributes:
        path (str): Absolute path of the file/folder that failed to delete.
        operation (str): The operation attempted: "remove" | "rmtree" | "rmdir" | "safety".
        kind (str): Semantic error classification from _classify_error():
                    "in_use" | "access_denied" | "not_found" | "readonly" |
                    "dir_not_empty" | "safety" | "other".
        code (int): Windows error code (winerror) when available, else errno. 0 if unknown.
        message (str): Human-readable error message from the exception or custom message.
        
    Example:
        >>> err = DeleteError(
        ...     path="C:\\\\Temp\\\\locked.tmp",
        ...     operation="remove",
        ...     kind="in_use",
        ...     code=32,
        ...     message="[WinError 32] The process cannot access the file"
        ... )
    """
    path: str
    operation: str              # "remove" | "rmtree" | "rmdir" | "safety"
    kind: str                   # see _classify_error kind values
    code: int = 0               # winerror when available, else errno
    message: str = ""


def _winerror(e: OSError) -> int:
    """Extract the preferred error code for diagnostics: winerror, then errno.
    
    Windows OSError exceptions carry both .winerror (Windows-specific code) and
    .errno (POSIX-style code). This function prefers winerror when available,
    as it provides more precise Windows error semantics.
    
    Args:
        e (OSError): The exception to extract the code from.
        
    Returns:
        int: The error code (winerror preferred, errno fallback), or 0 if neither exists.
    """
    return int(getattr(e, "winerror", 0) or e.errno or 0)


def _classify_error(e: OSError) -> str:
    """Classify a deletion OSError into a stable, short kind string.
    
    Maps Windows error codes (winerror) and POSIX errno values to semantic
    error kinds that the UI can use to display meaningful error messages
    and statistics.
    
    Args:
        e (OSError): The exception to classify.
        
    Returns:
        str: One of:
            - "in_use": File is locked by another process (ERROR_SHARING_VIOLATION).
            - "access_denied": Insufficient permissions (ERROR_ACCESS_DENIED, EACCES, EPERM).
            - "not_found": File/directory doesn't exist (ERROR_FILE_NOT_FOUND, ENOENT).
            - "dir_not_empty": Directory is not empty (ERROR_DIR_NOT_EMPTY).
            - "readonly": File is read-only (treated as access_denied).
            - "other": Unclassified error.
            
    Notes:
        - This classification is used by DeleteError.kind for UI reporting.
        - The "readonly" kind is currently mapped to "access_denied" as they
          share the same recovery strategy (make writable and retry).
    """
    code = _winerror(e)
    if code == _WINERROR_IN_USE:
        return "in_use"
    if code == _WINERROR_ACCESS_DENIED:
        return "access_denied"
    if code in (_WINERROR_NOT_FOUND, _WINERROR_PATH_NOT_FOUND):
        return "not_found"
    if code == _WINERROR_DIR_NOT_EMPTY:
        return "dir_not_empty"
    err = int(getattr(e, "errno", 0) or 0)
    if err in (errno.EACCES, errno.EPERM):
        return "access_denied"
    if err == errno.ENOENT:
        return "not_found"
    return "other"


def _make_error(path: str, operation: str, e: OSError | None,
                kind: str | None = None,
                message: str = "") -> DeleteError:
    """Build a DeleteError from an OSError (or a fixed kind, e.g. a safety
    policy rejection where there is no underlying exception).
    
    This factory function standardizes error creation, handling both
    exception-based errors (with automatic classification) and synthetic
    errors (e.g., safety policy rejections with no OSError).
    
    Args:
        path (str): Absolute path of the target.
        operation (str): The operation that failed ("remove", "rmtree", "rmdir", "safety").
        e (OSError | None): The exception that occurred, or None for synthetic errors.
        kind (str | None, optional): Override the automatic error classification.
                                     Used for "safety" errors with no OSError.
        message (str, optional): Custom error message. If empty, uses str(e).
        
    Returns:
        DeleteError: A fully populated DeleteError instance.
        
    Example:
        >>> # From an OSError:
        >>> err = _make_error("C:\\\\Temp\\\\file.tmp", "remove", OSError(13, "Permission denied"))
        >>> # Synthetic safety error:
        >>> err = _make_error("C:\\\\Users\\\\John\\\\Documents", "safety", None, kind="safety", message="refused")
    """
    if kind is None:
        kind = _classify_error(e) if e is not None else "other"
    return DeleteError(path=path, operation=operation, kind=kind,
                       code=_winerror(e) if e is not None else 0,
                       message=message or (str(e) if e is not None else ""))


# --------------------------------------------------------------------------
# Delete safety layer (P0-2): a central policy gate that every destructive
# operation must pass BEFORE touching the filesystem. The policy lives in
# limpiapro.safety (SafetyGuard); is_safe_delete_target is re-exported at
# the top of this module so the historical import path keeps working while
# the gate itself is a single shared object the UI can never bypass.
# --------------------------------------------------------------------------

def is_drive_root(path: str) -> bool:
    """Check if a path is exactly a drive root like 'C:\\\\'.
    
    This is a convenience wrapper around SafetyGuard.is_drive_root() for
    backwards compatibility and ease of use.
    
    Args:
        path (str): The path to check (may contain %ENV% variables).
        
    Returns:
        bool: True if the path is a drive root (e.g., "C:\\\\", "D:/"), False otherwise.
        
    Example:
        >>> is_drive_root("C:\\\\")
        True
        >>> is_drive_root("C:\\\\Windows")
        False
    """
    return SafetyGuard.is_drive_root(path)


def app_dir() -> str:
    """Get the application directory (works packaged with PyInstaller too).
    
    In development, this is the project root: the folder holding limpiador.py,
    winapp2.ini, the cache file, and the error log. When packaged with
    PyInstaller, it's the directory containing the executable.
    
    Returns:
        str: Absolute path to the application directory.
        
    Notes:
        - Detects PyInstaller packaging via sys.frozen flag.
        - Used by paths.py and winapp2.py to locate bundled resources.
    """
    if getattr(sys, "frozen", False):
        return os.path.dirname(os.path.abspath(sys.executable))
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def data_dir() -> str:
    """Get the directory holding READ-ONLY bundled data (winapp2.ini, icons).

    PyInstaller >= 6 unpacks spec `datas` into the `_internal` folder for
    OneDir builds and into the extraction dir for one-file builds; both are
    `sys._MEIPASS` at runtime. Looking bundled data up here (instead of
    app_dir()) makes it impossible for the exe to lose its resources by
    moving the folder or by the datas landing next to the exe.

    Returns:
        str: Absolute path to the bundled-data directory.
    """
    if getattr(sys, "frozen", False):
        return getattr(sys, "_MEIPASS", app_dir())
    return app_dir()


def is_admin() -> bool:
    """Check if the process is running with elevated (UAC administrator) privileges.
    
    Uses the Windows shell32.IsUserAnAdmin() API to determine if the current
    process has full administrative rights.
    
    Returns:
        bool: True if running as administrator, False otherwise.
        
    Notes:
        - Returns False on non-Windows platforms or if the API call fails.
        - Used by app_qt.py to trigger UAC elevation if needed.
        - Some categories (temp, apps, winapp) require admin privileges.
    """
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        return False


def format_size(num: float) -> str:
    """Convert bytes to a human-readable size string (KB/MB/GB/TB/PB).
    
    Formats a numeric byte count into a human-friendly string with appropriate
    units. Negative values are displayed as "-" to indicate errors or unknowns.
    
    Args:
        num (float): Size in bytes. Can be int or float.
        
    Returns:
        str: Formatted string like "1.5 MB", "512 B", or "-" for negatives.
        
    Example:
        >>> format_size(1024)
        '1.0 KB'
        >>> format_size(1536)
        '1.5 KB'
        >>> format_size(-1)
        '-'
        >>> format_size(500)
        '500 B'
    """
    if isinstance(num, int) and num < 0:
        return "-"
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if num < 1024.0:
            return f"{num:.1f} {unit}" if unit != "B" else f"{int(num)} B"
        num /= 1024.0
    return f"{num:.1f} PB"


def glob_like(path: str) -> list[str]:
    """Expand glob wildcards in a path, or return the path as-is if no wildcards.
    
    This function checks if the path contains glob wildcards (*, ?, [) and
    expands them using glob.glob(). If no wildcards are present, it returns
    the path in a list without filesystem access (efficient for plain paths).
    
    Args:
        path (str): Path that may contain wildcards (e.g., "C:\\\\Temp\\\\*.tmp").
        
    Returns:
        list[str]: List of expanded paths matching the glob pattern, or
                   [path] if no wildcards are present.
                   
    Example:
        >>> glob_like("C:\\\\Temp\\\\*.tmp")
        ['C:\\\\Temp\\\\file1.tmp', 'C:\\\\Temp\\\\file2.tmp']
        >>> glob_like("C:\\\\Windows\\\\Temp")
        ['C:\\\\Windows\\\\Temp']
    """
    if any(ch in path for ch in "*?["):
        return globmod.glob(path)
    return [path]


def _parallel_map(func: Callable, items, workers: int | None = None) -> list:
    """Apply a function to every item in parallel across multiple threads.
    
    Uses ThreadPoolExecutor to distribute work across up to `workers` threads
    (default: 4). Results are returned in the same order as the input items.
    Failed tasks yield None instead of raising exceptions.
    
    Args:
        func (Callable): Function to apply to each item. Should handle its
                        own exceptions or be exception-safe.
        items (Iterable): Collection of items to process.
        workers (int | None, optional): Maximum number of threads. Defaults to
                                        DEFAULT_WORKERS (4). Capped at len(items).
                                        
    Returns:
        list: Results in the same order as items. Failed tasks return None.
        
    Notes:
        - Single-item optimization: If len(items) == 1 or workers == 1, runs
          synchronously without ThreadPoolExecutor overhead.
        - Error handling: Exceptions in func are caught and None is returned
          for that item, preventing one failure from stopping the entire batch.
        - Thread count: Capped at min(len(items), workers) to avoid creating
          more threads than items.
        - Disk I/O: The default worker count (4) is tuned to avoid disk thrashing
          on mechanical drives while still providing parallelism for SSDs.
    """
    items = list(items)
    if not items:
        return []
    if len(items) == 1:
        try:
            return [func(items[0])]
        except Exception:
            return [None]
    if workers == 1:
        # Synchronous path: no pool, but every item still gets processed.
        out = []
        for it in items:
            try:
                out.append(func(it))
            except Exception:  # noqa: PERF203 - one failure must not abort the batch
                out.append(None)
        return out
    w = min(len(items), workers or DEFAULT_WORKERS)
    with ThreadPoolExecutor(max_workers=w) as pool:
        futures = [pool.submit(func, it) for it in items]
        out = []
        for f in futures:
            try:
                out.append(f.result())
            except Exception:  # noqa: PERF203 - one failed future must not abort the batch
                out.append(None)
        return out


def _iter_tree_files(folder: str, should_cancel=None, recurse: bool = True):
    """Yield a DirEntry per regular file under `folder` (depth-first traversal).
    
    This is the core filesystem traversal function used by scanning, preview,
    and deletion operations. It uses os.scandir() for cached stat information,
    avoiding the old os.walk() + os.path.getsize() pattern that paid one extra
    syscall per file (a measured hotspot with 20k+ winapp targets).
    
    Args:
        folder (str): Absolute path to the root folder to traverse.
        should_cancel (callable, optional): Zero-argument function that returns
                                           True to stop traversal early.
        recurse (bool, optional): If True, traverse subdirectories recursively.
                                  If False, only traverse the top level. Defaults to True.
                                  
    Yields:
        os.DirEntry: Directory entry for each regular file (not directories).
        
    Notes:
        - Performance: Uses os.scandir() which provides cached is_dir/is_file
          and stat() information, avoiding redundant syscalls.
        - Junction safety: Never descends into junctions/reparse points.
          os.scandir reports them as directories, so without this check, a walk
          would traverse INTO the junction target and count/delete content that
          lives outside the physical tree (e.g., inside a protected user folder).
        - Error handling: OSError on any entry just skips that subtree/file.
        - Cooperative cancellation: Checks should_cancel() between entries.
        - Depth-first: Uses a stack-based approach for memory efficiency.
    """
    stack = []
    try:
        stack.append(os.scandir(folder))
    except OSError:
        return
    try:
        while stack:
            if should_cancel and should_cancel():
                # Open iterators are closed by the finally block below:
                # on Windows, an open directory handle blocks later
                # deletion/rename of that folder (P0 fix: cancellation
                # used to leak every still-open scandir handle until GC).
                return
            try:
                entry = next(stack[-1])
            except StopIteration:
                stack.pop().close()
                continue
            except OSError:
                stack.pop().close()
                continue
            try:
                if entry.is_dir(follow_symlinks=False):
                    if _entry_is_junction(entry) or not recurse:
                        continue
                    stack.append(os.scandir(entry.path))
                elif entry.is_file(follow_symlinks=False):
                    yield entry
            except OSError:
                continue
    finally:
        # Close any scandir iterator left open on this path: early return
        # (cancellation) or generator abandonment (GeneratorExit from a
        # consumer breaking out mid-walk). Exhausted iterators were already
        # popped+closed above, so this only touches live ones.
        for _it in stack:
            _it.close()
        stack.clear()


def iter_file_stats(folder: str, should_cancel=None):
    """Yield (path, size_bytes, mtime_ns) for each regular file under `folder`.

    Single traversal, single cached stat per file: the duplicates scanner
    needs the size to group and the mtime_ns to validate a snapshot, and
    asking os.stat() again for the snapshot paid one extra syscall per
    candidate file.

    Args:
        folder (str): Root folder to traverse.
        should_cancel (callable, optional): Cooperative cancellation.

    Yields:
        tuple[str, int, int]: (absolute_path, size_in_bytes, mtime_ns).
    """
    for entry in _iter_tree_files(folder, should_cancel):
        try:
            st = entry.stat()
        except OSError:
            continue
        yield entry.path, st.st_size, st.st_mtime_ns


def iter_file_sizes(folder: str, should_cancel=None) -> Generator[tuple[str, int], None, None]:
    """Generator walking a folder with os.scandir (cached stat) yielding (path, size_bytes).
    
    This is a convenience wrapper around _iter_tree_files that extracts the
    file size from each DirEntry's stat() information. Faster than os.walk()
    + getsize() (one syscall less per file).
    
    Args:
        folder (str): Absolute path to the root folder to traverse.
        should_cancel (callable, optional): Zero-argument function that returns
                                           True to stop traversal early.
                                           
    Yields:
        tuple[str, int]: (absolute_path, size_in_bytes) for each regular file.
        
    Notes:
        - Never descends into junctions (inherited from _iter_tree_files).
        - OSError on any entry just skips that subtree/file.
        - Used by _fast_folder_stats() for size counting.
    """
    for entry in _iter_tree_files(folder, should_cancel):
        try:
            yield entry.path, entry.stat().st_size
        except OSError:  # noqa: PERF203 - a bad entry must not abort the walk
            continue
    # (iter_file_stats yields size+mtime from one stat; this generator stays
    # for the callers that only need the size.)


def _fast_folder_stats(folder: str, on_progress=None, should_cancel=None) -> tuple[int, int]:
    """Walk a folder with os.scandir (cached stat), much faster than os.walk + getsize.
    
    This function calculates the total size and file count of a folder using
    the optimized iter_file_sizes() generator. It's the primary method for
    measuring folder sizes during scanning.
    
    Args:
        folder (str): Absolute path to the folder to measure.
        on_progress (callable, optional): Function called with file count every
                                          PROGRESS_STATS files (default: 500).
        should_cancel (callable, optional): Zero-argument function that returns
                                           True to stop traversal early.
                                           
    Returns:
        tuple[int, int]: (total_size_bytes, total_file_count)
        
    Notes:
        - Performance: Uses os.scandir() for cached stat information.
        - Progress reporting: Every PROGRESS_STATS files to avoid UI flooding.
        - Error handling: Silently ignores OSError on individual files.
    """
    total_size = 0
    total_files = 0
    for _path, size in iter_file_sizes(folder, should_cancel):
        total_size += size
        total_files += 1
        if on_progress and total_files % PROGRESS_STATS == 0:
            on_progress(total_files)
    return total_size, total_files


def _folder_size(folder: str) -> int:
    """Calculate the total size of a folder (scandir, cached stat).
    
    Convenience wrapper around _fast_folder_stats() that returns only the
    size component.
    
    Args:
        folder (str): Absolute path to the folder to measure.
        
    Returns:
        int: Total size in bytes of all files in the folder.
    """
    return _fast_folder_stats(folder)[0]


def _delete_path(path: str, to_recycle: bool = False) -> bool:
    """Delete a file or a whole folder tree.
    
    Returns True when the path is gone afterwards (rmtree runs with
    ignore_errors, so the existence check is the source of truth).
    
    Guarded by the delete safety layer: protected roots (user profile,
    Windows dir, drive root, ...) and folder targets under protected user
    folders are refused.
    
    Args:
        path (str): Absolute path to the file or folder to delete.
        to_recycle (bool, optional): When True the target is moved to the
            recycle bin (send2trash) instead of being deleted. A failed
            recycle leaves the path untouched (fail-safe).
            
    Returns:
        bool: True if the path was successfully deleted (or recycled),
              False otherwise.
        
    Notes:
        - Safety check: Calls is_safe_delete_target() before any deletion.
        - Folders: Uses shutil.rmtree() with ignore_errors=True.
        - Symlinks/junctions: Removed without following their targets.
        - Read-only files: Made writable before deletion attempt.
    """
    if not is_safe_delete_target(
            path, is_dir=os.path.isdir(path) or is_junction(path)):
        return False
    if to_recycle:
        return recycle_path(path)
    try:
        if os.path.isdir(path):
            if os.path.islink(path) or is_junction(path):
                _remove_link(path)
            else:
                shutil.rmtree(path, ignore_errors=True)
            return not os.path.exists(path)
        os.remove(path)
        return not os.path.exists(path)
    except OSError:
        return False


def recycle_path(path: str) -> bool:
    """Move `path` to the recycle bin (send2trash). Returns True when gone.
    
    The safety gate is NOT re-checked here by design: callers already
    passed it (_delete_path / _delete_measured), and moving to the bin is
    strictly more reversible than deleting. Failures (bin disabled,
    unsupported volume) leave the path untouched and return False.
    
    Args:
        path (str): Absolute path to move to the recycle bin.
        
    Returns:
        bool: True if the path is no longer at its original location.
    """
    if _send2trash is None:
        return False
    try:
        _send2trash(path)
    except OSError:
        return False
    except Exception:
        # send2trash raises OSError subclasses on Windows, but its
        # platform backends may surface other errors for exotic paths;
        # a failed recycle must never escalate to the worker thread.
        return False
    return not os.path.exists(path)


def _make_writable(path: str) -> None:
    """Clear the read-only attribute (Windows) so the file can be removed.
    
    Windows files with the read-only attribute cannot be deleted directly.
    This function removes the read-only flag by setting the file permissions
    to read+write.
    
    Args:
        path (str): Absolute path to the file.
        
    Notes:
        - Silently ignores OSError if the chmod fails (file may already be writable).
        - Called before retrying deletion after an access-denied error.
    """
    with contextlib.suppress(OSError):
        os.chmod(path, stat.S_IWRITE | stat.S_IREAD)


def _safe_rmdir(path: str, errors: list[DeleteError] | None = None) -> None:
    """Remove an empty directory, tolerating read-only attributes.
    
    Attempts to remove the directory. If it fails due to read-only attributes,
    makes the directory writable and retries. All errors are collected in the
    errors list if provided.
    
    Args:
        path (str): Absolute path to the directory to remove.
        errors (list[DeleteError] | None, optional): List to append DeleteError
                                                     objects to. If None, errors
                                                     are silently ignored.
                                                     
    Notes:
        - Only works on empty directories (use shutil.rmtree for non-empty).
        - Two-attempt strategy: First attempt may fail due to read-only flag.
        - Error collection: If errors list is provided, both attempts are logged.
    """
    try:
        os.rmdir(path)
    except OSError as e:
        if errors is not None:
            errors.append(_make_error(path, "rmdir", e))
        _make_writable(path)
        try:
            os.rmdir(path)
        except OSError as e2:
            if errors is not None:
                errors.append(_make_error(path, "rmdir", e2))


def _remove_link(path: str) -> None:
    """Remove a symlink or junction *link* without touching its target.
    
    shutil.rmtree silently leaves junctions in place on Windows
    (ignore_errors swallows the failure), so links are removed with
    os.rmdir/os.remove first; rmtree is only the last-resort fallback.
    
    Args:
        path (str): Absolute path to the symlink or junction to remove.
        
    Notes:
        - Junctions and directory symlinks: Removed with os.rmdir().
        - File symlinks: Removed with os.remove().
        - Fallback: If both fail, attempts shutil.rmtree() with ignore_errors.
        - Critical: Never follows the link to delete the target.
    """
    try:
        os.rmdir(path)   # junctions and directory symlinks
        return
    except OSError:
        pass
    try:
        os.remove(path)  # file symlinks
        return
    except OSError:
        pass
    shutil.rmtree(path, ignore_errors=True)


def humanize_duration(seconds: float) -> str:
    """Format a duration for status bars ("5 min", "2 h", "<1 min").

    Used for the cache-age indicator; kept in utils (next to
    format_size) so it stays importable without Qt.

    Args:
        seconds (float): Duration in seconds (negative values clamp to 0).

    Returns:
        str: Compact human-readable duration.
    """
    seconds = max(int(seconds), 0)
    if seconds < 60:
        return "<1 min"
    if seconds < 3600:
        return f"{seconds // 60} min"
    return f"{seconds // 3600} h"


def _recycle_measured(path: str, is_dir: bool) -> tuple[bool, int, list[DeleteError]]:
    """Measure `path` and move it whole to the recycle bin.

    Recycle mode measures BEFORE moving (the bin move is atomic per
    target, so no single-pass walk is possible). A failed move leaves
    the path untouched and reports one structured error; it is never
    retried with a destructive fallback.

    Args:
        path (str): Absolute path (already accepted by the safety gate).
        is_dir (bool): True when the target is a directory.

    Returns:
        tuple[bool, int, list[DeleteError]]: same contract as
            _delete_measured.
    """
    size = 0
    try:
        size = (_fast_folder_stats(path)[0] if is_dir
                else os.path.getsize(path))
    except OSError as e:
        # Unknown size must not block a recycle: proceed with 0.
        size = 0
        if not os.path.lexists(path):
            return False, 0, [_make_error(path, "stat", e)]
    if recycle_path(path):
        return True, size, []
    message = ("send2trash backend not available" if _send2trash is None
               else "move to recycle bin failed (target left untouched)")
    return False, size, [_make_error(path, "recycle", None,
                                     kind="recycle",
                                     message=message)]


def _delete_measured(path: str,
                     to_recycle: bool = False) -> tuple[bool, int, list[DeleteError]]:
    """Delete a file or a whole folder tree in ONE traversal, returning
    (gone, freed_bytes, errors).
    
    This is the core deletion function. It measures the size and deletes
    the target in a single pass, avoiding the old measure-then-rmtree
    pattern that scanned twice (doubling I/O on multi-GB temp/cache trees).
    
    Args:
        path (str): Absolute path to the file or folder to delete.
        to_recycle (bool, optional): Move to the recycle bin instead of
            deleting. The target is measured first and then moved whole
            (send2trash); the extra stat pass only applies in recycle
            mode, which is opt-in.
        
    Returns:
        tuple[bool, int, list[DeleteError]]: 
            - gone (bool): True if the path no longer exists after deletion.
            - freed_bytes (int): Total bytes freed by the deletion.
            - errors (list[DeleteError]): List of detailed error objects for
                                          any failures during deletion.
                                          
    Notes:
        - Single-pass optimization: Measures size from DirEntry stats while
          deleting, avoiding a separate measurement pass.
        - Forgiving semantics: Follows shutil.rmtree(ignore_errors=True)
          semantics: read-only files become writable, failures leave leftovers,
          and symlinks/junctions are removed without following their target.
        - Error collection: Every failure is kept in `errors` (path, operation,
          kind, code, message) instead of being swallowed, so the UI can
          report _what_ failed and why (P0-5).
        - Safety gate: A guarded target (protected root, drive root, or a
          folder under a protected user folder) is refused here, before any
          filesystem access (P0-2). The gate receives the caller's intent
          (is_dir) so a whole folder under Documents is refused while
          individual files there stay cleanable.
        - Junction handling: Symlinks/junctions are removed with _remove_link()
          without following their targets.
        - Read-only handling: Files are made writable with _make_writable()
          before retrying deletion after an access-denied error.
        - Recycle mode (to_recycle=True): a guarded target is still refused;
          an accepted target is measured and then moved whole to the bin.
          A failed recycle leaves the path untouched (fail-safe) and is
          reported as an error instead of being retried destructively.
    """
    is_dir = os.path.isdir(path) or is_junction(path)
    if not is_safe_delete_target(path, is_dir=is_dir):
        return False, 0, [_make_error(path, "safety", None,
                                      kind="safety",
                                      message="refused by delete safety policy")]
    if to_recycle:
        return _recycle_measured(path, is_dir)
    if not is_dir or os.path.islink(path) or is_junction(path):
        # Regular file or a top-level symlink/junction (never followed).
        size = 0
        errors: list[DeleteError] = []
        try:
            size = os.path.getsize(path)
        except OSError as e:
            size = 0
            errors.append(_make_error(path, "stat", e))
        try:
            if os.path.isdir(path):
                if os.path.islink(path) or is_junction(path):
                    _remove_link(path)
                else:
                    shutil.rmtree(path, ignore_errors=True)
            else:
                os.remove(path)
        except OSError as e:
            errors.append(_make_error(path, "remove", e))
            _make_writable(path)
            try:
                if os.path.isdir(path):
                    if os.path.islink(path) or is_junction(path):
                        _remove_link(path)
                    else:
                        shutil.rmtree(path, ignore_errors=True)
                else:
                    os.remove(path)
            except OSError as e2:
                errors.append(_make_error(path, "remove", e2))
        if not os.path.exists(path):
            return True, size, []
        # Freed bytes are credited only for what actually left the disk: a
        # target that survived (locked, access denied) freed nothing.
        return False, 0, errors or [DeleteError(
            path=path, operation="remove", kind="other",
            message="path still exists after deletion")]

    freed = 0
    errors = []
    stack = []
    try:
        stack.append((path, os.scandir(path)))
    except OSError as e:
        errors.append(_make_error(path, "scandir", e))
        return not os.path.exists(path), freed, errors

    def _remove_file(entry, op="remove") -> None:
        nonlocal freed
        if not os.path.lexists(entry.path):
            return
        size = None
        try:
            size = entry.stat().st_size
        except FileNotFoundError:
            return
        except OSError as e:
            errors.append(_make_error(entry.path, "stat", e))
        try:
            os.remove(entry.path)
        except FileNotFoundError:
            return
        except OSError as e:
            errors.append(_make_error(entry.path, op, e))
            _make_writable(entry.path)
            try:
                os.remove(entry.path)
            except OSError as e2:
                errors.append(_make_error(entry.path, op, e2))
                return
        # Credit the size only after the file is really gone (a locked file
        # used to be counted as freed space).
        if size:
            freed += size

    while stack:
        try:
            entry = next(stack[-1][1])
        except StopIteration:
            d, it = stack.pop()
            it.close()
            _safe_rmdir(d, errors)
            continue
        except OSError as e:
            d, it = stack.pop()
            it.close()
            errors.append(_make_error(d, "scandir", e))
            continue
        try:
            if entry.is_symlink() or _entry_is_junction(entry):
                # Symlink/junction INSIDE the tree: remove the link, never
                # its target. A directory symlink used to fall into
                # _remove_file (os.remove fails on it), so the link stayed
                # behind and the folder could not be removed.
                try:
                    _remove_link(entry.path)
                except OSError as e:
                    errors.append(_make_error(entry.path, "rmtree", e))
                continue
            if entry.is_dir(follow_symlinks=False):
                stack.append((entry.path, os.scandir(entry.path)))
            else:
                _remove_file(entry)
        except OSError as e:
            errors.append(_make_error(entry.path, "remove", e))
            continue
    # The root was already rmdir'd when its scandir iterator was exhausted
    # (the pop path calls _safe_rmdir on every directory, root included), so
    # calling it again here only duplicated the root's DeleteError records.
    return not os.path.exists(path), freed, errors


def _safe_size(path: str) -> int:
    """Size of a file or folder, 0 on any error (never raises).
    
    Convenience function that safely calculates the size of a path,
    returning 0 if any error occurs (e.g., path doesn't exist, permission denied).
    
    Args:
        path (str): Absolute path to the file or folder.
        
    Returns:
        int: Size in bytes, or 0 if the path doesn't exist or can't be read.
    """
    try:
        if os.path.isdir(path):
            return _folder_size(path)
        return os.path.getsize(path)
    except OSError:
        return 0


def redact_user_paths(text: str) -> str:
    """Mask the user home directory in free text destined for log files.

    Log hygiene requirement: ``audit.jsonl`` and ``limpiapro_error.log``
    live in %LOCALAPPDATA% and describe what the user cleaned. Writing
    absolute profiles paths (C:\\Users\\Ana\\...) would persist browsing
    activity and app usage in plaintext. Every log write funnels through
    this helper, replacing the home prefix with ``~``.

    Matching details:
        - Case-insensitive (Windows paths arrive in any casing).
        - Covers ``expanduser("~")``, %USERPROFILE%, %HOME% *values* and
          the literal ``%USERPROFILE%`` token when env expansion never
          happened upstream.
        - A trailing boundary (end of string or a path separator) is
          required, so "/home/z" does NOT mangle "/home/zoe".

    Args:
        text (str): Free text that may contain user paths (may be empty).

    Returns:
        str: Text with every recognized home prefix replaced by "~";
             unchanged input when there is nothing to mask.
    """
    if not text:
        return text
    try:
        home = os.path.expanduser("~")
    except Exception:
        home = ""
    needles: list[str] = []
    if home and home not in ("~", "/", ""):
        needles.append(home)
    for var in ("USERPROFILE", "HOME"):
        val = os.environ.get(var)
        if val and val not in ("~", "/", ""):
            needles.append(val)
    out = text
    for needle in needles:
        # (?=$|[\/]) — end-of-string or separator boundary so shorter
        # sibling homes sharing a prefix are left untouched.
        out = re.sub(re.escape(needle) + r"(?=$|[\\/])", "~", out,
                     flags=re.IGNORECASE)
    # Literal %USERPROFILE% reference (never expanded upstream).
    out = re.sub(r"%userprofile%(?=$|[\\/])", "~", out,
                 flags=re.IGNORECASE)
    # Lote F1 (S5): sibling profiles under the same users-root must not
    # leak either — an audit line mentioning another profile
    # (C:\Users\Ana while the session user is C:\Users\Ana2) used to be
    # written in plaintext. "<users-root>\<name>" prefixes become
    # "~<name>"; the current home is already masked above, so this pass
    # only touches OTHER profiles (plus Public/Default, which is fine).
    # Restricted to roots literally named Users/home so that exotic
    # layouts (home = /, /root, or a redirected folder) can never turn
    # this into a blanket mask of the whole filesystem.
    if home and home not in ("~", "/", ""):
        users_root = os.path.dirname(home)
        if os.path.basename(users_root).lower() in ("users", "home"):
            out = re.sub(
                re.escape(users_root) + r"[\\/]+([^\\/]+)", r"~\1", out,
                flags=re.IGNORECASE)
    return out


def _rotate_log_file(path: str, max_bytes: int, backups: int = 2) -> None:
    """Shift `path` -> path.1 -> ... -> path.<backups> once it reaches size.

    Keeps developer/user-facing logs bounded without pulling in the
    logging framework: when `path` is >= `max_bytes` bytes, generation
    N moves to N+1 (the oldest is overwritten) and the live file becomes
    generation 1.

    Thread model: callers writing concurrently MUST serialize around this
    helper plus the append (both AuditLogger and _errlog hold such a
    lock, Lote D4). Losing a rotation race to another
    process is harmless — os.replace fails, the line lands in the
    un-rotated file and the next writer retries.

    Args:
        path (str): Absolute path of the live log file.
        max_bytes (int): Size threshold in bytes that triggers rotation.
        backups (int, optional): Number of archived generations kept.
                                 Defaults to _LOG_BACKUPS (2). Minimum 1.

    Notes:
        - Never raises: any OSError (missing file, permission race) is
          swallowed; logging must not take down the operation being logged.
        - os.replace is atomic on Windows and POSIX, so readers parsing the
          JSONL never see half-written archives.
    """
    try:
        if not path or os.path.getsize(path) < max_bytes:
            return
        for i in range(max(1, backups) - 1, 0, -1):
            src = f"{path}.{i}"
            if os.path.exists(src):
                with contextlib.suppress(OSError):
                    os.replace(src, f"{path}.{i + 1}")
        with contextlib.suppress(OSError):
            os.replace(path, f"{path}.1")
    except OSError:
        pass


# Serialization for _errlog writes: rotation + append must be atomic
# against concurrent worker threads, or lines interleave/corrupt right
# when the error log matters most (Lote D4).
_ERRLOG_LOCK = threading.Lock()


def _errlog(msg: str, level: str = "error", component: str = "") -> None:
    """Append a JSONL record to the error log (the app has no console:
    failures must leave a trace). Developer-facing, English.
    
    Each line is a structured record: {"ts", "level", "component", "msg"}
    so failures can be queried by severity or source module. `level` is
    "error" by default for backwards compatibility with callers that only
    pass a message; `component` defaults to the calling module name.
    
    Args:
        msg (str): The error message to log.
        level (str, optional): Log level ("error", "warning", "info"). Defaults to "error".
        component (str, optional): Source component (module name). Defaults to
                                   the caller's module name (auto-detected).
                                   
    Notes:
        - Log location: %LOCALAPPDATA%/LimpiaPro/logs/limpiapro_error.log
        - Format: JSON Lines (one JSON object per line) for easy parsing.
        - Privacy: msg is passed through redact_user_paths() BEFORE the
          record is serialized (not after!) — JSON escaping turns path
          separators into \\\\ and would defeat substring masking.
        - Rotation: rotated at _ERRLOG_MAX_BYTES keeping _LOG_BACKUPS
          generations, so the log family can never exceed ~6 MB.
        - Error resilience: If logging itself fails, the error is silently
          ignored to prevent cascading failures.
        - Component detection: Uses sys._getframe(1) to auto-detect the caller's
          module name if not provided.
    """
    if not component:
        try:
            component = sys._getframe(1).f_globals.get("__name__", "?")
        except Exception:
            component = "?"
    record = json.dumps({
        "ts": time.strftime("%Y-%m-%d %H:%M:%S"),
        "level": level,
        "component": component,
        "msg": redact_user_paths(str(msg)),
    }, ensure_ascii=False)
    logfile = os.path.join(get_logs_dir(), "limpiapro_error.log")
    try:
        with _ERRLOG_LOCK:  # Lote D4: rotation+append serialized
            _rotate_log_file(logfile, _ERRLOG_MAX_BYTES, _LOG_BACKUPS)
            with open(logfile, "a", encoding="utf-8") as f:
                f.write(record + "\n")
    except Exception:
        pass  # nosec B110 - error logging must never itself fail


def _oem_cp() -> str:
    """Get the OEM code page (cp850...) for Windows console tools.
    
    Windows console tools (schtasks, tasklist, etc.) emit output in the OEM
    code page, not UTF-8. This function retrieves the current OEM code page
    to properly decode their output and fix mojibake of accented characters.
    
    Returns:
        str: The OEM code page as a string (e.g., "850", "437"). Defaults to "850".
        
    Notes:
        - Used by run_system_cmd() to decode stdout/stderr correctly.
        - Defaults to cp850 (Western European) if the API call fails.
    """
    try:
        cp = ctypes.windll.kernel32.GetOEMCP()
        return str(int(cp) or 850)
    except Exception:
        return "850"


def system32_exe(name: str) -> str:
    """Absolute path of a Windows system tool under System32.

    Running a bare tool name ("tasklist", "pnputil.exe", ...) lets Windows
    resolve the executable through the application directory and the current
    directory BEFORE System32: a planted exe next to LimpiaPro.exe (or in the
    working directory) would be launched with the app's administrator token.
    Passing the absolute System32 path closes that search-order hijack.

    Args:
        name: Tool file name (e.g. "pnputil.exe"), or any path that already
            carries a separator (returned unchanged).

    Returns:
        str: `<SystemRoot>\\System32\\<name>`, the value from
        GetSystemDirectoryW when %SystemRoot% is absent, or `name` unchanged
        when neither is available (last resort).
    """
    if not name or os.sep in name or "/" in name:
        return name
    sysdir = ""
    root = os.environ.get("SystemRoot") or os.environ.get("WINDIR")  # noqa: SIM112 - Windows name
    if root:
        sysdir = os.path.join(root, "System32")
    else:
        try:
            buf = ctypes.create_unicode_buffer(260)
            if ctypes.windll.kernel32.GetSystemDirectoryW(buf, len(buf)):
                sysdir = buf.value
        except Exception:  # nosec B110 - best-effort API probe
            sysdir = ""
    return os.path.join(sysdir, name) if sysdir else name


def run_system_cmd(args: list[str], timeout: int = 60) -> subprocess.CompletedProcess:
    """Run a Windows console command without a window, capturing stdout/stderr.
    
    Executes a command with proper encoding handling for Windows console tools.
    The output is decoded using the OEM code page to fix mojibake of accented
    characters in tasks and processes (those tools write to the pipe in the
    OEM code page, not UTF-8).
    
    Args:
        args (list[str]): Command and arguments as a list (no shell=True for security).
        timeout (int, optional): Maximum execution time in seconds. Defaults to 60.
        
    Returns:
        subprocess.CompletedProcess: Object with .returncode, .stdout, .stderr.
        
    Notes:
        - Security: Uses args list instead of shell=True to prevent command injection.
        - Encoding: Decodes stdout/stderr with the OEM code page (cp850, etc.).
        - Window: Uses CREATE_NO_WINDOW flag to hide the console window.
        - Error handling: errors="replace" for invalid characters in output.
        - Timeout: Raises subprocess.TimeoutExpired if the command exceeds timeout.
        
    Example:
        >>> result = run_system_cmd(["tasklist", "/FI", "IMAGENAME eq python.exe"])
        >>> print(result.stdout)
    """
    return subprocess.run(  # nosec B603 - caller supplies arg list, no shell
        # args[0] is resolved to System32: a bare tool name would search the
        # app dir and the cwd first (planted-exe hijack).
        [system32_exe(args[0]), *args[1:]] if args else args,
        capture_output=True, text=True,
        encoding=f"cp{_oem_cp()}", errors="replace",
        timeout=timeout, creationflags=subprocess.CREATE_NO_WINDOW)
