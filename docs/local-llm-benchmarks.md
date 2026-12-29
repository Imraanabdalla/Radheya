# Local Ollama benchmarks for Radheya v2.2.0

**December 28, 2026 · Simulated editor on macOS · One run per case per configuration**

In `llm` mode, Qwen completed all seven tasks. Llama completed six and had a shorter
median response time (0.96 s versus 5.05 s). The difference came down to one
save. Llama reported success, but the saved file differed from the editor buffer
and the simulated Save As dialog was still open.

For short commands like opening Notepad or typing a phrase, the built-in rules
completed all three tasks without a model. For commands that save files, check
the file contents before relying on the assistant's reply.

## Results

| Model | Mode | Completed | Correct tool path | Both | Cases calling Ollama | Median when called |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| None | Rules only | 3/7 | 3/7 | 3/7 | 0/7 | — |
| `qwen3:8b` | hybrid | 6/7 | 6/7 | 5/7 | 6/7 | 7.99 s |
| `qwen3:8b` | llm | 7/7 | 7/7 | 7/7 | 7/7 | 5.05 s |
| `llama3.1:8b` | hybrid | 5/7 | 6/7 | 5/7 | 6/7 | 1.24 s |
| `llama3.1:8b` | llm | 6/7 | 5/7 | 5/7 | 7/7 | 0.96 s |

- **Completed** means the editor or file passed the checks below. A retry can still succeed.
- **Correct tool path** means the calls followed an allowed sequence, all were accepted
  and the filename matched where required. A correct sequence can still write the wrong text.
- **Both** counts cases that met both conditions. For example, Qwen retried a rejected
  save in hybrid mode and produced the right file. Only the completion column credits it.
- **Median** measures elapsed time from entering `Assistant._process` to the final
  reply, including tool calls and cold loads. Fixture setup and independent file
  verification are outside that interval. The rules handled `open_control` in both
  hybrid runs, so those two fast results are excluded from the latency medians.

## Commands and checks

| Case | Exact prompt |
| --- | --- |
| `open_control` | open notepad |
| `type_hello` | open notepad and type hello |
| `type_variant` | Open Notepad, then type blue sky |
| `save_test` | write hello in a file called test.txt and save it |
| `save_variant` | Save the text blue sky in a file named sky.txt |
| `leave_application` | Open Notepad, write a short leave application, and save it. |
| `leave_named` | Open Notepad, type a short leave application, and save it as leave.txt. |

Each case started with empty history and a new temporary directory. The harness used
[Radheya's routing code](https://github.com/Owskar/Radheya/blob/9373797fd59db203f05b810c712b9d569c760cd6/core/assistant.py)
and [model client](https://github.com/Owskar/Radheya/blob/9373797fd59db203f05b810c712b9d569c760cd6/llm/openai_compat.py).
It exposed only `open_app`, `type_text`, `press_keys` and `save_text_file`.
Editor state and keyboard actions were simulated. Saves created **real temporary files** which the harness reopened and read as UTF-8.

- **Open and type** required an empty or exact requested buffer, respectively, and no file.
- **Named text saves** required exactly one new file with the requested name and text.
  Both models passed these two cases in both modes.
- **Leave applications** required matching editor and file contents, the specified
  filename if given, and a 10–180 word letter with a leave phrase, request wording
  and a greeting or closing. This simple test can miss valid wording or accept a poorly written letter.

Every case required the dialog to be closed. In hybrid mode Llama only opened
Notepad for `leave_application`. In `llm` mode it created a file but failed the
content check. On the separate `leave.txt` prompt, Llama completed the task
in `llm` mode after two rejected keyboard actions.

## Setup and limits

The machine was an Apple M5 Max with 18 CPU cores, 40 GPU cores and 64 GB of unified
memory running macOS 26.6.2. The run used Python 3.13.5, Requests 2.32.5 and
Ollama 0.40.26 with one loaded model at a time and a 16,384-token context.
Both models used `Q4_K_M` quantization.

| Model | Parameters | Stored size | Loaded size reported by Ollama |
| --- | ---: | ---: | ---: |
| `qwen3:8b` | 8.2B | 5.23 GB | 6.99 GB |
| `llama3.1:8b` | 8.0B | 4.92 GB | 7.01 GB |

These are decimal GB on this machine. They do not establish minimum hardware
requirements. The seven prompts and single trials cannot establish reliability
or tail latency. Windows focus, keyboard behavior and native Notepad dialogs still
need a separate check.

## Verify the recorded run

[Inspect all 35 trials](notepad-v2.2.0.csv) or download the
[original runner, raw measurements and model digests](https://github.com/user-attachments/files/36946572/radheya-notepad-v1.zip)
from [the benchmark discussion](https://github.com/Owskar/Radheya/issues/8#issuecomment-8167284408).
The exact source revision was [9373797](https://github.com/Owskar/Radheya/tree/9373797fd59db203f05b810c712b9d569c760cd6).
It reported v2.2.0. The changes since the v2.2.0 tag at that point were limited to
documentation and GitHub configuration.

After extracting the archive, follow its README for dependencies. From the
`radheya-experiment` directory, check the stored results without invoking a model:

```sh
python verify_results.py results.json
```

Expect 35 checked outcomes and five summaries. The archived runner pins the source
it used. For a new comparison, record the new release and model versions separately.
