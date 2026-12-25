"""VS Code-style floating find/replace bar."""

from PyQt6.QtCore import QEvent, QPoint, QSignalBlocker, Qt
from PyQt6.QtWidgets import (
    QFrame, QGridLayout, QHBoxLayout, QVBoxLayout, QLineEdit,
    QPushButton, QLabel, QWidget,
)

from meadowpy.editor.code_editor import CodeEditor


class FindReplaceBar(QFrame):
    """VS Code-style floating find/replace bar."""

    MAX_WIDTH = 620
    EDGE_MARGIN = 15
    COMPACT_WIDTH = 520

    def __init__(self, main_window):
        super().__init__(main_window)
        self._window = main_window
        self._replace_visible = False
        self._compact_layout = False
        self._layout_initialized = False
        self._active_match_editor: CodeEditor | None = None
        self._active_match_selection: tuple[int, int, int, int] | None = None
        self._active_match_text: str | None = None
        self._central_widget = main_window.centralWidget()
        self._setup_ui()
        if self._central_widget is not None:
            self._central_widget.installEventFilter(self)
        tab_changed = getattr(
            getattr(main_window, "_tab_manager", None),
            "tab_changed",
            None,
        )
        if tab_changed is not None:
            tab_changed.connect(self._on_editor_changed)
        self.hide()

    def _setup_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 8, 12, 8)
        layout.setSpacing(8)

        # --- Find row ---
        self._find_layout = QGridLayout()
        self._find_layout.setContentsMargins(0, 0, 0, 0)
        self._find_layout.setHorizontalSpacing(6)
        self._find_layout.setVerticalSpacing(6)

        self._find_input = QLineEdit()
        self._find_input.setPlaceholderText("Find")
        self._find_input.setClearButtonEnabled(True)
        self._find_input.setMinimumWidth(80)
        self._find_input.setMinimumHeight(30)
        self._find_input.textChanged.connect(self._on_find_text_changed)
        self._find_input.returnPressed.connect(self.find_next)
        self._find_input.installEventFilter(self)

        self._case_btn = self._make_toggle("Aa", "Match Case")
        self._word_btn = self._make_toggle("W", "Match Whole Word")
        self._regex_btn = self._make_toggle(".*", "Use Regular Expression")
        for toggle in (self._case_btn, self._word_btn, self._regex_btn):
            toggle.toggled.connect(self._on_match_option_toggled)

        self._match_label = QLabel("")
        self._match_label.setMinimumWidth(40)
        self._match_label.setMaximumWidth(75)
        self._match_label.setAlignment(Qt.AlignmentFlag.AlignCenter)

        self._prev_btn = self._make_nav_btn("\u25B2", "Previous Match (Shift+Enter)")
        self._prev_btn.clicked.connect(self.find_previous)

        self._next_btn = self._make_nav_btn("\u25BC", "Next Match (Enter)")
        self._next_btn.clicked.connect(self.find_next)

        self._close_btn = self._make_nav_btn("\u2715", "Close (Escape)")
        self._close_btn.clicked.connect(self.hide_bar)

        self._find_widgets = (
            self._find_input,
            self._case_btn,
            self._word_btn,
            self._regex_btn,
            self._match_label,
            self._prev_btn,
            self._next_btn,
            self._close_btn,
        )
        self._apply_find_layout(compact=False)
        layout.addLayout(self._find_layout)

        # --- Replace row (hidden by default) ---
        self._replace_row = QWidget()
        replace_layout = QHBoxLayout(self._replace_row)
        replace_layout.setContentsMargins(0, 0, 0, 0)
        replace_layout.setSpacing(6)

        self._replace_input = QLineEdit()
        self._replace_input.setPlaceholderText("Replace")
        self._replace_input.setToolTip("Type the replacement text here")
        self._replace_input.setClearButtonEnabled(True)
        self._replace_input.setMinimumHeight(30)

        self._replace_btn = QPushButton("Replace")
        self._replace_btn.setToolTip("Replace the current match")
        self._replace_btn.setMinimumHeight(30)
        self._replace_btn.setEnabled(False)
        self._replace_btn.clicked.connect(self.replace_current)

        self._replace_all_btn = QPushButton("Replace All")
        self._replace_all_btn.setToolTip("Replace every match in the file at once")
        self._replace_all_btn.setMinimumHeight(30)
        self._replace_all_btn.clicked.connect(self.replace_all)

        replace_layout.addWidget(self._replace_input, 1)
        replace_layout.addWidget(self._replace_btn)
        replace_layout.addWidget(self._replace_all_btn)

        self._replace_row.hide()
        layout.addWidget(self._replace_row)

        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setAutoFillBackground(True)
        self.setObjectName("FindReplaceBar")

    def _make_toggle(self, text: str, tooltip: str) -> QPushButton:
        btn = QPushButton(text)
        btn.setCheckable(True)
        btn.setToolTip(tooltip)
        btn.setFixedSize(32, 30)
        btn.setObjectName("findToggleBtn")
        return btn

    def _make_nav_btn(self, text: str, tooltip: str) -> QPushButton:
        btn = QPushButton(text)
        btn.setToolTip(tooltip)
        btn.setFixedSize(32, 30)
        return btn

    def toggle_find(self) -> None:
        """Show find bar (hide replace row). Focus the find input."""
        self._replace_row.hide()
        self._replace_visible = False
        self._show_and_focus()

    def toggle_replace(self) -> None:
        """Show find + replace bar. Focus the find input."""
        self._replace_row.show()
        self._replace_visible = True
        self._show_and_focus()

    def hide_bar(self) -> None:
        """Hide the bar and return focus to the editor."""
        self.hide()
        editor = self._window._tab_manager.current_editor()
        if editor:
            editor.setFocus()

    def find_next(
        self,
        *,
        include_current: bool = False,
        start: tuple[int, int] = (-1, -1),
    ) -> None:
        """Find forward, optionally reconsidering the active match."""
        editor = self._get_editor()
        if not editor:
            self._clear_active_match()
            return
        text = self._find_input.text()
        if not text:
            self._clear_active_match()
            return

        line, index = start
        if include_current and self._selection_is_active_match(editor):
            line, index, _, _ = editor.getSelection()

        found = editor.findFirst(
            text,
            self._regex_btn.isChecked(),
            self._case_btn.isChecked(),
            self._word_btn.isChecked(),
            True,   # wrap around
            True,   # forward
            line, index,
        )
        if not found:
            self._clear_active_match()
            self._match_label.setText("No results")
        else:
            self._remember_active_match(editor)
            self._match_label.setText("")

    def find_previous(self) -> None:
        """Find the previous occurrence."""
        editor = self._get_editor()
        if not editor:
            self._clear_active_match()
            return
        text = self._find_input.text()
        if not text:
            self._clear_active_match()
            return

        line, index = -1, -1  # Start at the caret by default.
        if self._selection_is_active_match(editor):
            # The caret sits at the end of the match and would find it again.
            line, index, _, _ = editor.getSelection()

        found = editor.findFirst(
            text,
            self._regex_btn.isChecked(),
            self._case_btn.isChecked(),
            self._word_btn.isChecked(),
            True,   # wrap around
            False,  # backward
            line, index,
        )
        if not found:
            self._clear_active_match()
            self._match_label.setText("No results")
        else:
            self._remember_active_match(editor)
            self._match_label.setText("")

    def replace_current(self) -> None:
        """Replace the current match and find the next one."""
        editor = self._get_editor()
        if not self._selection_is_active_match(editor):
            self._clear_active_match()
            return
        replacement = self._replace_input.text()
        self._clear_active_match()
        editor.replace(replacement)
        self.find_next()

    def replace_all(self) -> None:
        """Replace all occurrences."""
        editor = self._get_editor()
        if not editor:
            self._clear_active_match()
            return
        text = self._find_input.text()
        replacement = self._replace_input.text()
        if not text:
            self._clear_active_match()
            return

        self._clear_active_match()
        count = 0
        found = editor.findFirst(
            text, self._regex_btn.isChecked(), self._case_btn.isChecked(),
            self._word_btn.isChecked(), False, True, 0, 0,
        )
        editor.beginUndoAction()
        try:
            while found:
                empty_match = not editor.hasSelectedText()
                editor.replace(replacement)
                count += 1
                if empty_match:
                    # Skip one original character after an empty match so the
                    # replacement cannot repeatedly match the same boundary.
                    position = editor.SendScintilla(editor.SCI_GETCURRENTPOS)
                    if position >= editor.SendScintilla(editor.SCI_GETLENGTH):
                        break
                    position = editor.SendScintilla(
                        editor.SCI_POSITIONAFTER, position
                    )
                    line, index = editor.lineIndexFromPosition(position)
                    found = editor.findFirst(
                        text, self._regex_btn.isChecked(),
                        self._case_btn.isChecked(), self._word_btn.isChecked(),
                        False, True, line, index,
                    )
                else:
                    found = editor.findNext()
        finally:
            editor.endUndoAction()

        self._match_label.setText(f"{count} replaced")

    def _show_and_focus(self) -> None:
        # Pre-fill with selected text from editor
        editor = self._get_editor()
        if editor and editor.hasSelectedText():
            selected = editor.selectedText()
            if "\n" not in selected:
                start = editor.getSelection()[:2]
                with QSignalBlocker(self._find_input):
                    self._find_input.setText(selected)
                self.find_next(start=start)

        self._reposition()
        self.show()
        self._find_input.setFocus()
        self._find_input.selectAll()

    def _reposition(self) -> None:
        """Position the bar at the top-right of the central widget."""
        parent = self._window.centralWidget()
        if parent:
            available_width = max(1, parent.width() - 2 * self.EDGE_MARGIN)
            bar_width = min(self.MAX_WIDTH, available_width)
            self._apply_find_layout(bar_width < self.COMPACT_WIDTH)
            self.setFixedWidth(bar_width)
            self.adjustSize()
            origin = parent.mapTo(self._window, QPoint(0, 0))
            x = origin.x() + parent.width() - bar_width - self.EDGE_MARGIN
            self.move(x, origin.y() + 5)
            self.raise_()

    def _apply_find_layout(self, compact: bool) -> None:
        """Use a second controls row when horizontal space is limited."""
        if self._layout_initialized and self._compact_layout == compact:
            return
        if hasattr(self, "_find_widgets"):
            for widget in self._find_widgets:
                self._find_layout.removeWidget(widget)
        for column in range(8):
            self._find_layout.setColumnStretch(column, 0)

        if compact:
            self._find_layout.addWidget(self._find_input, 0, 0, 1, 7)
            self._find_layout.addWidget(self._close_btn, 0, 7)
            self._find_layout.addWidget(self._case_btn, 1, 0)
            self._find_layout.addWidget(self._word_btn, 1, 1)
            self._find_layout.addWidget(self._regex_btn, 1, 2)
            self._find_layout.addWidget(self._match_label, 1, 3, 1, 3)
            self._find_layout.addWidget(self._prev_btn, 1, 6)
            self._find_layout.addWidget(self._next_btn, 1, 7)
            self._find_layout.setColumnStretch(3, 1)
        else:
            for column, widget in enumerate(self._find_widgets):
                self._find_layout.addWidget(widget, 0, column)
            self._find_layout.setColumnStretch(0, 1)
        self._compact_layout = compact
        self._layout_initialized = True

    def eventFilter(self, watched, event) -> bool:
        if (
            watched is self._find_input
            and event.type() == QEvent.Type.KeyPress
            and event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter)
            and (
                event.modifiers() & ~Qt.KeyboardModifier.KeypadModifier
            ) == Qt.KeyboardModifier.ShiftModifier
        ):
            # Handle this before QLineEdit emits returnPressed for next match.
            self.find_previous()
            return True
        if (
            watched is self._central_widget
            and event.type() in {QEvent.Type.Resize, QEvent.Type.Move}
            and self.isVisible()
        ):
            self._reposition()
        return super().eventFilter(watched, event)

    def _on_find_text_changed(self, text: str) -> None:
        """Incremental search as the user types."""
        if text:
            self.find_next(include_current=True)
        else:
            self._clear_active_match()
            self._match_label.setText("")

    def _on_match_option_toggled(self, _checked: bool) -> None:
        """Refresh the current search after a match option changes."""
        self.find_next(include_current=True)

    def _get_editor(self) -> CodeEditor | None:
        return self._window._tab_manager.current_editor()

    def _remember_active_match(self, editor: CodeEditor) -> None:
        """Track the exact selection created by a successful search."""
        self._clear_active_match()
        if not editor.hasSelectedText():
            return
        try:
            selection = tuple(editor.getSelection())
            selected_text = editor.selectedText()
        except (AttributeError, RuntimeError):
            return
        if len(selection) != 4:
            return

        self._active_match_editor = editor
        self._active_match_selection = selection
        self._active_match_text = selected_text
        try:
            editor.selectionChanged.connect(
                self._on_active_match_selection_changed
            )
        except (AttributeError, RuntimeError):
            pass
        self._replace_btn.setEnabled(True)

    def _selection_is_active_match(self, editor: CodeEditor | None) -> bool:
        """Return whether the editor still holds the tracked search match."""
        if (
            editor is None
            or editor is not self._active_match_editor
            or self._active_match_selection is None
            or not self._find_input.text()
        ):
            return False
        try:
            return (
                editor.hasSelectedText()
                and tuple(editor.getSelection())
                == self._active_match_selection
                and editor.selectedText() == self._active_match_text
            )
        except (AttributeError, RuntimeError):
            return False

    def _on_active_match_selection_changed(self) -> None:
        if not self._selection_is_active_match(self._active_match_editor):
            self._clear_active_match()

    def _on_editor_changed(self, _editor=None) -> None:
        self._clear_active_match()
        self._match_label.clear()

    def _clear_active_match(self) -> None:
        """Forget the current match and disable single replacement."""
        editor = self._active_match_editor
        if editor is not None:
            try:
                editor.selectionChanged.disconnect(
                    self._on_active_match_selection_changed
                )
            except (AttributeError, TypeError, RuntimeError):
                pass
        self._active_match_editor = None
        self._active_match_selection = None
        self._active_match_text = None
        if hasattr(self, "_replace_btn"):
            self._replace_btn.setEnabled(False)

    def keyPressEvent(self, event) -> None:
        if event.key() == Qt.Key.Key_Escape:
            self.hide_bar()
        elif (
            event.key() == Qt.Key.Key_Return
            and event.modifiers() == Qt.KeyboardModifier.ShiftModifier
        ):
            self.find_previous()
        else:
            super().keyPressEvent(event)
