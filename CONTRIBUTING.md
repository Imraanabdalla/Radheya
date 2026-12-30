# Contributing to Radheya

Bug reports, ideas and pull requests are welcome.

## Set up

You need Python 3.12 (3.11 and 3.13 work too). Python 3.14 and newer do not work yet, because some voice packages are missing there.

### Windows

```bash
git clone https://github.com/Owskar/Radheya.git
cd Radheya
py -3.12 -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt -c requirements.lock
copy .env.example .env
python main.py
```

### Linux and macOS

On Linux, install the microphone library first (`portaudio19-dev` on Debian/Ubuntu). On macOS, use Homebrew: `brew install portaudio`. The README has the same instructions.

```bash
git clone https://github.com/Owskar/Radheya.git
cd Radheya
python3.12 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt -c requirements.lock
cp .env.example .env
python main.py
```

`requirements.lock` was made on Windows. If `pip install -r requirements.txt -c requirements.lock` fails on your system, install without the `-c requirements.lock` constraint and tell us which package versions worked in your pull request.

You don't need an AI key to run the tests or to use the built-in commands.

## Run the tests

```bash
python tests/run_all.py
```

The tests need no microphone, API keys or internet, and they never touch your own `.env` or data.
The web version's tests are skipped unless its packages are installed. Use a separate environment for them:

Windows:

```bash
py -3.12 -m venv .venv-server
.venv-server\Scripts\activate
pip install -r requirements-server.txt -c requirements-server.lock
python tests/run_all.py
```

Linux and macOS:

```bash
python3.12 -m venv .venv-server
source .venv-server/bin/activate
pip install -r requirements-server.txt -c requirements-server.lock
python tests/run_all.py
```

GitHub runs both sets on every push and pull request.


### Coverage

Coverage is optional for local development. From the project root:

```bash
python -m pip install -r requirements-coverage.txt
python tests/run_all.py --coverage
```

To measure only the web tests, use `python tests/run_all.py --coverage --pattern test_server.py`.
The runner combines separately collected process data, prints a branch-aware summary, and writes HTML and XML reports into a fresh directory under `coverage-reports/`. Open the reported `html/index.html` to see missed lines, including modules never imported. Fully skipped test files are marked SKIP; partially skipped files are marked ok+SKIP. Test failures still produce a nonzero exit; no coverage minimum applies yet.

The Windows desktop and Linux web actions upload their reports separately: differences in source coverage and platform-specific skips are expected. The raw coverage data is also included for optional cross-platform evaluation; relative source paths are recorded from the project root. Do not compare branch percentage against line-only coverage.

## Where things are

| Folder | What belongs there |
|---|---|
| `tools/` | Actions the assistant can carry out |
| `core/router.py` | Commands that work without AI |
| `llm/` | AI providers |
| `services/` | Speech, apps, files, e-mail, media and system functions |
| `ui/` and `server/` | Desktop window and web version |

[How Radheya works](docs/how-it-works.md) follows a message through the code and shows which file to open for which change.

A new action is the easiest first contribution. The README shows [how to add one in 10 lines](README.md#add-your-own-command-in-10-lines).

## Pull requests

1. Create a branch from `main`.
2. Keep each pull request to one change, and add a test for it.
3. Make sure the tests pass.
4. Write commit messages that say what changed, for example `Add a tool that empties the Recycle Bin`.

Please also check that:

- anything that sends, deletes or shuts something down asks the user first
- **no API keys, passwords, personal data or `.env` files are included**, also not in screenshots or logs
