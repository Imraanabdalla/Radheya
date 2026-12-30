# How Radheya works

A short tour for contributors: what happens to a message, and which file to open for the change you want to make.

## What happens to a message

Everything you say or type ends up in `Assistant.handle()` in [`core/assistant.py`](../core/assistant.py).

1. **Stop words first.** "stop" interrupts the speech and the current request.
2. **Yes or no.** If Radheya is waiting for a confirmation, the answer is used for that. Anything else counts as a new request, and the old question is dropped.
3. **The offline router.** `match()` in [`core/router.py`](../core/router.py) compares the text with fixed patterns. It returns a `Route` (a tool and its arguments), or `None`. This takes no internet and no AI.
4. **The AI.** If the router has no answer, the model you chose gets the message, the recent chat and the list of tools. It can call several tools in a row.
5. **The tool runs.** Both ways end in the same registry in [`core/tools.py`](../core/tools.py). It checks the arguments and runs the function.
6. **The reply** is shown, spoken and saved in SQLite.

The setting `routing_mode` changes steps 3 and 4:

| Mode | Router | AI |
|---|---|---|
| `hybrid` (default) | Yes, first | For everything else |
| `llm` | Only if no AI is available, or it fails | Decides everything |
| `rules` | Yes | Never |

A route with `llm_preferred=True` goes to the AI when one is available, because the AI words it better. An e-mail is an example.

## When is a reminder delivered?

The scheduler saves the chat message and completes the reminder (or moves it to its next date) in one SQLite transaction. If the app stops before the commit, the reminder is still due. Notifications and speech run afterwards, so a speaker failure cannot add a second copy to the chat.

If saving the message fails, the scheduler retries after 5 seconds and then after another 15 seconds. The retry time survives a restart. After three failed attempts the reminders list shows the failed occurrence until you dismiss it. A repeating reminder keeps its original schedule for the next occurrence.

## When does Radheya ask first?

Tools carry flags. They are described at the top of [`core/tools.py`](../core/tools.py).

| Flag | Meaning |
|---|---|
| `confirm` | Always ask, or let a function decide from the arguments |
| `acts` | It changes something outside the assistant |
| `untrusted` | Its result contains text written by strangers, such as a web page or an e-mail |
| `desktop` | It needs the user's own PC, so the web version hides it |

After an `untrusted` tool, every `acts` tool that the AI chooses needs a yes. A sentence hidden in a web page can't make Radheya do something by itself. **When you add a tool, set these flags carefully.**

## I want to change…

| What | Open | Tests |
|---|---|---|
| A command that works without AI | `core/router.py` | `tests/test_core.py` |
| Dates and times in reminders | `core/timeparse.py` | `tests/test_core.py` |
| Units and currency names | `utils/units.py` | `tests/test_core.py` |
| What a tool does | `tools/` for the action, `services/` for the work behind it | `tests/test_services.py`, `tests/test_assistant.py` |
| Confirmations, or how a request runs | `core/assistant.py` | `tests/test_assistant.py` |
| What is saved | `core/memory.py` | `tests/test_core.py`, `tests/test_assistant.py` |
| An AI provider | `llm/` | `tests/test_providers.py` |
| The desktop window | `ui/` | `tests/test_ui.py` |
| The web version | `server/app.py`, `server/static/` | `tests/test_server.py` |
| A setting | `config/settings.py` | `tests/test_core.py` |

## Add an offline command

Suppose the tool already exists, and you only want Radheya to understand another sentence.

1. **See what happens now.** From the project folder:

   ```bash
   python -c "from core.router import match; print(match('volume up'))"
   ```

   `Route(...)` means it is understood. `None` means it isn't.
2. **Find the pattern** for that tool in `core/router.py`, and extend it. `t` is the text in small letters, and `raw` is the original text. Use `raw` when capital letters matter, as in notes and names.
3. **Keep it narrow.** The patterns use `re.fullmatch`, so the whole sentence has to fit. That is on purpose: "start writing an essay about dogs" is a wish for the AI, not an app to start. The order matters too, because the first match wins.
4. **Add a test** to `RouterTests` in `tests/test_core.py`. Add a sentence that must *not* match as well.
5. **Add the command** to [`docs/commands.md`](commands.md). `tests/test_docs.py` checks that page.
6. **Run everything:**

   ```bash
   python tests/run_all.py
   python -m benchmarks.router --out router-results
   ```

To add a new action instead, see [Add your own command in 10 lines](../README.md#add-your-own-command-in-10-lines).

## Good to know

- **No AI key is needed** to develop or test. Set `ROUTING_MODE=rules` in `.env` to use only the router.
- **Tests never touch your data.** `tests/helpers.py` gives them a temporary folder and ignores your `.env`.
- **The clock:** `parse_when()` takes a `now` argument, so a test can use a fixed time.
- **Your own data** is in `data/`: the database, the logs and screenshots. Git ignores that folder.
