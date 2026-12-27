# Contributing to Radheya

Bug reports, ideas and pull requests are welcome.

## Set up

You need Python 3.12 (3.11 and 3.13 work too).

```bash
git clone https://github.com/Owskar/Radheya.git
cd Radheya
py -3.12 -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt -c requirements.lock
copy .env.example .env
python main.py
```

You don't need an AI key to run the tests or to use the built-in commands.

## Run the tests

```bash
python tests/run_all.py
```

The tests need no microphone, API keys or internet, and they never touch your own `.env` or data.
The web version's tests are skipped unless its packages are installed. Use a separate environment for them:

```bash
py -3.12 -m venv .venv-server
.venv-server\Scripts\activate
pip install -r requirements-server.txt -c requirements-server.lock
python tests/run_all.py
```

GitHub runs both sets on every push and pull request.

## Where things are

| Folder | What belongs there |
|---|---|
| `tools/` | Actions the assistant can carry out |
| `core/router.py` | Commands that work without AI |
| `llm/` | AI providers |
| `services/` | Speech, apps, files, e-mail, media and system functions |
| `ui/` and `server/` | Desktop window and web version |

A new action is the easiest first contribution. The README shows [how to add one in 10 lines](README.md#add-your-own-command-in-10-lines).

## Pull requests

1. Create a branch from `main`.
2. Keep each pull request to one change, and add a test for it.
3. Make sure the tests pass.
4. Write commit messages that say what changed, for example `Add a tool that empties the Recycle Bin`.

Please also check that:

- anything that sends, deletes or shuts something down asks the user first
- **no API keys, passwords, personal data or `.env` files are included**, also not in screenshots or logs
