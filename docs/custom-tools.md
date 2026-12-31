# Custom Tools Guide for Radheya

Radheya provides an extensible tool architecture so developers can create custom AI-powered actions without modifying core assistant logic.

## How the Tool Registry Works

Tools live under the `tools/` package (for example, `tools/assistant_tools.py`, `tools/info_tools.py`, `tools/pc_tools.py`, and `tools/productivity_tools.py`) and are exposed through `tools/__init__.py` and `core/tools.py`.

1. **Definition:** Each tool encapsulates a focused capability (metadata, parameter schema, and an execution handler).
2. **Registration:** Tools are registered into the tool registry during startup so both the router and LLM tool-calling layers can discover them.
3. **Validation & Dispatch:** When a model or router invokes a tool, arguments are validated against the declared parameter definitions before executing the handler and returning a structured result.

## Creating and Registering a Custom Tool

1. Create a module under `tools/` (for example, `tools/custom_example_tools.py`).
2. Define your tool schema (name, description, and parameter definitions) and handler function.
3. Import and register the tool in `tools/__init__.py` (or the registry helper used by `core/tools.py`).
4. Add unit tests under `tests/` to verify validation, happy-path execution, and error handling.

## Parameter Definitions and Validation

- **Types:** Use explicit JSON-compatible types (`string`, `integer`, `number`, `boolean`, `array`, `object`).
- **Required fields:** Mark mandatory inputs in `required` so missing arguments fail fast.
- **Defaults & bounds:** Provide safe defaults for optional flags and enforce constraints (enum values, string lengths, numeric ranges, path checks).
- **Error handling:** Return clear, non-sensitive error messages instead of raising unhandled tracebacks.

## Practical Examples

### 1. Text Word Counter Tool
- **Purpose:** Count words, characters, and estimated reading time for a snippet.
- **Parameters:** `text` (`string`, required), `include_spaces` (`boolean`, optional, default `false`).
- **Behavior:** Validates non-empty `text`, computes counts, and returns a JSON-serializable summary.

### 2. Unit Converter Wrapper Tool
- **Purpose:** Expose `utils/units.py` conversions as an AI-callable action.
- **Parameters:** `value` (`number`, required), `from_unit` (`string`, required), `to_unit` (`string`, required).
- **Behavior:** Rejects unsupported units cleanly and returns both the converted value and unit label.

### 3. Local Markdown Note Appender Tool
- **Purpose:** Append a timestamped note to a designated notes file inside an allow-listed directory.
- **Parameters:** `title` (`string`, optional), `body` (`string`, required).
- **Behavior:** Resolves and validates the target path to prevent traversal outside the workspace before appending.
