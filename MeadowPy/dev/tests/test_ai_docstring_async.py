"""Regression coverage for inserting generated async-function docstrings."""

import ast

import pytest
from PyQt6.QtCore import QCoreApplication, QEvent

from meadowpy.core.settings import Settings
from meadowpy.editor.code_editor import CodeEditor
from tests.test_ai_assistant_controller import make_controller


@pytest.mark.parametrize(
    "header",
    ["def\tfetch(self):", "async\tdef\tfetch(self):", "class\tInner:"],
)
def test_generate_docstring_targets_tab_separated_declaration(
    qapp, tmp_path, header
):
    editor = CodeEditor(Settings(tmp_path))
    declaration = f"    {header}\n        pass"
    try:
        editor.setText(f"class Outer:\n{declaration}")
        code, insert_line = editor._find_enclosing_def(2)
        assert (code, insert_line) == (declaration, 2)

        controller, _ = make_controller(editor)
        controller._on_ai_docstring_requested(code, insert_line)
        controller._on_code_insert_requested('"""Inner documentation."""')

        outer = ast.parse(editor.text()).body[0]
        assert ast.get_docstring(outer) is None
        assert ast.get_docstring(outer.body[0]) == "Inner documentation."
    finally:
        editor.close()
        editor.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        qapp.processEvents()


@pytest.mark.parametrize("indent", ["  ", "\t"], ids=["two-spaces", "tab"])
def test_generated_docstring_uses_existing_body_indent(qapp, tmp_path, indent):
    editor = CodeEditor(Settings(tmp_path))
    try:
        editor.setText(f"def fetch():\n\n# Body follows.\n{indent}return 1\n")
        code, insert_line = editor._find_enclosing_def(0)
        controller, _ = make_controller(editor)
        controller._on_ai_docstring_requested(code, insert_line)
        controller._on_code_insert_requested('"""Fetch a value."""')

        function = ast.parse(editor.text()).body[0]
        assert ast.get_docstring(function) == "Fetch a value."
        assert isinstance(function.body[1], ast.Return)
        assert editor.text(1) == f'{indent}"""Fetch a value."""\n'
    finally:
        editor.close()
        editor.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        qapp.processEvents()


@pytest.mark.parametrize("keyword", ["def", "async def"])
@pytest.mark.parametrize(
    ("prefix", "indent"),
    [("", ""), ("class Client:\n", "    "), ("def outer():\n", "    ")],
    ids=["function", "method", "nested-function"],
)
@pytest.mark.parametrize("fenced", [False, True], ids=["bare", "fenced"])
def test_generated_docstring_is_indented_inside_function(
    qapp, tmp_path, keyword, prefix, indent, fenced
):
    editor = CodeEditor(Settings(tmp_path))
    original = f"{prefix}{indent}{keyword} fetch():\n{indent}    return 1\n"
    try:
        editor.setText(original)
        definition_line = prefix.count("\n")
        code, insert_line = editor._find_enclosing_def(definition_line + 1)
        controller, window = make_controller(editor)
        controller._on_ai_docstring_requested(code, insert_line)
        assert editor.getCursorPosition() == (insert_line, 0)
        assert len(window._ai_chat_panel.prompts) == 1

        response = '"""Fetch a value."""'
        if fenced:
            response = f"```python\n{response}\n```"
        controller._on_code_insert_requested(response)

        expected = (
            f"{prefix}{indent}{keyword} fetch():\n"
            f'{indent}    """Fetch a value."""\n'
            f"{indent}    return 1\n"
        )
        assert editor.text() == expected
        tree = ast.parse(editor.text())
        function = next(
            node for node in ast.walk(tree)
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
            and node.name == "fetch"
        )
        assert ast.get_docstring(function) == "Fetch a value."
        assert isinstance(function.body[-1], ast.Return)
    finally:
        editor.close()
        editor.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        qapp.processEvents()
