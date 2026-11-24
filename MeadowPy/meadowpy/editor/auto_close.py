"""Auto-closing brackets and quotes handler."""

from PyQt6.Qsci import QsciScintilla

from meadowpy.core.settings import Settings


class AutoCloseHandler:
    """Handles auto-insertion of closing brackets and quotes.

    - Type '(' -> inserts '()' with cursor between
    - Type ')' when ')' is at cursor -> skips over it
    - Backspace between a pair -> deletes both characters
    """

    PAIRS = {
        "(": ")",
        "[": "]",
        "{": "}",
        '"': '"',
        "'": "'",
    }
    OPENERS = {"(", "[", "{"}
    CLOSERS = {")", "]", "}"}
    QUOTES = {'"', "'"}

    def __init__(self, editor: QsciScintilla, settings: Settings):
        self._editor = editor
        self._settings = settings

    def handle_key(self, event) -> bool:
        """Process a key event. Returns True if handled."""
        if not self._settings.get("editor.auto_close_brackets"):
            return False

        char = event.text()
        if not char:
            return False

        # Don't auto-close if there's a selection
        if self._editor.hasSelectedText():
            return False

        line, col = self._editor.getCursorPosition()
        line_text = self._editor.text(line)
        # Strip trailing newline for length comparisons
        line_content = line_text.rstrip("\n\r")

        # Case 1: Typing a closing bracket that already exists at cursor -> skip over
        if char in self.CLOSERS:
            if col < len(line_content) and line_content[col] == char:
                self._editor.setCursorPosition(line, col + 1)
                return True

        # Case 2: Typing a quote
        if char in self.QUOTES:
            count_before = 0
            quote_context = None
            in_comment = False
            escaped = False
            prefix = line_content[:col]
            index = 0
            while index < len(prefix):
                previous_char = prefix[index]
                index += 1
                if escaped:
                    escaped = False
                elif previous_char == "\\":
                    escaped = True
                elif quote_context is not None:
                    if prefix.startswith(quote_context, index - 1):
                        if quote_context[0] == char:
                            count_before += len(quote_context)
                        index += len(quote_context) - 1
                        quote_context = None
                elif not in_comment and previous_char in self.QUOTES:
                    quote_context = previous_char
                    if prefix.startswith(previous_char * 3, index - 1):
                        quote_context *= 3
                    if previous_char == char:
                        count_before += len(quote_context)
                    index += len(quote_context) - 1
                elif previous_char == "#":
                    in_comment = True
                elif in_comment and previous_char == char:
                    # Preserve the existing quote-pair heuristic in comments.
                    count_before += 1

            # Escaped quotes and quotes inside the other string type are
            # literal text, not auto-close delimiters.
            if escaped or (quote_context and quote_context[0] != char):
                return False

            # Skip over if closing quote already at cursor
            if col < len(line_content) and line_content[col] == char:
                if count_before % 2 == 1:  # odd count = this is closing
                    self._editor.setCursorPosition(line, col + 1)
                    return True

            if count_before % 2 == 1:
                return False

            # Insert pair if next char is whitespace, EOL, or a closer
            next_char = line_content[col] if col < len(line_content) else ""
            if next_char == "" or next_char in " \t)]}:,;":
                self._editor.insert(char + char)
                self._editor.setCursorPosition(line, col + 1)
                return True

        # Case 3: Typing an opener -> insert pair
        if char in self.OPENERS:
            closing = self.PAIRS[char]
            self._editor.insert(char + closing)
            self._editor.setCursorPosition(line, col + 1)
            return True

        return False

    def handle_backspace(self) -> bool:
        """Delete both chars of an auto-inserted pair when backspacing between them."""
        if not self._settings.get("editor.auto_close_brackets"):
            return False

        # Don't handle if there's a selection
        if self._editor.hasSelectedText():
            return False

        line, col = self._editor.getCursorPosition()
        if col == 0:
            return False

        line_text = self._editor.text(line)
        line_content = line_text.rstrip("\n\r")

        if col > len(line_content):
            return False

        char_before = line_content[col - 1] if col > 0 else ""
        char_after = line_content[col] if col < len(line_content) else ""

        if char_before in self.PAIRS and self.PAIRS[char_before] == char_after:
            if char_before in self.QUOTES:
                prefix = line_content[: col - 1]
                backslashes = len(prefix) - len(prefix.rstrip("\\"))
                if backslashes % 2:
                    return False  # an escaped quote is not an opening delimiter
            # Delete both characters of the pair
            self._editor.setSelection(line, col - 1, line, col + 1)
            self._editor.removeSelectedText()
            return True

        return False
