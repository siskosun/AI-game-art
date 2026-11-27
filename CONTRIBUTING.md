# Contributing

Use Python 3.11+ and install the project in a virtual environment. The frontend has no build step.

Run:

~~~bash
python -m pip install -e ".[dev]"
python -m unittest discover -s tests -v
python -m compileall -q src
~~~

Tests must not require paid service keys. Provider contract tests intercept HTTP and assert request/reference bytes. Actual Godot checks run when the executable is available; otherwise those tests skip explicitly. Browser checks are separate from the fast unit suite.

Keep project state transitions in ArtService. Do not add a second task store to a provider, UI or Agent Skill. Add a SQLite migration before changing the schema of a published release. Never overwrite frozen styles, image objects, attempts or exported evidence to make a failed test pass.

For a provider, implement GenerationRequest → GenerationResult and keep credentials in environment variables. Distinguish a known rejection from an uncertain remote outcome. Do not retry submissions inside adapters. Preserve job IDs and reference metadata across polls.

For new engine integrations, record whether the engine actually ran. File format validation alone must not be labeled a runtime acceptance test. Do not execute arbitrary scripts from uploaded project data.

Describe observed behavior, test evidence and remaining limits in changes. Do not claim aesthetic superiority from unit tests or handpicked examples.
