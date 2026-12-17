from pathlib import PurePosixPath
from types import SimpleNamespace

import meadowpy.ui.controllers.workspace_controller as workspace_module
import pytest
from PyQt6.QtCore import Qt
from PyQt6.Qsci import QsciScintilla
from PyQt6.QtWidgets import QFileDialog, QMainWindow, QTabBar
from meadowpy.constants import (
    APP_NAME,
    DEFAULT_WINDOW_LAYOUT_VERSION,
    DEFAULT_WINDOW_STATE,
)
from meadowpy.core.file_manager import FileManager, LargeFileError
from meadowpy.core.recent_files import RecentFilesManager
from meadowpy.core.settings import Settings
from meadowpy.ui.tab_manager import TabManager
from meadowpy.ui.controllers.workspace_controller import WorkspaceController
from meadowpy.ui.controllers.window_context import MainWindowContext


class FakeEditor:
    def __init__(self):
        self.text_value = ""
        self.modified = True
        self.focused = False

    def setText(self, text):
        self.text_value = text

    def setModified(self, value):
        self.modified = value

    def setFocus(self):
        self.focused = True


class FakeTabManager:
    def __init__(self):
        self.closed_welcome = False
        self.editor = FakeEditor()
        self.welcome_args = None

    def close_welcome_tab(self):
        self.closed_welcome = True

    def update_theme(self):
        self.theme_updated = True

    def new_tab(self):
        return self.editor

    def count(self):
        return 0

    def show_welcome_tab(self, **kwargs):
        self.welcome_args = kwargs
        return FakeWelcome()


class FakeSettings:
    def get(self, key, default=None):
        values = {
            "editor.theme": "default_dark",
            "editor.custom_theme.base": "dark",
            "editor.custom_theme.accent": "#2F7A44",
        }
        return values.get(key, default)


class FakeSignal:
    def __init__(self):
        self.callbacks = []

    def connect(self, callback):
        self.callbacks.append(callback)

    def disconnect(self, callback):
        raise TypeError("not connected")


class FakeAction:
    def __init__(self):
        self.enabled = None

    def setEnabled(self, value):
        self.enabled = value


class FakeWelcome:
    def __init__(self):
        self.action_new_file = FakeSignal()
        self.action_open_file = FakeSignal()
        self.action_open_folder = FakeSignal()
        self.template_selected = FakeSignal()


def test_template_selection_opens_clean_untitled_tab():
    tabs = FakeTabManager()
    window = SimpleNamespace(_tab_manager=tabs)
    controller = WorkspaceController(MainWindowContext(window, None, None, None))

    controller._on_template_selected("Hello", "print('hello')")

    assert tabs.closed_welcome is True
    assert tabs.editor.text_value == "print('hello')"
    assert tabs.editor.modified is False
    assert tabs.editor.focused is True


def test_template_selection_clears_tab_bar_keyboard_focus(qapp, tmp_path):
    settings = Settings(tmp_path)
    tabs = TabManager(settings)
    window = SimpleNamespace(_settings=settings, _tab_manager=tabs)
    controller = WorkspaceController(
        MainWindowContext(window, settings, None, None)
    )
    controller._show_welcome()
    tabs.resize(800, 600)
    tabs.show()
    qapp.processEvents()

    tab_bar = tabs.tabBar()
    tab_bar.clearFocus()
    qapp.processEvents()
    tab_bar.setFocus(Qt.FocusReason.TabFocusReason)
    qapp.processEvents()
    assert tab_bar.property("editorKeyboardFocus") is True

    welcome = tabs.currentWidget()
    welcome._on_template_clicked({"name": "Demo", "code": "print('demo')"})
    qapp.processEvents()

    editor = tabs.current_editor()
    assert editor is not None
    assert editor.hasFocus() is True
    assert tab_bar.hasFocus() is False
    assert tab_bar.property("editorKeyboardFocus") is False

    tabs.deleteLater()
    qapp.processEvents()


def test_show_welcome_creates_welcome_tab_with_current_theme():
    settings = FakeSettings()
    tabs = FakeTabManager()
    window = SimpleNamespace(_settings=settings, _tab_manager=tabs)
    controller = WorkspaceController(MainWindowContext(window, settings, None, None))

    controller.action_show_welcome()

    assert tabs.welcome_args == {
        "theme_name": "default_dark",
        "custom_base": "dark",
        "custom_accent": "#2F7A44",
    }


class WorkspaceEditor:
    def __init__(self, file_path=None, text="print('hi')", modified=False):
        self.file_path = file_path
        self._text = text
        self.modified = modified
        self.cursor = None
        self.focused = False
        self.zoom_calls = []
        self.wrap_mode = 0
        self.deleted_later = False
        self.large_file_mode = False

    def text(self):
        return self._text

    def setModified(self, value):
        self.modified = value

    def ensureLineVisible(self, line):
        self.visible_line = line

    def setCursorPosition(self, line, col):
        self.cursor = (line, col)

    def setFocus(self):
        self.focused = True

    def lines(self):
        return 12

    def zoomTo(self, value):
        self.zoom_calls.append(("reset", value))

    def zoomIn(self):
        self.zoom_calls.append(("in",))

    def zoomOut(self):
        self.zoom_calls.append(("out",))

    def wrapMode(self):
        return self.wrap_mode

    def setWrapMode(self, mode):
        self.wrap_mode = mode

    def deleteLater(self):
        self.deleted_later = True


class WorkspaceTabs:
    def __init__(self, editors):
        self.editors = list(editors)
        self.current = self.editors[0] if self.editors else None
        self.opened = []
        self.large_flags = []
        self.updated_titles = []
        self.removed = []

    def current_editor(self):
        return self.current

    def new_tab(self):
        editor = FakeEditor()
        self.editors.append(editor)
        self.current = editor
        return editor

    def close_welcome_tab(self):
        self.closed_welcome = True

    def update_theme(self):
        self.theme_updated = True

    def currentIndex(self):
        return 0

    def update_tab_title(self, index):
        self.updated_titles.append(index)

    def open_file_in_tab(self, path, content, *, large_file_mode=False):
        self.opened.append((path, content))
        self.large_flags.append(large_file_mode)
        editor = WorkspaceEditor(path, content)
        editor.large_file_mode = large_file_mode
        return editor

    def count(self):
        return len(self.editors)

    def widget(self, index):
        return self.editors[index]

    def removeTab(self, index):
        self.removed.append(index)


class MutableSettings:
    def __init__(self, values=None):
        self.values = values or {}
        self.set_calls = []

    def get(self, key, default=None):
        return self.values.get(key, default)

    def set(self, key, value):
        self.set_calls.append((key, value))
        self.values[key] = value


class RecordingPanel:
    def __init__(self):
        self.visible = None
        self.raised = 0
        self.hidden = 0
        self.root_paths = []
        self.focused = 0
        self.issues = []
        self._issues = ["issue"]
        self.cleared = 0

    def setVisible(self, value):
        self.visible = value

    def show(self):
        self.visible = True

    def raise_(self):
        self.raised += 1

    def hide(self):
        self.hidden += 1

    def set_root_path(self, path):
        self.root_paths.append(path)

    def set_root_folder(self, path):
        self.root_paths.append(path)

    def focus_search(self):
        self.focused += 1

    def update_issues(self, issues):
        self.issues.append(issues)

    def clear_symbols(self):
        self.cleared += 1

    def clear_issues(self):
        self.cleared += 1


def test_save_and_save_as_update_titles(qapp, tmp_path, monkeypatch):
    settings = Settings(tmp_path)
    manager = FileManager(settings, RecentFilesManager(settings))
    window = QMainWindow()
    tabs = TabManager(settings, manager, window)
    window._tab_manager = tabs
    window._file_manager = manager
    controller = WorkspaceController(
        MainWindowContext(window, settings, manager, None)
    )
    original = tmp_path / "demo.py"
    destination = tmp_path / "saved_as.py"
    monkeypatch.setattr(
        QFileDialog, "getSaveFileName", lambda *args: (str(destination), "")
    )
    try:
        editor = tabs.new_tab(str(original), "print('save')")
        assert controller.action_save()
        assert original.read_text() == editor.text()
        assert tabs.tabText(0) == original.name

        editor = tabs.new_tab(content="print('first save')")
        window.setWindowTitle(f"{editor.display_name} - {APP_NAME}")
        assert controller.action_save()
        assert destination.read_text() == editor.text()
        assert editor.file_path == str(destination)
        assert not editor.isModified()
        assert tabs.tabText(tabs.currentIndex()) == destination.name
        assert window.windowTitle() == f"{destination.name} - {APP_NAME}"
    finally:
        window.close()
        window.deleteLater()
        qapp.processEvents()


def test_save_failure_keeps_editor_dirty_and_reports_error(monkeypatch, tmp_path):
    editor = WorkspaceEditor(str(tmp_path / "readonly.py"), "print('new')", True)
    tabs = WorkspaceTabs([editor])
    status = SimpleNamespace(
        messages=[],
        show_message=lambda message, timeout=3000: status.messages.append(
            (message, timeout)
        ),
    )
    file_manager = SimpleNamespace(
        last_save_error=PermissionError("Permission denied"),
        last_save_error_path=editor.file_path,
        save_file=lambda path, text: False,
    )
    window = SimpleNamespace(
        _tab_manager=tabs,
        _file_manager=file_manager,
        _status_bar_manager=status,
    )
    controller = WorkspaceController(
        MainWindowContext(window, MutableSettings(), file_manager, None)
    )
    dialogs = []
    monkeypatch.setattr(
        workspace_module.QMessageBox,
        "critical",
        lambda parent, title, body: dialogs.append((title, body)),
    )

    assert controller.action_save() is False

    assert editor.modified is True
    assert tabs.updated_titles == []
    assert status.messages == [("Could not save: readonly.py", 7000)]
    assert dialogs[0][0] == "Could Not Save File"
    assert "Permission denied" in dialogs[0][1]


def test_open_recent_file_removes_missing_paths_and_opens_existing(monkeypatch, tmp_path):
    warnings = []
    missing = tmp_path / "missing.py"
    existing = tmp_path / "existing.py"
    existing.write_text("print('ok')", encoding="utf-8")
    tabs = WorkspaceTabs([])
    recent = SimpleNamespace(
        removed=[],
        added=[],
        remove=lambda path: recent.removed.append(path),
        add=lambda path: recent.added.append(path),
    )
    file_manager = SimpleNamespace(read_file=lambda path: "content")
    window = SimpleNamespace(
        _tab_manager=tabs,
        _file_manager=file_manager,
        _recent_files=recent,
    )
    controller = WorkspaceController(
        MainWindowContext(window, MutableSettings(), file_manager, recent)
    )
    monkeypatch.setattr(
        workspace_module.QMessageBox,
        "warning",
        lambda parent, title, body: warnings.append((title, body)),
    )

    controller.open_recent_file(str(missing))
    controller.open_recent_file(str(existing))

    assert recent.removed == [str(missing)]
    assert warnings[0][0] == "File Not Found"
    assert tabs.opened == [(str(existing), "content")]
    assert recent.added == [str(existing)]


def test_open_recent_file_reports_unreadable_files(monkeypatch, tmp_path):
    unreadable = tmp_path / "review.docx"
    unreadable.write_bytes(b"PK\x03\x04\x14\x00")
    tabs = WorkspaceTabs([])
    recent = SimpleNamespace(added=[], add=lambda path: recent.added.append(path))
    status = SimpleNamespace(
        messages=[],
        show_message=lambda message, timeout=3000: status.messages.append(
            (message, timeout)
        ),
    )

    def raise_open_error(path):
        raise OSError("not readable text")

    file_manager = SimpleNamespace(read_file=raise_open_error)
    window = SimpleNamespace(
        _tab_manager=tabs,
        _file_manager=file_manager,
        _recent_files=recent,
        _status_bar_manager=status,
    )
    controller = WorkspaceController(
        MainWindowContext(window, MutableSettings(), file_manager, recent)
    )
    warnings = []
    monkeypatch.setattr(
        workspace_module.QMessageBox,
        "warning",
        lambda parent, title, body: warnings.append((title, body)),
    )

    controller.open_recent_file(str(unreadable))

    assert tabs.opened == []
    assert recent.added == []
    assert status.messages == [("Could not open: review.docx", 7000)]
    assert warnings[0][0] == "Could Not Open File"
    assert "not readable text" in warnings[0][1]


def test_action_open_file_confirms_large_file_and_opens_in_large_mode(tmp_path):
    large_path = tmp_path / "large.log"
    error = LargeFileError(str(large_path), 12 * 1024 * 1024)
    tabs = WorkspaceTabs([])
    status = SimpleNamespace(
        messages=[],
        show_message=lambda message, timeout=3000: status.messages.append(
            (message, timeout)
        ),
    )
    open_calls = []

    def open_file(file_path=None, parent=None, allow_large=False):
        open_calls.append((file_path, allow_large))
        if allow_large:
            return str(large_path), "large content"
        file_manager.last_open_error = error
        file_manager.last_open_error_path = str(large_path)
        return None

    file_manager = SimpleNamespace(
        last_open_error=None,
        last_open_error_path=None,
        open_file=open_file,
    )
    window = SimpleNamespace(
        _tab_manager=tabs,
        _file_manager=file_manager,
        _status_bar_manager=status,
    )
    controller = WorkspaceController(
        MainWindowContext(window, MutableSettings(), file_manager, None)
    )
    controller._confirm_large_file_open = lambda err: err is error

    controller.action_open_file()

    assert open_calls == [(None, False), (str(large_path), True)]
    assert tabs.opened == [(str(large_path), "large content")]
    assert tabs.large_flags == [True]
    assert status.messages == [
        ("Opened large file with analysis disabled: large.log", 7000)
    ]


def test_open_recent_large_file_cancel_keeps_file_closed(tmp_path):
    large_path = tmp_path / "large.log"
    large_path.write_text("large", encoding="utf-8")
    tabs = WorkspaceTabs([])
    recent = SimpleNamespace(added=[], add=lambda path: recent.added.append(path))
    status = SimpleNamespace(
        messages=[],
        show_message=lambda message, timeout=3000: status.messages.append(
            (message, timeout)
        ),
    )

    def read_file(path, allow_large=False):
        raise LargeFileError(path, 12 * 1024 * 1024)

    file_manager = SimpleNamespace(read_file=read_file)
    window = SimpleNamespace(
        _tab_manager=tabs,
        _file_manager=file_manager,
        _recent_files=recent,
        _status_bar_manager=status,
    )
    controller = WorkspaceController(
        MainWindowContext(window, MutableSettings(), file_manager, recent)
    )
    controller._confirm_large_file_open = lambda err: False

    controller.open_recent_file(str(large_path))

    assert tabs.opened == []
    assert recent.added == []
    assert status.messages == [("Large file not opened: large.log", 7000)]


def test_open_recent_large_file_accept_reads_with_allow_large(tmp_path):
    large_path = tmp_path / "large.log"
    large_path.write_text("large", encoding="utf-8")
    tabs = WorkspaceTabs([])
    recent = SimpleNamespace(added=[], add=lambda path: recent.added.append(path))
    status = SimpleNamespace(
        messages=[],
        show_message=lambda message, timeout=3000: status.messages.append(
            (message, timeout)
        ),
    )
    read_calls = []

    def read_file(path, allow_large=False):
        read_calls.append((path, allow_large))
        if allow_large:
            return "large content"
        raise LargeFileError(path, 12 * 1024 * 1024)

    file_manager = SimpleNamespace(read_file=read_file)
    window = SimpleNamespace(
        _tab_manager=tabs,
        _file_manager=file_manager,
        _recent_files=recent,
        _status_bar_manager=status,
    )
    controller = WorkspaceController(
        MainWindowContext(window, MutableSettings(), file_manager, recent)
    )
    controller._confirm_large_file_open = lambda err: True

    controller.open_recent_file(str(large_path))

    assert read_calls == [(str(large_path), False), (str(large_path), True)]
    assert tabs.opened == [(str(large_path), "large content")]
    assert tabs.large_flags == [True]
    assert recent.added == [str(large_path)]
    assert status.messages == [
        ("Opened large file with analysis disabled: large.log", 7000)
    ]


def test_explorer_rename_and_delete_keep_open_tabs_in_sync(monkeypatch, tmp_path):
    monkeypatch.setattr(workspace_module, "CodeEditor", WorkspaceEditor)
    old_path = tmp_path / "old.py"
    new_path = tmp_path / "new.py"
    nested = tmp_path / "folder" / "child.py"
    editors = [
        WorkspaceEditor(str(old_path)),
        WorkspaceEditor(str(nested)),
        WorkspaceEditor(str(tmp_path / "other.py")),
    ]
    tabs = WorkspaceTabs(editors)
    recent_calls = []
    recent = SimpleNamespace(
        remap_path=lambda old, new: recent_calls.append(("rename", old, new)),
        remove_within=lambda path: recent_calls.append(("delete", path)),
    )
    controller = WorkspaceController(
        MainWindowContext(
            SimpleNamespace(_tab_manager=tabs),
            MutableSettings(),
            None,
            recent,
        )
    )

    controller._on_explorer_file_renamed(str(old_path), str(new_path))
    controller._on_explorer_file_deleted(str(tmp_path / "folder"))

    assert editors[0].file_path == str(new_path)
    assert tabs.updated_titles == [0]
    assert tabs.removed == [1]
    assert editors[1].deleted_later is True
    assert editors[0].deleted_later is False
    assert editors[2].deleted_later is False
    assert recent_calls == [
        ("rename", str(old_path), str(new_path)),
        ("delete", str(tmp_path / "folder")),
    ]


def test_explorer_rename_refreshes_tab_control_labels(qapp, tmp_path):
    settings = Settings(tmp_path)
    tabs = TabManager(settings)
    window = SimpleNamespace(_tab_manager=tabs)
    controller = WorkspaceController(
        MainWindowContext(window, settings, None, None)
    )
    old_path = tmp_path / "before.py"
    new_path = tmp_path / "after&more.py"
    try:
        editor = tabs.new_tab(str(old_path), "pass\n")
        editor.insert("changed = True\n")

        controller._on_explorer_file_renamed(str(old_path), str(new_path))

        side = tabs.tabBar().tabButton(0, QTabBar.ButtonPosition.RightSide)
        assert tabs.tabText(0) == "after&&more.py"
        assert tabs.tabToolTip(0) == str(new_path)
        assert side.close_btn.toolTip() == "Close after&more.py"
        assert side.close_btn.accessibleName() == "Close after&more.py"
        assert side._dot.accessibleName() == (
            f"{new_path.name} has unsaved changes"
        )
        assert editor.is_modified
    finally:
        tabs.close()
        tabs.deleteLater()
        qapp.processEvents()


def test_explorer_folder_rename_updates_descendant_tab_paths(monkeypatch, tmp_path):
    monkeypatch.setattr(workspace_module, "CodeEditor", WorkspaceEditor)
    old_folder = tmp_path / "package"
    new_folder = tmp_path / "renamed_package"
    nested = WorkspaceEditor(str(old_folder / "child.py"))
    deeper = WorkspaceEditor(str(old_folder / "subfolder" / "other.py"))
    sibling = WorkspaceEditor(str(tmp_path / "package-extra" / "keep.py"))
    tabs = WorkspaceTabs([nested, deeper, sibling])
    controller = WorkspaceController(
        MainWindowContext(
            SimpleNamespace(_tab_manager=tabs),
            MutableSettings(),
            None,
            None,
        )
    )

    controller._on_explorer_file_renamed(str(old_folder), str(new_folder))

    assert nested.file_path == str(new_folder / "child.py")
    assert deeper.file_path == str(new_folder / "subfolder" / "other.py")
    assert sibling.file_path == str(tmp_path / "package-extra" / "keep.py")
    assert tabs.updated_titles == [0, 1]


def test_explorer_folder_delete_closes_descendant_tabs_with_posix_paths(monkeypatch):
    monkeypatch.setattr(workspace_module, "CodeEditor", WorkspaceEditor)

    class PosixPath:
        def __init__(self, value):
            self._path = PurePosixPath(value)

        def resolve(self):
            return self._path

    monkeypatch.setattr(workspace_module, "Path", PosixPath)
    nested = WorkspaceEditor("/project/package/nested.py")
    sibling = WorkspaceEditor("/project/package-extra/keep.py")
    tabs = WorkspaceTabs([nested, sibling])
    controller = WorkspaceController(
        MainWindowContext(
            SimpleNamespace(_tab_manager=tabs),
            MutableSettings(),
            None,
            None,
        )
    )

    controller._on_explorer_file_deleted("/project/package")

    assert tabs.removed == [0]
    assert nested.deleted_later is True
    assert sibling.deleted_later is False


def test_run_action_follows_active_editor_file_type(monkeypatch, tmp_path):
    monkeypatch.setattr(workspace_module, "CodeEditor", WorkspaceEditor)
    py_editor = WorkspaceEditor(str(tmp_path / "demo.py"))
    pyw_editor = WorkspaceEditor(str(tmp_path / "window.pyw"))
    text_editor = WorkspaceEditor(str(tmp_path / "notes.txt"))
    unsaved_editor = WorkspaceEditor(None)
    non_code_tab = object()
    tabs = WorkspaceTabs([py_editor])
    run_action = FakeAction()
    run_selection_action = FakeAction()
    debug_action = FakeAction()
    ai_review_action = FakeAction()
    labels = []
    toolbar = SimpleNamespace(labels=labels, update_run_file_label=labels.append)
    window = SimpleNamespace(
        _tab_manager=tabs,
        _run_action=run_action,
        _run_selection_action=run_selection_action,
        _debug_action=debug_action,
        _ai_review_file_action=ai_review_action,
        _toolbar_builder=toolbar,
    )
    controller = WorkspaceController(
        MainWindowContext(window, MutableSettings(), None, None)
    )

    controller._update_run_file_button(py_editor)
    assert (
        run_action.enabled,
        run_selection_action.enabled,
        debug_action.enabled,
        ai_review_action.enabled,
    ) == (True, True, True, True)

    controller._update_run_file_button(pyw_editor)
    assert (
        run_action.enabled,
        run_selection_action.enabled,
        debug_action.enabled,
        ai_review_action.enabled,
    ) == (True, True, True, True)

    controller._update_run_file_button(text_editor)
    assert (
        run_action.enabled,
        run_selection_action.enabled,
        debug_action.enabled,
        ai_review_action.enabled,
    ) == (False, False, False, True)

    controller._update_run_file_button(unsaved_editor)
    assert (
        run_action.enabled,
        run_selection_action.enabled,
        debug_action.enabled,
        ai_review_action.enabled,
    ) == (True, True, True, True)

    controller._update_run_file_button(non_code_tab)
    assert (
        run_action.enabled,
        run_selection_action.enabled,
        debug_action.enabled,
        ai_review_action.enabled,
    ) == (False, False, False, False)

    controller._update_run_file_button(None)
    assert (
        run_action.enabled,
        run_selection_action.enabled,
        debug_action.enabled,
        ai_review_action.enabled,
    ) == (False, False, False, False)


@pytest.mark.parametrize(
    "suffix",
    [
        ".json",
        ".md",
        ".markdown",
        ".yaml",
        ".yml",
        ".ini",
        ".cfg",
        ".properties",
        ".toml",
        ".csv",
        ".log",
        ".txt",
    ],
)
def test_run_actions_stay_disabled_for_supported_non_python_files(
    monkeypatch,
    tmp_path,
    suffix,
):
    monkeypatch.setattr(workspace_module, "CodeEditor", WorkspaceEditor)
    editor = WorkspaceEditor(str(tmp_path / f"notes{suffix}"))
    tabs = WorkspaceTabs([editor])
    run_action = FakeAction()
    run_selection_action = FakeAction()
    debug_action = FakeAction()
    ai_review_action = FakeAction()
    window = SimpleNamespace(
        _tab_manager=tabs,
        _run_action=run_action,
        _run_selection_action=run_selection_action,
        _debug_action=debug_action,
        _ai_review_file_action=ai_review_action,
    )
    controller = WorkspaceController(
        MainWindowContext(window, MutableSettings(), None, None)
    )

    controller._update_run_file_button(editor)

    assert (
        run_action.enabled,
        run_selection_action.enabled,
        debug_action.enabled,
        ai_review_action.enabled,
    ) == (False, False, False, True)


@pytest.mark.parametrize("navigation", ["go_to_line", "search_result"])
def test_navigation_reveals_folded_destination(
    qapp, tmp_path, monkeypatch, navigation
):
    settings = Settings(tmp_path)
    tabs = TabManager(settings)
    path = tmp_path / "sample.py"
    source = "def first():\n    pass\n\ndef second():\n    pass\n"
    path.write_text(source, encoding="utf-8")
    files = FileManager(settings, RecentFilesManager(settings))
    window = SimpleNamespace(_tab_manager=tabs, _file_manager=files)
    controller = WorkspaceController(
        MainWindowContext(window, settings, files, None)
    )
    editor = tabs.new_tab(str(path), source)
    try:
        tabs.show()
        qapp.processEvents()
        editor.SendScintilla(QsciScintilla.SCI_COLOURISE, 0, -1)
        editor.foldLine(0)
        editor.foldLine(3)
        assert not editor.SendScintilla(QsciScintilla.SCI_GETLINEVISIBLE, 1)
        if navigation == "go_to_line":
            monkeypatch.setattr(
                workspace_module.QInputDialog, "getInt",
                lambda *args: (2, True),
            )
            controller.action_goto_line()
        else:
            controller._on_search_navigate(str(path), 2)

        assert editor.getCursorPosition() == (1, 0)
        assert editor.SendScintilla(QsciScintilla.SCI_GETLINEVISIBLE, 1)
        assert not editor.SendScintilla(QsciScintilla.SCI_GETLINEVISIBLE, 4)
        assert editor.hasFocus()
    finally:
        tabs.close()
        tabs.deleteLater()
        qapp.processEvents()


def test_zoom_and_word_wrap_actions_update_current_editor():
    editor = WorkspaceEditor()
    editor.wrap_mode = QsciScintilla.WrapMode.WrapNone
    settings = MutableSettings({"editor.word_wrap": False})
    word_wrap_action = SimpleNamespace(
        checked=None,
        setChecked=lambda value: setattr(word_wrap_action, "checked", value),
    )
    window = SimpleNamespace(
        _tab_manager=WorkspaceTabs([editor]),
        _settings=settings,
        _word_wrap_action=word_wrap_action,
    )
    controller = WorkspaceController(
        MainWindowContext(window, settings, None, None)
    )

    controller.action_zoom(1)
    controller.action_zoom(-1)
    controller.action_zoom(0)
    controller.action_toggle_word_wrap()

    assert editor.zoom_calls == [("in",), ("out",), ("reset", 0)]
    assert settings.set_calls[-1] == ("editor.word_wrap", True)
    assert word_wrap_action.checked is True


def test_word_wrap_menu_tracks_settings_changes(qapp, tmp_path):
    from PyQt6.QtGui import QAction

    settings = Settings(tmp_path)
    action = QAction("Word Wrap")
    action.setCheckable(True)
    action.setChecked(True)
    window = SimpleNamespace(
        _word_wrap_action=action,
        _tab_manager=WorkspaceTabs([]),
        _status_bar_manager=SimpleNamespace(update_indent_info=lambda: None),
    )
    controller = WorkspaceController(MainWindowContext(window, settings, None, None))
    settings.settings_changed.connect(controller._on_settings_changed)

    for enabled in (False, True):
        settings.set("editor.word_wrap", enabled)
        assert action.isChecked() == enabled


def test_reset_layout_restores_default_window_state():
    settings = MutableSettings()
    status = SimpleNamespace(
        messages=[],
        show_message=lambda message: status.messages.append(message),
    )
    window = SimpleNamespace(
        _settings=settings,
        _status_bar_manager=status,
        restored_states=[],
    )
    window.restoreState = lambda state: window.restored_states.append(state) or True
    controller = WorkspaceController(
        MainWindowContext(window, settings, None, None)
    )

    controller.action_reset_layout()

    assert len(window.restored_states) == 1
    assert (
        bytes(window.restored_states[0].toBase64()).decode()
        == DEFAULT_WINDOW_STATE
    )
    assert settings.set_calls == [
        ("window.state", DEFAULT_WINDOW_STATE),
        ("window.layout_version", DEFAULT_WINDOW_LAYOUT_VERSION),
    ]
    assert status.messages == ["Layout reset to default"]


def test_initial_refresh_actions_and_navigation_open_existing_files(monkeypatch, tmp_path):
    selected = tmp_path / "selected.py"
    selected.write_text("print('selected')\n", encoding="utf-8")
    traceback_file = tmp_path / "traceback.py"
    traceback_file.write_text("print('trace')\n", encoding="utf-8")
    editor = WorkspaceEditor(str(selected))
    tabs = WorkspaceTabs([editor])
    settings = MutableSettings({
        "repl.auto_start": True,
        "run.working_directory": "file",
    })
    file_manager = SimpleNamespace(
        opened_result=(str(selected), "opened content"),
        reads=[],
        open_file=lambda parent=None: file_manager.opened_result,
        read_file=lambda path: file_manager.reads.append(path) or "read content",
    )
    recent = SimpleNamespace(added=[], add=lambda path: recent.added.append(path))
    file_explorer = RecordingPanel()
    search_panel = RecordingPanel()
    output_panel = RecordingPanel()
    find_bar = SimpleNamespace(find=0, replace=0)
    find_bar.toggle_find = lambda: setattr(find_bar, "find", find_bar.find + 1)
    find_bar.toggle_replace = lambda: setattr(find_bar, "replace", find_bar.replace + 1)
    calls = []
    window = SimpleNamespace(
        _settings=settings,
        _tab_manager=tabs,
        _file_manager=file_manager,
        _recent_files=recent,
        _file_explorer=file_explorer,
        _search_panel=search_panel,
        _output_panel=output_panel,
        _find_replace_bar=find_bar,
        _ollama_client=SimpleNamespace(start=lambda: calls.append("ollama_start")),
    )
    controller = WorkspaceController(
        MainWindowContext(window, settings, file_manager, recent)
    )
    controller._refresh_symbol_outline = lambda ed: calls.append(("outline", ed))
    controller._do_lint = lambda: calls.append("lint")
    controller._update_interpreter_label = lambda: calls.append("interpreter")
    controller._start_repl = lambda: calls.append("repl")

    controller._initial_refresh()
    controller.action_new_file()
    controller.action_open_file()
    controller._on_explorer_file_selected(str(selected))
    controller._on_explorer_file_selected(str(tmp_path / "missing.py"))
    controller.action_toggle_find()
    controller.action_toggle_find_replace()
    controller.action_search_in_files()
    controller.action_toggle_output_panel()
    controller._on_traceback_navigate(str(traceback_file), 3)
    controller._on_traceback_navigate(str(tmp_path / "missing_trace.py"), 3)
    controller._on_search_navigate(str(traceback_file), 4)
    controller.open_file_in_tab("manual.py", "content")

    assert calls == [
        ("outline", editor),
        "lint",
        "interpreter",
        "ollama_start",
        "repl",
    ]
    assert isinstance(tabs.editors[-1], FakeEditor)
    assert tabs.opened == [
        (str(selected), "opened content"),
        (str(selected), "read content"),
        (str(traceback_file), "read content"),
        (str(traceback_file), "read content"),
        ("manual.py", "content"),
    ]
    assert recent.added == [str(selected)]
    assert find_bar.find == 1
    assert find_bar.replace == 1
    assert search_panel.focused == 1
    assert output_panel.visible is True
    assert output_panel.raised == 1


def test_open_folder_and_dialog_actions_wire_results(monkeypatch, tmp_path):
    from PyQt6.QtWidgets import QFileDialog
    from meadowpy.ui.dialogs import (
        about_dialog,
        example_library_dialog,
        preferences_dialog,
        shortcut_reference_dialog,
    )

    folder = tmp_path / "project"
    folder.mkdir()
    settings = MutableSettings()
    file_explorer = RecordingPanel()
    search_panel = RecordingPanel()
    exec_calls = []
    connected = []

    class FakeDialog:
        def __init__(self, *args, **kwargs):
            self.example_selected = SimpleNamespace(
                connect=lambda callback: connected.append(callback)
            )
            self.preferences_applied = SimpleNamespace(
                connect=lambda callback: setattr(self, "applied_callback", callback)
            )

        def exec(self):
            exec_calls.append(type(self).__name__)

    monkeypatch.setattr(
        QFileDialog,
        "getExistingDirectory",
        lambda *args, **kwargs: str(folder),
    )
    monkeypatch.setattr(preferences_dialog, "PreferencesDialog", FakeDialog)
    monkeypatch.setattr(example_library_dialog, "ExampleLibraryDialog", FakeDialog)
    monkeypatch.setattr(shortcut_reference_dialog, "ShortcutReferenceDialog", FakeDialog)
    monkeypatch.setattr(about_dialog, "AboutDialog", FakeDialog)

    window = SimpleNamespace(
        _settings=settings,
        _file_explorer=file_explorer,
        _search_panel=search_panel,
        _tab_manager=WorkspaceTabs([]),
    )
    controller = WorkspaceController(
        MainWindowContext(window, settings, None, None)
    )

    controller.action_open_folder()
    controller.action_preferences()
    controller.action_example_library()
    controller.action_shortcut_reference()
    controller.action_about()

    assert file_explorer.root_paths == [str(folder)]
    assert settings.values["general.project_folder"] == str(folder)
    assert search_panel.root_paths == []
    assert len(exec_calls) == 4
    assert connected == [controller._on_template_selected]


class SignalEditor(WorkspaceEditor):
    display_name = "active.py"

    def __init__(self, text="class Demo:\n    def run(self):\n        pass\n"):
        super().__init__("active.py", text)
        self.cursor = (1, 4)
        self.cursorPositionChanged = FakeSignal()
        self.textChanged = FakeSignal()
        self.ai_explain_requested = FakeSignal()
        self.ai_improve_requested = FakeSignal()
        self.ai_docstring_requested = FakeSignal()
        self.refreshed_lint = 0
        self.refreshed_markers = 0
        self.cleared_lint = 0
        self.applied = 0

    def getCursorPosition(self):
        return self.cursor

    def refresh_lint_colors(self):
        self.refreshed_lint += 1

    def refresh_marker_colors(self):
        self.refreshed_markers += 1

    def clear_lint_markers(self):
        self.cleared_lint += 1


def test_tab_changed_and_settings_changed_refresh_dependent_ui(monkeypatch, qapp):
    monkeypatch.setattr(workspace_module, "CodeEditor", SignalEditor)
    applied = []
    monkeypatch.setattr(
        workspace_module.EditorConfigurator,
        "apply",
        lambda editor, settings: applied.append((editor, settings)),
    )

    fake_app = SimpleNamespace(stylesheets=[], setStyleSheet=lambda qss: fake_app.stylesheets.append(qss))
    monkeypatch.setattr(
        workspace_module,
        "QApplication",
        SimpleNamespace(instance=lambda: fake_app),
    )

    editor = SignalEditor()
    tabs = WorkspaceTabs([editor])
    settings = MutableSettings({
        "editor.theme": "custom",
        "editor.custom_theme.base": "dark",
        "editor.custom_theme.accent": "#336699",
    })
    symbol_outline = RecordingPanel()
    problems = RecordingPanel()
    status = SimpleNamespace(
        cursor_updates=[],
        clear_cursor_position=lambda: status.cursor_updates.append(None),
        lint_counts=[],
        indent_updates=0,
        update_cursor_position=lambda line, col: status.cursor_updates.append((line, col)),
        update_lint_counts=lambda errors, warnings: status.lint_counts.append((errors, warnings)),
        refresh_lint_colors=lambda: setattr(status, "lint_refreshed", True),
        update_indent_info=lambda: setattr(status, "indent_updates", status.indent_updates + 1),
    )
    ai_panel = SimpleNamespace(
        accents=[],
        apply_accent=lambda accent, is_dark: ai_panel.accents.append((accent, is_dark)),
        update_editor_context=lambda **kwargs: setattr(ai_panel, "context", kwargs),
    )
    toolbar = SimpleNamespace(colors=[], update_accent_color=lambda color: toolbar.colors.append(color))
    output = SimpleNamespace(
        colors=[],
        recolored=0,
        update_accent_color=lambda color: output.colors.append(color),
        recolor_for_theme=lambda: setattr(output, "recolored", output.recolored + 1),
    )
    calls = []
    window = SimpleNamespace(
        _settings=settings,
        _tab_manager=tabs,
        _symbol_outline=symbol_outline,
        _problems_panel=problems,
        _status_bar_manager=status,
        _ai_chat_panel=ai_panel,
        _toolbar_builder=toolbar,
        _output_panel=output,
        _file_explorer=RecordingPanel(),
        setWindowTitle=lambda title: calls.append(("title", title)),
        _apply_explorer_icon_theme=lambda: calls.append("explorer_theme"),
        _refresh_themed_icons=lambda: calls.append("icons"),
    )
    controller = WorkspaceController(
        MainWindowContext(window, settings, None, None)
    )
    controller._refresh_symbol_outline = lambda ed: calls.append(("outline", ed))
    controller._do_lint = lambda: calls.append("lint")
    controller._update_interpreter_label = lambda: calls.append("interpreter")
    controller._update_ai_context = lambda ed, line=None: calls.append(("ai_context", line))
    controller._on_editor_text_changed = lambda: calls.append("text_changed")
    controller._on_ai_explain_requested = lambda code: calls.append(("explain", code))
    controller._on_ai_improve_requested = lambda code: calls.append(("improve", code))
    controller._on_ai_docstring_requested = lambda code, line: calls.append(("docstring", line))

    controller._on_tab_changed(editor)
    assert symbol_outline.cleared == 1
    controller._on_cursor_moved(2, 8)
    controller._on_tab_changed(None)
    controller._on_settings_changed("editor.custom_theme.accent", "#336699")
    controller._on_settings_changed("editor.show_symbol_outline", False)
    controller._on_settings_changed("editor.linting_enabled", False)
    controller._on_settings_changed("explorer.show_file_explorer", True)
    controller._on_preferences_applied(("editor.font_family",))

    assert ("title", "active.py - MeadowPy") in calls
    assert status.cursor_updates == [(1, 4), (2, 8), None]
    assert ("outline", editor) in calls
    assert "lint" in calls
    assert "interpreter" in calls
    assert ("title", "MeadowPy") in calls
    assert symbol_outline.cleared == 2
    assert problems.cleared == 2
    assert fake_app.stylesheets
    assert "explorer_theme" in calls
    assert "icons" in calls
    assert output.recolored == 1
    assert getattr(status, "lint_refreshed") is True
    assert applied == [(editor, settings)] * 5
    assert editor.refreshed_lint == 1
    assert editor.refreshed_markers == 1
    assert symbol_outline.visible is False
    assert problems.hidden == 1
    assert status.lint_counts == [(0, 0), (0, 0)]
    assert window._file_explorer.visible is True


def test_max_output_lines_setting_updates_live_output_panel():
    limits = []
    window = SimpleNamespace(
        _settings=MutableSettings(),
        _tab_manager=WorkspaceTabs([]),
        _status_bar_manager=SimpleNamespace(update_indent_info=lambda: None),
        _output_panel=SimpleNamespace(set_max_lines=limits.append),
    )
    controller = WorkspaceController(
        MainWindowContext(window, window._settings, None, None)
    )

    controller._on_settings_changed("run.max_output_lines", 2000)

    assert limits == [2000]


def test_linter_setting_change_clears_stale_results_and_runs_once(monkeypatch):
    monkeypatch.setattr(workspace_module, "CodeEditor", SignalEditor)
    monkeypatch.setattr(
        workspace_module.EditorConfigurator,
        "apply",
        lambda editor, settings: None,
    )

    editor = SignalEditor()
    tabs = WorkspaceTabs([editor])
    settings = MutableSettings({"editor.linting_enabled": True})
    problems = RecordingPanel()
    status = SimpleNamespace(
        lint_counts=[],
        update_lint_counts=lambda errors, warnings: status.lint_counts.append(
            (errors, warnings)
        ),
        update_indent_info=lambda: None,
    )
    lint_timer = SimpleNamespace(stops=0)
    lint_timer.stop = lambda: setattr(lint_timer, "stops", lint_timer.stops + 1)
    lint_runner = SimpleNamespace(cancels=0)
    lint_runner.cancel = lambda: setattr(
        lint_runner, "cancels", lint_runner.cancels + 1
    )
    calls = []
    window = SimpleNamespace(
        _settings=settings,
        _tab_manager=tabs,
        _problems_panel=problems,
        _status_bar_manager=status,
        _lint_timer=lint_timer,
        _lint_runner=lint_runner,
    )
    controller = WorkspaceController(
        MainWindowContext(window, settings, None, None)
    )
    controller._do_lint = lambda: calls.append("lint")

    controller._on_settings_changed("editor.linter", "pylint")
    controller._flush_lint_settings_refresh()

    assert lint_timer.stops == 1
    assert lint_runner.cancels == 1
    assert editor.cleared_lint == 1
    assert problems.cleared == 1
    assert status.lint_counts == [(0, 0)]
    assert calls == ["lint"]
    assert problems.visible is None


def test_linter_setting_change_invalidates_every_open_editor(monkeypatch):
    monkeypatch.setattr(workspace_module, "CodeEditor", SignalEditor)
    first = SignalEditor()
    second = SignalEditor()
    tabs = WorkspaceTabs([first, second])
    settings = MutableSettings({
        "editor.linting_enabled": True,
        "editor.lint_while_typing": False,
    })
    timer = SimpleNamespace(stop=lambda: None)
    runner = SimpleNamespace(cancel=lambda: None)
    problems = RecordingPanel()
    status = SimpleNamespace(update_lint_counts=lambda *args: None)
    window = SimpleNamespace(
        _settings=settings,
        _tab_manager=tabs,
        _lint_timer=timer,
        _lint_runner=runner,
        _problems_panel=problems,
        _status_bar_manager=status,
    )
    controller = WorkspaceController(
        MainWindowContext(window, settings, None, None)
    )

    controller._refresh_lint_after_settings_change()

    assert first.cleared_lint == 1
    assert second.cleared_lint == 1


def test_run_linter_action_is_disabled_for_large_file_editor(monkeypatch):
    monkeypatch.setattr(workspace_module, "CodeEditor", SignalEditor)
    editor = SignalEditor()
    editor.large_file_mode = True
    lint_action = FakeAction()
    settings = MutableSettings({"editor.linting_enabled": True})
    window = SimpleNamespace(
        _settings=settings,
        _tab_manager=WorkspaceTabs([editor]),
        _run_linter_action=lint_action,
    )
    controller = WorkspaceController(
        MainWindowContext(window, settings, None, None)
    )

    controller._update_run_action_enabled(editor)
    assert lint_action.enabled is False

    editor.large_file_mode = False
    controller._update_run_action_enabled(editor)
    assert lint_action.enabled is True


def test_enabling_linting_reveals_panel_and_runs_current_linter(monkeypatch):
    monkeypatch.setattr(workspace_module, "CodeEditor", SignalEditor)
    monkeypatch.setattr(
        workspace_module.EditorConfigurator,
        "apply",
        lambda editor, settings: None,
    )

    editor = SignalEditor()
    tabs = WorkspaceTabs([editor])
    settings = MutableSettings({"editor.linting_enabled": True})
    problems = RecordingPanel()
    status = SimpleNamespace(
        lint_counts=[],
        update_lint_counts=lambda errors, warnings: status.lint_counts.append(
            (errors, warnings)
        ),
        update_indent_info=lambda: None,
    )
    calls = []
    window = SimpleNamespace(
        _settings=settings,
        _tab_manager=tabs,
        _problems_panel=problems,
        _status_bar_manager=status,
    )
    controller = WorkspaceController(
        MainWindowContext(window, settings, None, None)
    )
    controller._do_lint = lambda: calls.append("lint")

    controller._on_settings_changed("editor.linting_enabled", True)
    controller._flush_lint_settings_refresh()

    assert editor.cleared_lint == 1
    assert problems.cleared == 1
    assert problems.visible is True
    assert status.lint_counts == [(0, 0)]
    assert calls == ["lint"]


def test_lint_setting_changes_are_coalesced_before_refresh(monkeypatch):
    monkeypatch.setattr(workspace_module, "CodeEditor", SignalEditor)
    monkeypatch.setattr(
        workspace_module.EditorConfigurator,
        "apply",
        lambda editor, settings: None,
    )
    editor = SignalEditor()
    settings = MutableSettings({
        "editor.linting_enabled": True,
        "editor.lint_while_typing": True,
        "editor.lint_delay_ms": 900,
    })
    timer = SimpleNamespace(stops=0, intervals=[])
    timer.stop = lambda: setattr(timer, "stops", timer.stops + 1)
    timer.setInterval = timer.intervals.append
    runner = SimpleNamespace(cancels=0)
    runner.cancel = lambda: setattr(runner, "cancels", runner.cancels + 1)
    problems = RecordingPanel()
    status = SimpleNamespace(
        lint_counts=[],
        update_lint_counts=lambda errors, warnings: status.lint_counts.append(
            (errors, warnings)
        ),
        update_indent_info=lambda: None,
    )
    window = SimpleNamespace(
        _settings=settings,
        _tab_manager=WorkspaceTabs([editor]),
        _problems_panel=problems,
        _status_bar_manager=status,
        _lint_timer=timer,
        _lint_runner=runner,
    )
    controller = WorkspaceController(
        MainWindowContext(window, settings, None, None)
    )
    calls = []
    controller._do_lint = lambda: calls.append("lint")

    controller._on_settings_changed("editor.linter", "pylint")
    controller._on_settings_changed("editor.lint_delay_ms", 900)
    controller._on_settings_changed(
        "editor.lint_flake8_timeout_seconds", 20
    )
    controller._flush_lint_settings_refresh()

    assert timer.intervals == [900]
    assert timer.stops == 1
    assert runner.cancels == 1
    assert editor.cleared_lint == 1
    assert problems.cleared == 1
    assert calls == ["lint"]


def test_initial_refresh_handles_disabled_and_cached_lint_modes():
    editor = WorkspaceEditor("demo.py")
    settings = MutableSettings({
        "editor.linting_enabled": False,
        "repl.auto_start": False,
    })
    runner = SimpleNamespace(cancels=0)
    runner.cancel = lambda: setattr(runner, "cancels", runner.cancels + 1)
    ollama = SimpleNamespace(starts=0)
    ollama.start = lambda: setattr(ollama, "starts", ollama.starts + 1)
    window = SimpleNamespace(
        _settings=settings,
        _tab_manager=WorkspaceTabs([editor]),
        _lint_runner=runner,
        _ollama_client=ollama,
    )
    controller = WorkspaceController(MainWindowContext(window, settings, None, None))
    calls = []
    controller._refresh_symbol_outline = lambda value: calls.append(("outline", value))
    controller._clear_lint_state = lambda value: calls.append(("clear", value))
    controller._show_cached_lint_state = lambda value: calls.append(("cached", value))
    controller._update_interpreter_label = lambda: calls.append("interpreter")

    controller._initial_refresh()
    settings.values.update({
        "editor.linting_enabled": True,
        "editor.lint_while_typing": False,
    })
    controller._initial_refresh()

    assert calls == [
        ("outline", editor),
        ("clear", editor),
        "interpreter",
        ("outline", editor),
        ("cached", editor),
        "interpreter",
    ]
    assert runner.cancels == 1
    assert ollama.starts == 2


def test_editor_actions_are_noops_without_a_current_tab():
    tabs = WorkspaceTabs([])
    tabs.currentIndex = lambda: -1
    tabs.close_tab = lambda index: (_ for _ in ()).throw(AssertionError("no tab"))
    file_manager = SimpleNamespace()
    window = SimpleNamespace(_tab_manager=tabs, _file_manager=file_manager)
    controller = WorkspaceController(
        MainWindowContext(window, MutableSettings(), file_manager, None)
    )

    assert controller.action_save() is False
    assert controller.action_save_as() is False
    controller.action_close_tab()
    controller.action_goto_line()
    controller.action_zoom(1)
    controller.action_toggle_word_wrap()


def test_save_as_failure_reports_only_real_errors(monkeypatch, tmp_path):
    editor = WorkspaceEditor(None)
    tabs = WorkspaceTabs([editor])
    manager = SimpleNamespace(
        last_save_error=OSError("disk full"),
        last_save_error_path=str(tmp_path / "failed.py"),
        save_file_as=lambda *args, **kwargs: None,
    )
    window = SimpleNamespace(_tab_manager=tabs, _file_manager=manager)
    controller = WorkspaceController(
        MainWindowContext(window, MutableSettings(), manager, None)
    )
    failed = []
    controller._show_save_failed = failed.append

    assert controller.action_save_as() is False
    assert failed == [str(tmp_path / "failed.py")]
    manager.last_save_error = None
    assert controller.action_save_as() is False
    assert len(failed) == 1


def test_explorer_rename_and_delete_skip_non_editors_and_use_fallback_removal(
    monkeypatch, tmp_path
):
    monkeypatch.setattr(workspace_module, "CodeEditor", WorkspaceEditor)
    old = tmp_path / "folder" / "old.py"
    new = tmp_path / "folder" / "new.py"
    child = tmp_path / "folder" / "child.py"
    editors = [object(), WorkspaceEditor(None), WorkspaceEditor(str(old)), WorkspaceEditor(str(child))]
    tabs = WorkspaceTabs(editors)
    tabs.currentIndex = lambda: 2
    run_updates = []
    window = SimpleNamespace(_tab_manager=tabs)
    controller = WorkspaceController(
        MainWindowContext(window, MutableSettings(), None, None)
    )
    controller._update_run_file_button = run_updates.append

    controller._on_explorer_file_renamed(str(old), str(new))
    controller._on_explorer_file_deleted(str(tmp_path / "folder"))

    assert editors[2].file_path == str(new)
    assert tabs.updated_titles == [2]
    assert run_updates == [editors[2]]
    assert tabs.removed == [3, 2]
    assert editors[2].deleted_later is True
    assert editors[3].deleted_later is True


def test_read_editor_file_suppresses_optional_errors_and_reports_retry_failure(tmp_path):
    path = str(tmp_path / "large.txt")
    large_error = LargeFileError(path, 20_000_000)
    calls = []

    def read_file(file_path, allow_large=False):
        if not allow_large:
            raise large_error
        raise OSError("retry failed")

    manager = SimpleNamespace(read_file=read_file)
    window = SimpleNamespace(_file_manager=manager)
    controller = WorkspaceController(
        MainWindowContext(window, MutableSettings(), manager, None)
    )
    controller._confirm_large_file_open = lambda error: True
    controller._show_open_failed = lambda *args: calls.append(args)

    assert controller._read_editor_file(path, show_error=False) is None
    assert controller._read_editor_file(path) is None
    assert calls and str(calls[0][1]) == "retry failed"

    manager.read_file = lambda file_path: (_ for _ in ()).throw(OSError("unreadable"))
    assert controller._read_editor_file(path, show_error=False) is None
    assert len(calls) == 1


def test_status_message_supports_legacy_status_bar_signature():
    messages = []
    status = SimpleNamespace(show_message=lambda message: messages.append(message))
    window = SimpleNamespace(_status_bar_manager=status)
    controller = WorkspaceController(
        MainWindowContext(window, MutableSettings(), None, None)
    )

    controller._show_status_message("legacy", 7000)
    controller._show_large_file_cancelled(None)

    assert messages == ["legacy", "Large file not opened: file"]


def test_run_action_state_respects_running_work_and_optional_actions(monkeypatch):
    monkeypatch.setattr(workspace_module, "CodeEditor", WorkspaceEditor)
    editor = WorkspaceEditor("demo.py")
    run = FakeAction()
    selection = FakeAction()
    debug = FakeAction()
    lint = FakeAction()
    review = FakeAction()
    process = SimpleNamespace(is_running=lambda: True)
    settings = MutableSettings({"editor.linting_enabled": True})
    window = SimpleNamespace(
        _settings=settings,
        _tab_manager=WorkspaceTabs([editor]),
        _run_action=run,
        _run_selection_action=selection,
        _debug_action=debug,
        _run_linter_action=lint,
        _ai_review_file_action=review,
        _process_runner=process,
    )
    controller = WorkspaceController(MainWindowContext(window, settings, None, None))

    controller._update_run_action_enabled()
    controller._update_ai_review_action_enabled()

    assert lint.enabled is True
    assert run.enabled is None
    assert selection.enabled is None
    assert debug.enabled is None
    assert review.enabled is True


def test_editor_refresh_uses_editor_api_and_repaints_theme_colors(monkeypatch):
    calls = []
    viewport = SimpleNamespace(update=lambda: calls.append("viewport"))
    editor = SimpleNamespace(
        apply_settings=lambda settings: calls.append(("settings", settings)),
        refresh_lint_colors=lambda: calls.append("lint_colors"),
        refresh_marker_colors=lambda: calls.append("marker_colors"),
        viewport=lambda: viewport,
        update=lambda: calls.append("editor"),
    )
    settings = MutableSettings()
    controller = WorkspaceController(
        MainWindowContext(SimpleNamespace(_settings=settings), settings, None, None)
    )

    controller._refresh_editor_settings(editor, refresh_theme_dependent_colors=True)

    assert calls == [
        ("settings", settings),
        "lint_colors",
        "marker_colors",
        "viewport",
        "editor",
    ]


def test_lint_delay_refresh_clamps_invalid_value_without_running_linter():
    settings = MutableSettings({"editor.lint_delay_ms": "bad"})
    intervals = []
    window = SimpleNamespace(
        _settings=settings,
        _lint_timer=SimpleNamespace(setInterval=intervals.append),
    )
    controller = WorkspaceController(MainWindowContext(window, settings, None, None))
    controller._pending_lint_setting_keys = {"editor.lint_delay_ms"}

    controller._flush_lint_settings_refresh()
    controller._flush_lint_settings_refresh()

    assert intervals == [1500]


def test_show_welcome_reuses_existing_tab_and_welcome_new_file(monkeypatch):
    from meadowpy.ui import welcome_widget

    class ExistingWelcome:
        def __init__(self):
            self.themes = []

        def apply_theme(self, *args):
            self.themes.append(args)

    monkeypatch.setattr(welcome_widget, "WelcomeWidget", ExistingWelcome)
    existing = ExistingWelcome()
    tabs = WorkspaceTabs([object(), existing])
    selected = []
    tabs.setCurrentIndex = selected.append
    tabs.new_tab = lambda: selected.append("new")
    tabs.close_welcome_tab = lambda: selected.append("closed")
    settings = FakeSettings()
    controller = WorkspaceController(
        MainWindowContext(SimpleNamespace(_settings=settings, _tab_manager=tabs), settings, None, None)
    )

    controller._show_welcome()
    controller._welcome_new_file()

    assert selected == [1, "closed", "new"]
    assert existing.themes == [("default_dark", "dark", "#2F7A44")]


def test_large_file_confirmation_builds_warning_and_returns_clicked_choice(
    monkeypatch, tmp_path
):
    class FakeBox:
        next_accept = True

        class Icon:
            Warning = object()

        class ButtonRole:
            AcceptRole = object()

        class StandardButton:
            Cancel = object()

        def __init__(self, parent):
            self.open_button = object()

        def setIcon(self, value):
            self.icon = value

        def setWindowTitle(self, value):
            self.title = value

        def setText(self, value):
            self.text = value

        def setInformativeText(self, value):
            self.info = value

        def addButton(self, value, role=None):
            return self.open_button if role is self.ButtonRole.AcceptRole else object()

        def setDefaultButton(self, value):
            self.default = value

        def setEscapeButton(self, value):
            self.escape = value

        def exec(self):
            return None

        def clickedButton(self):
            return self.open_button if self.next_accept else object()

    monkeypatch.setattr(workspace_module, "QMessageBox", FakeBox)
    controller = WorkspaceController(MainWindowContext(SimpleNamespace(), None, None, None))
    error = LargeFileError(str(tmp_path / "huge.py"), 12_000_000)
    assert controller._confirm_large_file_open(error) is True
    FakeBox.next_accept = False
    assert controller._confirm_large_file_open(error) is False


def test_open_action_reports_cancelled_large_file_and_retry_error(tmp_path):
    path = str(tmp_path / "huge.py")
    error = LargeFileError(path, 12_000_000)
    manager = SimpleNamespace(last_open_error=error, last_open_error_path=path)
    manager.open_file = lambda *args, **kwargs: None
    window = SimpleNamespace(_file_manager=manager, _tab_manager=WorkspaceTabs([]))
    controller = WorkspaceController(
        MainWindowContext(window, MutableSettings(), manager, None)
    )
    calls = []
    controller._confirm_large_file_open = lambda exc: False
    controller._show_large_file_cancelled = calls.append
    controller.action_open_file()
    assert calls == [path]

    controller._confirm_large_file_open = lambda exc: True
    controller._show_open_failed = lambda *args: calls.append(args)
    manager.last_open_error = error
    controller.action_open_file()
    assert calls[-1] == (path, error)


def test_reset_layout_covers_success_callback_and_failure_messages():
    settings = MutableSettings()
    status = SimpleNamespace(messages=[], show_message=lambda message: status.messages.append(message))
    callbacks = []
    window = SimpleNamespace(
        _settings=settings,
        _status_bar_manager=status,
        restoreState=lambda state: True,
        _refresh_dock_tab_bars=lambda: callbacks.append("refresh"),
    )
    controller = WorkspaceController(MainWindowContext(window, settings, None, None))
    controller.action_reset_layout()
    window.restoreState = lambda state: False
    controller.action_reset_layout()
    assert callbacks == ["refresh"]
    assert status.messages == ["Layout reset to default", "Could not reset layout"]


def test_navigation_and_open_failure_paths_handle_missing_results(monkeypatch, tmp_path):
    existing = tmp_path / "demo.py"
    existing.write_text("print('x')", encoding="utf-8")
    warnings = []
    monkeypatch.setattr(workspace_module.QMessageBox, "warning", lambda *args: warnings.append(args))
    tabs = WorkspaceTabs([])
    tabs.currentIndex = lambda: 0
    tabs.close_tab = lambda index: setattr(tabs, "closed", index)
    window = SimpleNamespace(_tab_manager=tabs)
    controller = WorkspaceController(
        MainWindowContext(window, MutableSettings(), None, None)
    )
    controller._read_editor_file = lambda path: None
    controller._on_explorer_file_selected(str(existing))
    controller._on_traceback_navigate(str(existing), 2)
    controller._on_search_navigate(str(existing), 2)
    controller.action_close_tab()
    controller._show_open_failed(None, OSError("bad file"))
    assert tabs.closed == 0
    assert warnings and "selected file" in warnings[-1][2]
