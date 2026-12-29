"""Tests for the client and the live -> batch -> fallback order."""

from __future__ import annotations

import asyncio

import pytest

from conftest import client, const, engine

AUDIO = bytes(range(256)) * 50  # 12,800 bytes = 400 ms


async def stream(audio: bytes = AUDIO, piece: int = 1000, delay: float = 0.0):
    """Feed audio in uneven pieces, as HA does."""
    for i in range(0, len(audio), piece):
        if delay:
            await asyncio.sleep(delay)
        yield audio[i : i + piece]


def settings(mode=const.MODE_LIVE, keyterms=None, final_timeout=1.0):
    return engine.Settings(
        mode=mode,
        live_model="scribe_v3_live",
        batch_model="scribe_v3",
        language="en",
        keyterms=keyterms or [],
        final_timeout=final_timeout,
        batch_timeout=5,
    )


# keyterms


def test_parse_keyterms():
    assert client.parse_keyterms(" STARKVIND\nNanoleaf, nanoleaf\n\n Dig-Quad  lights ") == [
        "STARKVIND",
        "Nanoleaf",
        "Dig-Quad lights",
    ]
    assert client.parse_keyterms(None) == []


def test_keyterm_problems():
    assert client.keyterm_problem(["a"] * 100) is None
    assert client.keyterm_problem([f"t{i}" for i in range(101)]) == "keyterms_too_many"
    assert client.keyterm_problem(["x" * 40] * 30) == "keyterms_too_long"
    assert client.keyterm_problem(["one two three four five six"]) == "keyterm_invalid"
    assert client.keyterm_problem(["x" * 51]) == "keyterm_invalid"
    assert client.keyterm_problem(["a <b>"]) == "keyterm_invalid"


# client


async def test_check_key(scribe, server, aiohttp_client_session):
    await scribe.check_key()
    bad = client.ScribeClient(
        aiohttp_client_session, "bad", api_base=str(server.make_url("")).rstrip("/")
    )
    with pytest.raises(client.ScribeAuthError):
        await bad.check_key()


async def test_live_sends_all_audio_in_order_and_commits_last(scribe, fake):
    partials = []
    text = await scribe.live(
        stream(),
        model="scribe_v3_live",
        language="en",
        keyterms=["STARKVIND", "Dig-Quad"],
        final_timeout=1.0,
        on_partial=partials.append,
    )
    assert text == "turn on the office lamp"
    assert bytes(fake.ws_audio) == AUDIO
    commits = [m["commit"] for m in fake.ws_messages]
    assert commits[-1] is True and not any(commits[:-1])
    assert all(len(__import__("base64").b64decode(m["audio_base_64"])) >= const.CHUNK_BYTES for m in fake.ws_messages)
    q = fake.ws_queries[0]
    assert q["model_id"] == ["scribe_v3_live"]
    assert q["commit_strategy"] == ["manual"]
    assert q["audio_format"] == ["pcm_16000"]
    assert q["keyterms"] == ["STARKVIND", "Dig-Quad"]
    assert partials


async def test_live_short_audio_still_commits(scribe, fake):
    text = await scribe.live(
        stream(AUDIO[:500]), model="m", language="en", keyterms=[], final_timeout=1.0
    )
    assert text == "turn on the office lamp"
    assert bytes(fake.ws_audio) == AUDIO[:500]
    assert len(fake.ws_messages) == 1 and fake.ws_messages[0]["commit"] is True


async def test_live_server_error_raises(scribe, fake):
    fake.ws_behavior = "error"
    with pytest.raises(client.ScribeError, match="quota_exceeded"):
        await scribe.live(stream(delay=0.01), model="m", language="en", keyterms=[], final_timeout=1.0)


async def test_live_no_final_times_out(scribe, fake):
    fake.ws_behavior = "silent"
    with pytest.raises(client.ScribeTimeout):
        await scribe.live(stream(), model="m", language="en", keyterms=[], final_timeout=0.3)


async def test_live_rejected_handshake(scribe, fake):
    fake.ws_behavior = "reject"
    with pytest.raises(client.ScribeAuthError):
        await scribe.live(stream(), model="m", language="en", keyterms=[], final_timeout=0.3)


async def test_batch_fields(scribe, fake):
    text = await scribe.batch(AUDIO, model="scribe_v3", language="en", keyterms=["Nanoleaf", "Aqara"])
    assert text == "turn on the office lamp"
    fields = fake.batch_fields[0]
    assert fields["model_id"] == ["scribe_v3"]
    assert fields["file_format"] == ["pcm_s16le_16"]
    assert fields["keyterms"] == ["Nanoleaf", "Aqara"]
    assert fake.batch_audio == AUDIO


async def test_batch_error(scribe, fake):
    fake.batch_status = 500
    with pytest.raises(client.ScribeError):
        await scribe.batch(AUDIO, model="m", language="en", keyterms=[])


# order of attempts


async def test_engine_live(scribe, fake):
    out = await engine.transcribe(scribe, settings(), stream())
    assert (out.text, out.path, out.errors) == ("turn on the office lamp", "live", [])
    assert out.after_end_ms is not None and out.audio_ms == len(AUDIO) / 32
    assert not fake.batch_fields


async def test_engine_live_fails_then_batch_gets_all_audio(scribe, fake):
    fake.ws_behavior = "error"
    fake.batch_text = "from batch"
    out = await engine.transcribe(scribe, settings(), stream(delay=0.01))
    assert (out.text, out.path) == ("from batch", "batch")
    assert fake.batch_audio == AUDIO
    assert out.errors and out.errors[0].startswith("live:")


async def test_engine_live_empty_tries_batch(scribe, fake):
    fake.ws_behavior = "empty"
    fake.batch_text = "from batch"
    out = await engine.transcribe(scribe, settings(), stream())
    assert (out.text, out.path) == ("from batch", "batch")


async def test_engine_live_timeout_then_batch(scribe, fake):
    fake.ws_behavior = "silent"
    fake.batch_text = "from batch"
    out = await engine.transcribe(scribe, settings(final_timeout=0.2), stream())
    assert (out.text, out.path) == ("from batch", "batch")


async def test_engine_batch_mode(scribe, fake):
    out = await engine.transcribe(scribe, settings(mode=const.MODE_BATCH), stream())
    assert out.path == "batch" and not fake.ws_queries


async def test_engine_everything_fails_uses_fallback(scribe, fake):
    fake.ws_behavior = "error"
    fake.batch_status = 503
    seen = []

    async def fallback(audio: bytes):
        seen.append(audio)
        return "from google"

    out = await engine.transcribe(scribe, settings(), stream(delay=0.01), fallback=fallback)
    assert (out.text, out.path) == ("from google", "fallback")
    assert seen == [AUDIO]
    assert len(out.errors) == 2


async def test_engine_no_fallback_reports_error(scribe, fake):
    fake.ws_behavior = "error"
    fake.batch_status = 503
    out = await engine.transcribe(scribe, settings(), stream(delay=0.01))
    assert (out.text, out.path) == (None, "none")


async def test_engine_no_audio(scribe, fake):
    out = await engine.transcribe(scribe, settings(mode=const.MODE_BATCH), stream(b""))
    assert (out.text, out.path) == (None, "none")
