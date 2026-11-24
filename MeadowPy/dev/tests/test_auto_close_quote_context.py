"""Quote delimiters inside the other string type are literal text."""

import pytest
from PyQt6.QtCore import QCoreApplication, QEvent
from PyQt6.QtTest import QTest

from meadowpy.core.settings import Settings
from meadowpy.editor.auto_close import AutoCloseHandler
from meadowpy.editor.code_editor import CodeEditor
from tests.helpers import DummyEditor, DummyKeyEvent


@pytest.mark.parametrize("quote, other", [("'", '"'), ('"', "'")])
@pytest.mark.parametrize("literal", ["quote", "escaped_quote"])
def test_quote_pair_after_other_string(tmp_path, quote, other, literal):
    embedded = quote if literal == "quote" else "\\" + quote
    prefix = other + "a" + embedded + "b" + other + " + "
    settings = Settings(tmp_path)
    editor = DummyEditor(prefix)
    editor.setCursorPosition(0, len(prefix))
    handler = AutoCloseHandler(editor, settings)

    assert handler.handle_key(DummyKeyEvent(quote)) is True
    assert editor.all_text() == prefix + quote * 2
    assert editor.getCursorPosition() == (0, len(prefix) + 1)
    assert handler.handle_key(DummyKeyEvent(quote)) is True
    assert editor.all_text() == prefix + quote * 2
    assert editor.getCursorPosition() == (0, len(prefix) + 2)


@pytest.mark.parametrize("quote, other", [("'", '"'), ('"', "'")])
@pytest.mark.parametrize("next_char", [" ", ")", ""])
def test_quote_inside_other_string_is_literal(
    tmp_path, quote, other, next_char
):
    prefix = other + "hello"
    original = prefix + next_char
    settings = Settings(tmp_path)
    editor = DummyEditor(original)
    editor.setCursorPosition(0, len(prefix))
    handler = AutoCloseHandler(editor, settings)

    assert handler.handle_key(DummyKeyEvent(quote)) is False
    assert editor.all_text() == original
    assert editor.getCursorPosition() == (0, len(prefix))


@pytest.mark.parametrize("quote, other", [("'", '"'), ('"', "'")])
def test_typing_quote_pair_after_other_string(qapp, tmp_path, quote, other):
    settings = Settings(tmp_path)
    settings.set("editor.auto_complete", False)
    editor = CodeEditor(settings)
    prefix = other + "a" + quote + "b" + other + " + "
    try:
        editor.setText(prefix)
        editor.setCursorPosition(0, len(prefix))

        QTest.keyClicks(editor, quote)

        assert editor.text() == prefix + quote * 2
        assert editor.getCursorPosition() == (0, len(prefix) + 1)
        QTest.keyClicks(editor, "value" + quote)
        assert editor.text() == prefix + quote + "value" + quote
        assert editor.getCursorPosition() == (0, len(prefix) + 7)
    finally:
        editor.close()
        editor.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        qapp.processEvents()


@pytest.mark.parametrize("quote, other", [("'", '"'), ('"', "'")])
@pytest.mark.parametrize("embedded_kind", ["same", "other", "escaped"])
def test_quote_pair_after_triple_quoted_string(
    tmp_path, quote, other, embedded_kind
):
    embedded = {"same": other, "other": quote, "escaped": "\\" + other}[
        embedded_kind
    ]
    prefix = other * 3 + "a" + embedded + "b" + other * 3 + " + "
    editor = DummyEditor(prefix)
    editor.setCursorPosition(0, len(prefix))
    handler = AutoCloseHandler(editor, Settings(tmp_path))

    assert handler.handle_key(DummyKeyEvent(quote)) is True
    assert editor.all_text() == prefix + quote * 2
    assert editor.getCursorPosition() == (0, len(prefix) + 1)


@pytest.mark.parametrize("quote, other", [("'", '"'), ('"', "'")])
@pytest.mark.parametrize("prefix_kind", ["plain", "opposite", "same"])
def test_quote_pairing_in_comments_keeps_existing_behavior(
    tmp_path, quote, other, prefix_kind
):
    prefix = {"plain": "# note ", "opposite": "# a" + other + "b ",
              "same": "# a" + quote + "b "}[prefix_kind]
    editor = DummyEditor(prefix)
    editor.setCursorPosition(0, len(prefix))
    handler = AutoCloseHandler(editor, Settings(tmp_path))
    paired = prefix_kind != "same"

    assert handler.handle_key(DummyKeyEvent(quote)) is paired
    assert editor.all_text() == prefix + (quote * 2 if paired else "")
    assert editor.getCursorPosition() == (0, len(prefix) + int(paired))


@pytest.mark.parametrize("quote, other", [("'", '"'), ('"', "'")])
def test_typing_literal_quote_inside_other_string(
    qapp, tmp_path, quote, other
):
    settings = Settings(tmp_path)
    settings.set("editor.auto_complete", False)
    editor = CodeEditor(settings)
    original = other + "hello " + other
    try:
        editor.setText(original)
        editor.setCursorPosition(0, 6)
        editor.show()
        qapp.processEvents()

        QTest.keyClicks(editor, quote)

        assert editor.text() == other + "hello" + quote + " " + other
        assert editor.getCursorPosition() == (0, 7)
        editor.undo()
        assert editor.text() == original
    finally:
        editor.close()
        editor.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        qapp.processEvents()
