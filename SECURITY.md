# Security policy

Radheya can open programs, type, send e-mail and delete files, so security problems matter here.

## Report a problem

Please **don't open a public issue** for a security problem.
[Report it privately on GitHub](https://github.com/Owskar/Radheya/security/advisories/new) instead, and include:

- what an attacker could do
- the steps to reproduce it
- your Radheya version, and whether you use the desktop app or the web version

Please don't include real API keys, passwords or personal data.

## Supported versions

Fixes go into the latest release and the `main` branch.

## What counts

For example:

- a risky action (sending, deleting, shutting down, running a program file) that happens without the user's "yes"
- text in a web page, e-mail, file or on the screen that makes Radheya act on its own
- getting into the web version without the token, or from another website
- API keys, passwords or private data that end up in logs, the database or replies

These are not vulnerabilities by themselves:

- actions without a question after the user has turned off `CONFIRM_SENSITIVE`
- wrong or strange answers of an AI model that don't lead to an action
