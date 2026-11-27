# Repository guidance

Build and maintain a working local game-art workflow, not a prompt anthology.

## Run

- Install: python -m pip install -e .
- Studio: aiga --data ./art-workspace serve
- Tests: python -m unittest discover -s tests -v
- Browser: python tests/ui_smoke.py --browser /path/to/chromium
- Package: python -m pip wheel . --no-deps --wheel-dir dist

Use a temporary data directory for tests. Never use a user's existing workspace for examples or destructive test fixtures. Do not make paid generation calls without task authorization and a declared budget.

## Invariants

- ArtService and SQLite are the only task-state authority.
- Styles, image evidence and finished exports are immutable.
- Unknown remote outcomes are reconciled, never automatically resubmitted.
- Preserve actual reference bytes, hashes, provenance and known costs across polling.
- Technical checks, visual review and real engine execution are separate verdicts.
- Actor names are local declarations, not verified identities.
- Changing a canonical dependency or asset spec invalidates approvals.
- Don't copy unlicensed code, images or Skill text from research references.

Provider adapters are in src/gameart/providers. Static UI is in src/gameart/web with no JavaScript build step. Runtime dependencies and package data live in pyproject.toml. The repository Skill is distributed here; this repository is not the user's personal installed-skill checkout.

Preserve source artifacts for failed attempts. Add focused behavioral tests for substantive state or execution changes. Report untested external integrations honestly. Do not claim aesthetic superiority from deterministic tests.
