# Upstream Patches

[![Synthetic patch queue](https://github.com/axisrow/upstream-patches/actions/workflows/synthetic-pilot.yml/badge.svg)](https://github.com/axisrow/upstream-patches/actions/workflows/synthetic-pilot.yml)

**Status: synthetic proof of concept only.** Not an official Codex release, no actual upstream patch applied.

Purpose: validate the mechanical workflow for maintaining an independent patch queue over a tagged upstream source. This pilot uses a disposable, synthetic calculator project; no code or binary from OpenAI Codex is modified, and fake-0.181.0 is a fixture label only.

## Run

Requirements: Python 3.11+ and Git. No other dependencies. From the extracted directory:

```sh
python3 test_pilot.py
```

`test_pilot.py` creates temporary repositories and genuine Git commits/tags, generates a `git format-patch`, invokes the runner on each source revision, and writes `report.json`. The fixture upstream URL is deliberately under `example.invalid` and cannot be mistaken for a real issue. Real patch intake must require a verified public upstream repro and a regression test; this prototype does not accept real manifests or implement the production build.

## State machine

- Fresh upstream PASS: retire our patch, keep the test.
- Recognized regression FAIL: apply `git am --3way`, require PASS afterward.
- Conflicting patch or unrecognized test failure: BLOCKED, no publication.
- Final tree: rerun all regressions; then atomically place the synthetic tar and receipt in the state directory.
- Identical input SHA + manifest + test/patch/runner SHA: NO_OP only if the existing artifact digest matches its receipt.
- Missing synthetic repro link: BLOCKED.

The local Git commands use an isolated configuration and file-only Git protocol. The tests use no provider APIs, network services or user data. The synthetic tar represents packaging logic, not the authentic CLI package. The real Codex build, signature/provenance, CLI/OAuth/session compatibility and live QA remain separate steps, as does any actual change to CLIHost.

## Architecture for the next stage

A small controller repo contains issue-linked patch files and reproducible tests, an ordered manifest and a single scheduled workflow. Keep the existing Codex fork's main branch an upstream mirror; consume official stable tags by exact SHA. Require an actual RED→GREEN repro before admitting a patch and retain tests even after an upstream fix. Build and verify full release packages using official upstream packaging logic. Label custom provenance clearly; install next to the official version on CLIHost, validate before switching new launches and preserve rollback. Never change sandbox security boundaries or claim a synthetic/native smoke test establishes live acceptance.
