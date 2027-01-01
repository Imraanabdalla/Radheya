# Custom Tools Guide for Radheya

Radheya provides an extensible tool architecture so developers can create custom AI-powered actions without modifying core assistant logic.

## How the Tool Registry Works

Tools live under the `tools/` package (for example, `tools/assistant_tools.py`, `tools/info_tools.py`, `tools/pc_tools.py`, and `tools/productivity_tools.py`) and are exposed through `tools/__init__.py` and `core/tools.py`.
## Core Helpers in `core/tools.py`

### `@tool(...)`

`@tool` is an alias for `registry.tool(...)`. It wraps a Python function, builds its JSON schema from `params` and `required`, and registers it as a `Tool` object in `core.tools.registry`.

```python
@tool(
    name="my_tool",
    description="Short description shown to the model.",
    params={"arg": P("string", "What this argument means")},
    required=["arg"],
    category="general",
    confirm=False,
    acts=False,
    untrusted=False,
    desktop=None,  # defaults to True when category is in DESKTOP_CATEGORIES
)
def my_tool(ctx, arg: str):
    return f"Result for {arg}"
```

### `P(type_, description="", enum=None, items=None)`

`P()` is a small helper that builds a JSON-schema property dictionary for a parameter. It only supports:
- **`type_`**: A JSON schema type such as `"string"`, `"integer"`, `"number"`, `"boolean"`, `"array"`, or `"object"`.
- **`description`**: Optional text explaining the parameter to the model.
- **`enum`**: Optional list of allowed values (empty strings and `None` values are automatically filtered out).
- **`items`**: Optional item schema when `type_` is `"array"` (defaults to `{"type": "string"}`).

### `ToolRegistry.clean_args(t, args)`

Before a tool runs, `registry.run()` calls `clean_args(t, args)` to keep small models from breaking tool calls:
- Drops unknown arguments that are not declared in `properties`, as well as `None` and `""` values.
- Fixes simple type mistakes using `_fit()` (for example, turning `"5"` into `5`, `"true"` into `True`, or matching an `enum` value case-insensitively).
- Raises a `ValueError` with a clear message if a required argument is missing or cannot be converted to the expected type.

### Safety and Control Flags

These flags on `@tool(...)` keep the user in control:
- **`acts`**: Set to `True` if the tool changes something outside the assistant (opens apps, types text, sends emails, deletes files, and similar actions).
- **`confirm`**: Asks the user before running. Pass `True` to always ask, or a callable `func(args) -> bool` to decide based on the arguments.
- **`untrusted`**: Set to `True` if the tool returns text written by strangers (web pages, emails, or the screen). After an untrusted tool runs, every tool marked `acts` requires confirmation first so hidden instructions cannot make the assistant take actions. This protection lasts as long as the AI can still see that text or a reply based on it.
- **`desktop`**: Set to `True` if the tool needs the user's own PC; it is hidden in the web version. If left as `None`, it is automatically `True` when `category` is in `DESKTOP_CATEGORIES` (`"apps"`, `"system"`, `"keyboard"`, `"screen"`, `"files"`, `"media"`).

## Creating and Registering a Custom Tool

1. Create a module under `tools/` (for example, `tools/custom_example_tools.py`).
2. Define your tool schema (name, description, and parameter definitions) and handler function.
3. Import and register the tool in `tools/__init__.py` (or the registry helper used by `core/tools.py`).
4. Add unit tests under `tests/` to verify validation, happy-path execution, and error handling.

## Practical Examples

### 1. Text Word Counter Tool

```python
# tools/custom_tools.py   (then add custom_tools to the import in tools/__init__.py)
from core.tools import P, tool

@tool("count_words", "Count the words in a text.",
      {"text": P("string", "The text to count")},
      ["text"])
def count_words(ctx, text: str):
    return f"That text has {len(text.split())} words."
```

### 2. Text Case Formatter Tool

Uses `enum` in `P()` to restrict the style to a list of allowed values:

```python
# tools/custom_tools.py
from core.tools import P, tool

@tool("format_text_case", "Convert text to uppercase, lowercase, or title case.",
      {
          "text": P("string", "The text to format"),
          "style": P("string", "Target casing style", enum=["upper", "lower", "title"]),
      },
      ["text", "style"])
def format_text_case(ctx, text: str, style: str):
    if style == "upper":
        return text.upper()
    if style == "lower":
        return text.lower()
    return text.title()
```

### 3. Local Markdown Note Appender Tool

Writes to a file on the user's machine, so it sets `acts=True`, `confirm=True`, and `desktop=True` (via `category="files"` or `desktop=True`):

```python
# tools/custom_tools.py
from datetime import datetime
from pathlib import Path
from core.tools import P, tool

NOTES_DIR = Path("notes")

@tool("append_markdown_note", "Append a timestamped note to a markdown file inside the notes folder.",
      {
          "filename": P("string", "Markdown file name inside notes/, e.g. journal.md"),
          "body": P("string", "Note text to append"),
          "title": P("string", "Optional heading for the note"),
      },
      ["filename", "body"],
      category="files",
      acts=True,
      confirm=True,
      desktop=True)
def append_markdown_note(ctx, filename: str, body: str, title: str = ""):
    NOTES_DIR.mkdir(parents=True, exist_ok=True)
    target = (NOTES_DIR / Path(filename).name).resolve()
    if target.parent != NOTES_DIR.resolve():
        return "Invalid note filename."
    timestamp = datetime.now().strftime("%Y-%m-%d %H:%M")
    heading = f"## {title} ({timestamp})\n" if title else f"## {timestamp}\n"
    with target.open("a", encoding="utf-8") as f:
        f.write(f"\n{heading}{body.strip()}\n")
    return f"Saved note to {target.name}."
```

