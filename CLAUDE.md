# ha-scribe-stt

Public repo: the `scribe_stt` custom integration (ElevenLabs Scribe speech-to-text for Assist, live streaming, name
hints, fallback chain). Keep LAN addresses, hostnames, entry and device IDs, people's and pets' names out of it;
private deployment notes are in the untracked `CLAUDE.local.md`.

## Commands

- Tests: `uv run -q --no-project --with pytest --with pytest-aiohttp --with aiohttp pytest -q -c tests/pytest.ini tests`
- CI (`.github/workflows/checks.yml`): the tests, hassfest, and HACS validation (brands ignored).

## Rules

- `client.py` and `engine.py` must not import Home Assistant: the tests load them without it.
- Bump `version` in `manifest.json` with each change, then tag `vX.Y.Z` and make a GitHub release, which is what the
  Marketplace (HACS) installs.
- The README records only what was tested and says what wasn't.
