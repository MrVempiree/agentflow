# Security Policy

## Reporting a vulnerability

If you find a security issue in agentflow, please report it privately — do **not** open a public GitHub issue for it.

- Email: **mrvempiree@gmail.com** with the subject `[agentflow] Security report`
- Include: what the issue is, steps to reproduce, and the impact you think it has.
- You will get an acknowledgement, and a fix (or a plan for one) as soon as it can be verified.

## Scope

In scope: the runner's safety model (`run_command` allowlist, file sandbox, timeouts), the workflow parser/validator, the condition evaluator, and the provider integrations.

## Rules for testing

- Test against your own workflows and your own local HTTP servers only.
- Do not run workflows against other people's systems, and do not use agentflow to automate attacks.
- `fetch_url` only performs GET requests; there is no step type that sends credentials or state-changing requests.

## API keys

**Never put an API key in a workflow file.** Keys are supplied only through environment variables (named by `api_key_env` in the workflow's `provider:` block). agentflow rejects any workflow that contains an `api_key` / `key` field in its provider block, precisely so a key can never be committed to git by accident. If you ever paste a key into a workflow file, rotate it immediately.
