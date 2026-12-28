# 2. Keeping secrets safe and people in control

Date: 2026-12-27

## Options

- Secrets in a `.env` file, the macOS Keychain or a hosted secret manager
- Approvals through written rules only, or enforced by tools

## Choice

Secrets live in a `.env` file that Git ignores. gitleaks checks each commit and, in CI, the whole history. Coding agents are blocked from reading `.env`. A hook asks a person before merges, pushes to main, schema changes, the full data load and deployment.

## Why

The repo is public, so a leaked key is found within minutes. `.env` is simple and works with Docker Compose. Written rules can be forgotten, while a hook runs every time.

## Consequences

- The hook catches mistakes, not a determined attacker: a script can still read files. Branch protection on GitHub is the real guard for main.
- The hook works when Claude Code runs on the Mac. Cloud project threads don't load it.
- Company use later needs a real secret manager.
