"""Search across files panel — grep-like project-wide text search."""

import os
import re
from io import StringIO
from pathlib import Path

from PyQt6.QtCore import Qt, QObject, QThread, pyqtSignal
from PyQt6.QtWidgets import (
    QCheckBox,
    QDockWidget,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from meadowpy.core.file_manager import FileManager, TEXT_SNIFF_BYTES
from meadowpy.core.qt_threads import stop_qthread
from meadowpy.ui.item_delegates import NoFocusDelegate
from meadowpy.ui.panel_title_bar import (
    configure_panel_title_bar,
    configure_panel_title_label,
)


# ── Directories and extensions to skip ──────────────────────────────────
_SKIP_DIRS = {
    "__pycache__", ".git", ".venv", ".idea", ".vs", ".vscode",
    "node_modules", ".mypy_cache", ".pytest_cache", ".eggs",
    ".tox", "venv", "env", ".env",
}
_SKIP_SUFFIXES = {
    ".pyc", ".pyo", ".exe", ".dll", ".so", ".dylib", ".bin",
    ".png", ".jpg", ".jpeg", ".gif", ".ico", ".bmp", ".svg",
    ".zip", ".tar", ".gz", ".whl", ".egg",
}
_MAX_FILE_SIZE = 2 * 1024 * 1024  # 2 MB — skip huge files


# ── Background search worker ───────────────────────────────────────────

class SearchResult:
    """A single match in a file."""
    __slots__ = ("file_path", "line_num", "column", "line_text")

    def __init__(self, file_path: str, line_num: int, column: int, line_text: str):
        self.file_path = file_path
        self.line_num = line_num
        self.column = column
        self.line_text = line_text


class SearchWorker(QObject):
    """Scans project files in a background thread."""

    match_found = pyqtSignal(object)   # SearchResult
    finished = pyqtSignal(int)         # total match count

    def __init__(
        self,
        root_path: str,
        pattern: str,
        case_sensitive: bool,
        use_regex: bool,
    ):
        super().__init__()
        self._root = root_path
        self._pattern = pattern
        self._case_sensitive = case_sensitive
        self._use_regex = use_regex
        self._cancelled = False
        self._large_files_skipped = 0

    @property
    def large_files_skipped(self) -> int:
        return self._large_files_skipped

    def cancel(self) -> None:
        self._cancelled = True

    def run(self) -> None:
        count = 0
        self._large_files_skipped = 0
        try:
            regex = self._compile_pattern()
            if regex is None:
                self.finished.emit(0)
                return

            for dirpath, dirnames, filenames in os.walk(self._root):
                if self._cancelled:
                    break
                # Prune hidden/build directories in-place
                dirnames[:] = [
                    d for d in dirnames
                    if os.path.normcase(d) not in _SKIP_DIRS and not d.startswith(".")
                ]
                for fname in filenames:
                    if self._cancelled:
                        break
                    fpath = os.path.join(dirpath, fname)
                    suffix = Path(fname).suffix.lower()
                    if suffix in _SKIP_SUFFIXES:
                        continue
                    try:
                        if os.path.getsize(fpath) > _MAX_FILE_SIZE:
                            self._large_files_skipped += 1
                            continue
                        with open(fpath, "rb") as f:
                            data = f.read()
                        if FileManager._looks_binary(data[:TEXT_SNIFF_BYTES]):
                            continue
                        text = FileManager.decode_text(data, fname)
                        for line_num, line in enumerate(StringIO(text), start=1):
                            if self._cancelled:
                                break
                            line_text = line.removesuffix("\n")
                            m = regex.search(line_text)
                            if m:
                                count += 1
                                self.match_found.emit(
                                    SearchResult(
                                        fpath, line_num, m.start(),
                                        line_text,
                                    )
                                )
                    except (OSError, UnicodeDecodeError):
                        continue
        except Exception:
            pass
        self.finished.emit(count)

    def _compile_pattern(self) -> re.Pattern | None:
        flags = 0 if self._case_sensitive else re.IGNORECASE
        try:
            if self._use_regex:
                return re.compile(self._pattern, flags)
            return re.compile(re.escape(self._pattern), flags)
        except re.error:
            return None


# ── Search panel widget ─────────────────────────────────────────────────

class SearchPanel(QDockWidget):
    """Bottom dock panel for project-wide text search.

    Emits *navigate_to_file(str, int)* when the user clicks a result.
    """

    navigate_to_file = pyqtSignal(str, int)  # (file_path, 1-based line)

    def __init__(self, parent=None):
        super().__init__("Search", parent)
        self.setObjectName("SearchPanel")
        self.setAllowedAreas(
            Qt.DockWidgetArea.BottomDockWidgetArea
            | Qt.DockWidgetArea.LeftDockWidgetArea
            | Qt.DockWidgetArea.RightDockWidgetArea
        )

        self._thread: QThread | None = None
        self._worker: SearchWorker | None = None
        self._root_path: str | None = None
        self._file_items: dict[str, QTreeWidgetItem] = {}
        self._old_threads: list[QThread] = []
        self._old_workers: list[SearchWorker] = []
        self._large_files_skipped = 0
        self._confirmed_broad_roots: set[str] = set()

        self._setup_ui()
        self._update_scope_label()

    def _setup_ui(self) -> None:
        # -- custom dock title bar -------------------------------------
        # Mirrors File Explorer / Output / AI Chat: a QFrame title bar
        # installed as the dock's title widget, with rounded top corners
        # and border-top/left/right. Content lives in a QFrame container
        # below with matching bottom styling.
        title_bar = QFrame()
        title_bar.setObjectName("searchTitleBar")
        title_bar.setFrameShape(QFrame.Shape.NoFrame)
        title_layout = QHBoxLayout(title_bar)
        configure_panel_title_bar(title_bar, title_layout)

        title_label = QLabel("Search")
        title_label.setObjectName("searchTitleLabel")
        configure_panel_title_label(title_label)
        title_layout.addWidget(title_label, 0, Qt.AlignmentFlag.AlignVCenter)
        title_layout.addStretch()

        self.setTitleBarWidget(title_bar)
        self._title_bar = title_bar

        # -- main container (rounded bottom corners, border l/r/bottom) -
        container = QFrame()
        container.setObjectName("searchContainer")
        container.setFrameShape(QFrame.Shape.NoFrame)
        layout = QVBoxLayout(container)
        # Bottom padding so the tree's square corners don't cover the
        # container's rounded bottom corners.
        layout.setContentsMargins(4, 0, 4, 6)
        layout.setSpacing(4)

        # Top padding for the controls row (the outer layout has 0 top).
        controls_top_spacer = QWidget()
        controls_top_spacer.setFixedHeight(4)
        layout.addWidget(controls_top_spacer)

        # -- Search controls row --
        # Styled to mirror the Output panel's input row: matching
        # fixed heights, rounded corners, accent-colored action button.
        controls = QHBoxLayout()
        controls_inset = 4
        controls.setContentsMargins(controls_inset, 0, controls_inset, 0)
        controls.setSpacing(6)
        controls.setAlignment(Qt.AlignmentFlag.AlignVCenter)

        self._search_input = QLineEdit()
        self._search_input.setObjectName("searchInput")
        self._search_input.setPlaceholderText("Search in files…")
        self._search_input.setToolTip("Type text to search across all files in the open folder")
        self._search_input.setClearButtonEnabled(True)
        self._search_input.setFixedHeight(28)
        self._search_input.returnPressed.connect(self._start_search)
        self._search_input.textChanged.connect(self._on_search_text_changed)
        controls.addWidget(self._search_input, 1)

        self._case_cb = QCheckBox("Aa")
        self._case_cb.setToolTip("Match Case")
        self._case_cb.setFixedHeight(28)
        controls.addWidget(self._case_cb, 0, Qt.AlignmentFlag.AlignVCenter)

        self._regex_cb = QCheckBox(".*")
        self._regex_cb.setToolTip("Use Regular Expression")
        self._regex_cb.setFixedHeight(28)
        controls.addWidget(self._regex_cb, 0, Qt.AlignmentFlag.AlignVCenter)

        self._search_btn = QPushButton("Search")
        self._search_btn.setObjectName("searchRunBtn")
        self._search_btn.setToolTip("Search all files in the open folder (Enter)")
        self._search_btn.setFixedHeight(28)
        self._search_btn.clicked.connect(self._start_search)
        controls.addWidget(self._search_btn)

        layout.addLayout(controls)

        # -- Scope + status labels --
        self._scope_label = QLabel("")
        self._scope_label.setObjectName("searchScopeLabel")
        self._scope_label.setContentsMargins(controls_inset, 0, 0, 0)
        layout.addWidget(self._scope_label)

        self._status_label = QLabel("")
        self._status_label.setObjectName("searchStatusLabel")
        self._status_label.setContentsMargins(controls_inset, 0, 0, 0)
        layout.addWidget(self._status_label)

        # -- Results tree --
        self._tree = QTreeWidget()
        self._tree.setObjectName("searchResultsTree")
        self._tree.setHeaderHidden(True)
        self._tree.setIndentation(16)
        self._tree.setRootIsDecorated(True)
        self._tree.setItemDelegate(NoFocusDelegate(self._tree))
        self._tree.itemDoubleClicked.connect(self._on_item_double_clicked)
        layout.addWidget(self._tree, 1)

        self.setWidget(container)

    # ── Public API ──────────────────────────────────────────────────────

    def set_root_path(self, path: str) -> None:
        previous_root = (
            self._normalized_root_key(self._root_path)
            if self._root_path
            else None
        )
        next_root = self._normalized_root_key(path) if path else None
        if previous_root != next_root:
            self._reset_search_state()
        self._root_path = path
        self._update_scope_label()

    def focus_search(self) -> None:
        """Show, raise, and focus the search input."""
        self._update_scope_label()
        self.show()
        self.raise_()
        self._search_input.setFocus()
        self._search_input.selectAll()

    # ── Search lifecycle ────────────────────────────────────────────────

    def _start_search(self) -> None:
        query = self._search_input.text()
        if not query:
            self._on_search_text_changed(query)
            return
        if not self._root_path:
            self._update_scope_label()
            self._status_label.setText("Open a folder to search files.")
            self._status_label.setToolTip("")
            return
        if self._regex_cb.isChecked():
            flags = 0 if self._case_cb.isChecked() else re.IGNORECASE
            try:
                re.compile(query, flags)
            except re.error as exc:
                message = f"Invalid regular expression: {exc}"
                self._reset_search_state()
                self._status_label.setText(message)
                self._status_label.setToolTip(message)
                self._search_input.setFocus()
                return
        self._status_label.setToolTip("")
        if self._is_broad_search_root(self._root_path):
            root_key = self._normalized_root_key(self._root_path)
            if root_key not in self._confirmed_broad_roots:
                if not self._confirm_broad_search_root(self._root_path):
                    self._status_label.setText("Search cancelled.")
                    return
                self._confirmed_broad_roots.add(root_key)

        # Cancel any running search
        self._cancel_search()

        # Clear previous results
        self._clear_search_results()
        self._status_label.setText("Searching…")
        self._search_btn.setEnabled(False)

        self._thread = QThread()
        self._worker = SearchWorker(
            self._root_path,
            query,
            self._case_cb.isChecked(),
            self._regex_cb.isChecked(),
        )
        self._worker.moveToThread(self._thread)
        self._thread.started.connect(self._worker.run)
        self._worker.match_found.connect(self._on_match_found)
        self._worker.finished.connect(self._on_search_finished)
        self._worker.finished.connect(self._thread.quit)
        # Clean up references only after the thread has actually stopped
        self._thread.finished.connect(
            lambda t=self._thread, w=self._worker: self._on_thread_finished(t, w)
        )
        self._thread.start()

    def _clear_search_results(self) -> None:
        """Clear displayed matches and their aggregate bookkeeping."""
        self._tree.clear()
        self._file_items.clear()
        self._large_files_skipped = 0

    def _reset_search_state(self) -> None:
        """Cancel active work and clear results from the current scope."""
        self._cancel_search()
        self._clear_search_results()
        self._status_label.clear()
        self._status_label.setToolTip("")
        self._search_btn.setEnabled(True)

    def _on_search_text_changed(self, text: str) -> None:
        """Reset stale search state when the query is cleared."""
        if text:
            return
        self._reset_search_state()

    def stop(self) -> None:
        """Shut down all threads cleanly (call during app close)."""
        self._cancel_search()
        for thread in list(self._old_threads):
            stop_qthread(thread, graceful_timeout_ms=5_000)
        self._old_threads.clear()
        self._old_workers.clear()

    def _cancel_search(self) -> None:
        old_worker = self._worker
        if self._worker:
            self._worker.cancel()
            # Disconnect signals so stale results don't arrive
            try:
                self._worker.match_found.disconnect(self._on_match_found)
                self._worker.finished.disconnect(self._on_search_finished)
            except TypeError:
                pass
        if self._thread and self._thread.isRunning():
            old_thread = self._thread
            old_thread.quit()
            # Keep a reference so it isn't GC'd while still running
            self._old_threads.append(old_thread)
            if old_worker is not None:
                self._old_workers.append(old_worker)
        self._thread = None
        self._worker = None

    def _cleanup_thread(
        self, thread: QThread, worker: SearchWorker | None = None
    ) -> None:
        try:
            self._old_threads.remove(thread)
        except ValueError:
            pass
        if worker is not None:
            try:
                self._old_workers.remove(worker)
            except ValueError:
                pass

    # ── Slots ───────────────────────────────────────────────────────────

    def _on_match_found(self, result: SearchResult) -> None:
        """Add a single result to the tree (called from worker thread via signal)."""
        # Get or create the file-level parent item
        file_item = self._file_items.get(result.file_path)
        if file_item is None:
            # Show path relative to project root
            try:
                display = str(Path(result.file_path).relative_to(self._root_path))
            except ValueError:
                display = result.file_path
            file_item = QTreeWidgetItem(self._tree, [display])
            file_item.setData(0, Qt.ItemDataRole.UserRole, result.file_path)
            font = file_item.font(0)
            font.setBold(True)
            file_item.setFont(0, font)
            file_item.setExpanded(True)
            self._file_items[result.file_path] = file_item

        # Add the line-level child item
        preview = result.line_text.strip()
        preview_limit = 200
        if len(preview) > preview_limit:
            leading = len(result.line_text) - len(result.line_text.lstrip())
            column = result.column - leading
            start = min(max(0, column - preview_limit // 2),
                        len(preview) - preview_limit)
            end = start + preview_limit
            left = "…" if start else ""
            right = "…" if end < len(preview) else ""
            preview = left + preview[start:end] + right
        child_text = f"  {result.line_num}: {preview}"
        child = QTreeWidgetItem(file_item, [child_text])
        child.setData(0, Qt.ItemDataRole.UserRole, result.file_path)
        child.setData(0, Qt.ItemDataRole.UserRole + 1, result.line_num)

        # Update file item count
        count = file_item.childCount()
        try:
            display = str(Path(result.file_path).relative_to(self._root_path))
        except ValueError:
            display = result.file_path
        file_item.setText(0, f"{display}  ({count})")

    def _on_search_finished(self, total: int) -> None:
        file_count = len(self._file_items)
        self._large_files_skipped = getattr(
            self._worker,
            "large_files_skipped",
            self._large_files_skipped,
        )
        skipped_text = self._large_files_skipped_text()
        if total == 0:
            self._status_label.setText(f"No results found.{skipped_text}")
        else:
            self._status_label.setText(
                f"{total} result{'s' if total != 1 else ''} "
                f"in {file_count} file{'s' if file_count != 1 else ''}"
                f"{skipped_text}"
            )
        self._search_btn.setEnabled(True)

    def _large_files_skipped_text(self) -> str:
        if self._large_files_skipped <= 0:
            return ""
        suffix = "file" if self._large_files_skipped == 1 else "files"
        return f" {self._large_files_skipped} large {suffix} skipped."

    def _update_scope_label(self) -> None:
        if not hasattr(self, "_scope_label"):
            return
        if not self._root_path:
            text = "Open a folder to search files."
            self._scope_label.setText(text)
            self._scope_label.setToolTip(text)
            return
        path = Path(self._root_path)
        label = self._scope_display_name(path)
        text = f"Searching in: {label}"
        self._scope_label.setText(text)
        self._scope_label.setToolTip(str(path))

    @staticmethod
    def _scope_display_name(path: Path) -> str:
        parts = [part for part in path.parts if part != path.anchor]
        if len(parts) >= 2:
            return str(Path(*parts[-2:]))
        return path.name or str(path)

    def _confirm_broad_search_root(self, root_path: str) -> bool:
        path = Path(root_path)
        reply = QMessageBox.question(
            self,
            "Search Broad Folder?",
            "This folder may contain a large number of files:\n\n"
            f"{path}\n\n"
            "Searching it could take a while. Continue?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        return reply == QMessageBox.StandardButton.Yes

    @classmethod
    def _is_broad_search_root(cls, root_path: str) -> bool:
        root = cls._resolved_path(root_path)
        if root is None:
            return False
        if root.parent == root:
            return True
        anchor = Path(root.anchor)
        if root == anchor:
            return True
        return root in cls._broad_search_roots()

    @staticmethod
    def _normalized_root_key(root_path: str) -> str:
        root = SearchPanel._resolved_path(root_path)
        return str(root or Path(root_path))

    @staticmethod
    def _resolved_path(path: str | Path) -> Path | None:
        try:
            return Path(path).expanduser().resolve()
        except OSError:
            return None

    @classmethod
    def _broad_search_roots(cls) -> set[Path]:
        roots: set[Path] = set()
        home = cls._resolved_path(Path.home())
        if home is not None:
            roots.add(home)
            for name in ("Desktop", "Documents", "Downloads"):
                child = cls._resolved_path(home / name)
                if child is not None:
                    roots.add(child)

        for env_name in ("OneDrive", "OneDriveCommercial", "OneDriveConsumer"):
            env_value = os.environ.get(env_name)
            if env_value:
                env_root = cls._resolved_path(env_value)
                if env_root is not None:
                    roots.add(env_root)
        return roots

    def _on_thread_finished(
        self, thread: QThread | None = None, worker: SearchWorker | None = None
    ) -> None:
        """Safe to drop references now — the thread has actually stopped."""
        if thread is not None and thread is not self._thread:
            self._cleanup_thread(thread, worker)
            return
        self._thread = None
        self._worker = None

    def _on_item_double_clicked(self, item: QTreeWidgetItem, column: int) -> None:
        file_path = item.data(0, Qt.ItemDataRole.UserRole)
        line_num = item.data(0, Qt.ItemDataRole.UserRole + 1)
        if file_path and line_num is not None:
            self.navigate_to_file.emit(file_path, line_num)
