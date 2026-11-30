![agentflow banner](banner.svg)

# agentflow

**A YAML-defined AI agent workflow runner — standard library only, no third-party dependencies.**

Define a multi-step automation in a YAML file — fetch a URL, ask an LLM, write a file, run an allowlisted command, summarise text, branch on a condition — and run it with one command. Bring your own API key for a real provider, or run fully offline with the built-in deterministic mock provider.

> **Name note:** an unrelated multi-agent framework called AgentFlow exists on PyPI (`gittielabs-agentflow`). This project is not affiliated with it — it is a small, independent, stdlib-only workflow runner by Lavish Gangwar.

## Quick start

```bash
pip install .
# or, without installing:
python3 -m agentflow run examples/daily-security-digest.yaml
```

Requires Python 3.11+.

## Usage

```bash
agentflow run workflow.yaml            # run a workflow
agentflow run --dry-run workflow.yaml  # print what would run, run nothing
agentflow validate workflow.yaml       # check a workflow without running it
agentflow list-providers               # show the available LLM providers
```

### Example run (real output, mock provider, offline)

```bash
$ agentflow run examples/daily-security-digest.yaml
agentflow 0.1.0 — running workflow 'daily-security-digest'
provider: mock
[✓] headlines (read_file): ok
[✓] check (condition): ok
[✓] digest (summarize): ok
      [mock provider — offline, no API key used]
      Summary: Summarise the following text in at most 5 short bullet points. ...
[✓] save (write_file): ok
      /tmp/af-demo/digest.md
[✓] announce (run_command): ok
      digest written to digest.md

done: workflow 'daily-security-digest' completed (5 steps)
```

The run writes `digest.md`:

```markdown
# Daily Security Digest — cybersecurity

[mock provider — offline, no API key used]
Summary: Summarise the following text in at most 5 short bullet points. Keep only the key facts. CVE-2026-1042: Critical RCE in E...
```

With a real provider (`openai` or `gemini`) and an API key set, the same workflow produces a real summary instead of the deterministic mock text.

### Dry run

```bash
$ agentflow run --dry-run examples/daily-security-digest.yaml
agentflow 0.1.0 — running workflow 'daily-security-digest' (dry run -- nothing will execute)
provider: mock
[·] headlines (read_file): dry-run — read examples/sample-headlines.txt
[·] check (condition): dry-run — evaluate 'steps.headlines.output contains "CVE"'
[·] digest (summarize): dry-run — summarise input with the LLM provider
[·] save (write_file): dry-run — write digest.md
[·] announce (run_command): dry-run — run echo digest written to digest.md
done: workflow 'daily-security-digest' completed (5 steps)
```

## Workflow format

```yaml
name: daily-security-digest
description: Read today's security headlines and write a short digest.
provider:
  name: mock            # mock | openai | gemini
vars:
  topic: cybersecurity
allow_commands: [echo]  # the ONLY commands run_command may execute
steps:
  - id: headlines
    type: read_file
    path: examples/sample-headlines.txt
  - id: check
    type: condition
    expression: steps.headlines.output contains "CVE"
  - id: digest
    type: summarize
    input: "{{steps.headlines.output}}"
    max_lines: 5
    when: steps.check.result == true
  - id: save
    type: write_file
    path: digest.md
    content: |
      # Daily Security Digest — {{vars.topic}}

      {{steps.digest.output}}
  - id: announce
    type: run_command
    command: [echo, "digest written to digest.md"]
```

### Step types

| Type | What it does | Key fields |
| --- | --- | --- |
| `fetch_url` | HTTP GET with timeout; exposes `status`, `body`, `output` | `url`, `headers` |
| `llm` | Sends a rendered prompt to the provider; exposes `output` | `prompt`, `model` |
| `summarize` | Asks the provider to summarise text in N bullet points | `input`, `max_lines` |
| `read_file` | Reads a file inside the working directory | `path` |
| `write_file` | Writes rendered content inside the working directory | `path`, `content` |
| `run_command` | Runs an allowlisted command, no shell | `command` |
| `condition` | Evaluates a `when:`-style expression, exposes `result` | `expression` |

Every step accepts `timeout` (seconds, default 30, max 300) and `when:` (a condition expression; the step is skipped when it is false). Steps reference earlier outputs with `{{steps.<id>.output}}` (or `.body` / `.status` for `fetch_url`, `.result` for `condition`) and workflow variables with `{{vars.<name>}}`. A missing variable is an error, never a silent empty string.

### Conditions

A small, safe expression language — no `eval()`, no function calls:

```
steps.fetch.status == 200
steps.fetch.body contains "CVE"
steps.fetch.body not contains "RCE"
steps.check.result == true and vars.env == 'prod'
(steps.fetch.status == 404 or steps.fetch.status == 200) and not steps.flag.result
```

Supported: `==  !=  <  <=  >  >=`, `contains` / `not contains`, `and` / `or` / `not`, parentheses, string/number/boolean literals, dotted variable paths.

### YAML support

agentflow ships its own small YAML subset parser (no PyYAML dependency): nested mappings and sequences, quoted scalars, block scalars (`|` / `>` with chomping), flow lists/maps, comments, and basic scalar typing. Anything outside the subset fails validation with a line number instead of being mis-parsed.

## Providers

| Provider | How it works | Key |
| --- | --- | --- |
| `mock` | Deterministic, offline. Same prompt → same output. Used by tests and examples. | none |
| `openai` | Any OpenAI-compatible `/chat/completions` endpoint (`base_url` configurable, e.g. a local Ollama server). | env var named by `api_key_env` (default `OPENAI_API_KEY`) |
| `gemini` | Google Gemini `generateContent` REST API. | env var named by `api_key_env` (default `GEMINI_API_KEY`) |

```yaml
provider:
  name: openai
  model: gpt-4o-mini
  base_url: https://api.openai.com/v1
  api_key_env: OPENAI_API_KEY
  timeout: 60
```

```bash
export OPENAI_API_KEY="sk-..."
agentflow run my-workflow.yaml
```

Keys are **never** read from the workflow file — only the *name* of the environment variable is. A workflow that contains `api_key:` is rejected at validation time, so a key can never leak into a committed file.

## Safety model

This is the core of the project, not a footnote:

- **`run_command` allowlist** — a command runs only if its first word is listed in the workflow file's `allow_commands`. Anything else is rejected before execution.
- **No shell, ever** — commands run with `shell=False`; `;`, `&&`, `|` and friends are plain arguments, never separators.
- **File sandbox** — `read_file` / `write_file` accept only relative paths inside the current working directory. Absolute paths and `..` escapes are rejected.
- **Per-step timeouts** — default 30s, max 300s; a hanging step is killed and reported as failed.
- **Fail fast** — the whole workflow is validated before anything runs; the first failed step stops the run.
- **`--dry-run`** — prints exactly what would run (URLs, paths, commands) without touching the network, the filesystem, or the LLM.
- **Safe conditions** — `when:` expressions can only read values, never execute code.
- **No secrets in files** — API keys come from environment variables only (see above).

## Examples

Both run fully offline with the mock provider:

- `examples/daily-security-digest.yaml` — read sample security headlines, check they mention a CVE, summarise them, write `digest.md`.
- `examples/readme-summarizer.yaml` — read this repo's `README.md`, summarise it, write `README-summary.md`.

The digest example reads `examples/sample-headlines.txt` by default; swap the `read_file` step for a `fetch_url` step (e.g. a CISA news feed) and set `provider.name` to `openai` or `gemini` for the live version.

## Development

```bash
python3 -m unittest discover -s tests -v
```

## Verified status

- **Tests: 96 passing / 96 total** (`python3 -m unittest discover -s tests`), verified 2026-11-30 on Python 3.12.3.
- Covers: YAML parsing, template rendering, condition expressions, workflow validation, all three providers (mock end-to-end; openai/gemini key handling and response parsing), runner end-to-end runs against a local HTTP server, safety blocks (disallowed command, path escapes, failing commands), dry-run, and the CLI.
- **No invented numbers:** this repo has no users, stars, or downloads yet — the only numbers here are the test counts above, which were actually run.

## License

MIT — see [LICENSE](LICENSE).
