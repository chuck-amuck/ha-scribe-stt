# ElevenLabs Scribe (live) for Home Assistant

Speech-to-text for Assist with [ElevenLabs Scribe v3](https://elevenlabs.io/docs/capabilities/speech-to-text),
streamed while you talk, so the text is ready about 0.1 s after you stop. It also sends name hints (keyterms) and
falls back to another engine if ElevenLabs fails.

Home Assistant's built-in ElevenLabs integration offers Scribe v1 and v2 only, uploads the recording after you stop
(0.2–0.4 s), and has no name hints. This integration adds:

- **Live streaming.** A websocket opens when the recording starts and gets 100 ms chunks while you talk; the last
  chunk carries the commit.
- **Name hints.** Words a speech engine wouldn't guess (pet names, product names, room names), one per line.
- **A fallback chain.** Live → batch upload of the same audio → any other speech-to-text entity you choose (for
  example Google Cloud). A live session that errors, times out or returns nothing goes on to the next step.
- **Partial transcripts** passed to Assist while you talk.

## Install

### Marketplace (Home Assistant 2026.11 and later)

1. **Settings → Marketplace**, open the menu and add a custom repository: `chuck-amuck/ha-scribe-stt`, category
   **Integration**. The Marketplace needs a connected GitHub account to add one.
2. Open **ElevenLabs Scribe (live)** and download it.
3. Restart Home Assistant.

### HACS (before 2026.11)

**HACS → ⋮ → Custom repositories**, add `https://github.com/chuck-amuck/ha-scribe-stt` as an **Integration**,
download **ElevenLabs Scribe (live)**, then restart.

### Manual

Copy `custom_components/scribe_stt` into `/config/custom_components/` and restart.

## Set up

1. In ElevenLabs, create an API key with **Speech to Text** and **Models: Read**. The key is checked once, when you
   add the integration (`GET /v1/models`).
2. **Settings → Devices & services → Add integration → ElevenLabs Scribe (live)**, give it a name and the key.
3. Open the entry's **Configure** to set the options below.
4. **Settings → Voice assistants**, open your assistant and pick the new entity as its speech-to-text engine.

Each entry is one engine (`stt.<entry name>`). Add the integration again for a second engine with other options.

## Options

| Option | Default | Meaning |
|---|---|---|
| Mode | Live | Live streams while you talk. Batch uploads the recording when you stop. |
| Live model / Batch model | `scribe_v3_live` / `scribe_v3` | Free text, so a new model needs no update. |
| Name hints | empty | One per line: up to 100 terms, 1,000 characters in all, 50 characters and 5 words each, none of `< > { } [ ] \`. Everyday words can make results worse. |
| Wait for the live transcript | 1.5 s | After you stop talking; then it gives up on live and uploads instead. |
| If ElevenLabs fails, use | none | Another speech-to-text entity. It can't be one of this integration's. |

More than 100 name hints would bill every batch request as at least 20 s, so batch is capped at 100 too.

## Name hints

Name hints are ElevenLabs' *keyterms*: a list of words the transcription is nudged toward. The integration sends them
with every request, live and batch. Use them for words a speech engine wouldn't guess:

- names of pets, people and rooms (for example "Biscuit" or "Maya's room")
- product names (STARKVIND, Nanoleaf, Aqara)
- made-up or odd spellings (LedFx, TizenTube)

Put one per line in the entry's **Configure**. Leave out everyday words: they can make other words come out wrong.
Hints cost a little extra per hour of audio on ElevenLabs' side.

### Name hints vs aliases

They fix different steps, and you can use both:

- **Name hints fix hearing.** They change what text comes back, so "Maya's lamp" stops arriving as
  "Myer's lamp".
- **Aliases fix understanding.** They're built into Home Assistant and work with any speech engine: extra names that
  Assist matches to an entity, whatever spelling arrives. Add them in **Settings → Voice assistants → Expose**, click
  the entity, and fill in **Aliases**.

Use a hint when a name is misheard in different ways each time, and an alias when it's always heard as the same
sensible words (for example, "LED effects" for a switch called LedFx).

## Checking what happened

The entity's attributes show the last recording:

- `last_path`: `live`, `batch`, `fallback` or `none`
- `last_after_end_ms`: from the end of the audio to the text
- `last_audio_ms`: length of the recording
- `last_errors`: why earlier steps were skipped

## Results

On 180 smart-home commands from the [SLURP dataset](https://huggingface.co/datasets/marcel-gohsen/slurp), Scribe v3
had a 7.0% word error rate close to the mic, against 7.1% for Home Assistant Cloud and 7.8% for Scribe v2. Streamed
live, the text arrived 84–103 ms after the end of speech; core's integration took 212–408 ms for the same audio.

## Limits

- Audio: 16 kHz, 16-bit mono PCM, which is what Assist sends.
- Tested in English only, on Home Assistant 2026.12. Other languages are offered but untested.
- Not tested: ElevenLabs being slow rather than failing, and the free tier running out.
- Cost: ElevenLabs' free API tier includes some speech-to-text hours a month; past that it bills per hour, with an
  extra charge for name hints. Check [ElevenLabs' pricing](https://elevenlabs.io/pricing/api).

## Development

The client (`client.py`) and the order of attempts (`engine.py`) don't import Home Assistant, so they're tested
against a fake ElevenLabs server:

```sh
uv run --no-project --with pytest --with pytest-aiohttp --with aiohttp pytest -q -c tests/pytest.ini tests
```

The Home Assistant side (`stt.py`, `config_flow.py`, `__init__.py`) is tested on a live instance.

## License

[MIT](LICENSE)
