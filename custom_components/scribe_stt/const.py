"""Constants for ElevenLabs Scribe speech-to-text."""

DOMAIN = "scribe_stt"

CONF_MODE = "mode"
CONF_LIVE_MODEL = "live_model"
CONF_BATCH_MODEL = "batch_model"
CONF_KEYTERMS = "keyterms"
CONF_FALLBACK_ENTITY = "fallback_entity"
CONF_FINAL_TIMEOUT = "final_timeout"

MODE_LIVE = "live"
MODE_BATCH = "batch"

DEFAULT_MODE = MODE_LIVE
DEFAULT_LIVE_MODEL = "scribe_v3_live"
DEFAULT_BATCH_MODEL = "scribe_v3"
DEFAULT_FINAL_TIMEOUT = 1.5

API_BASE = "https://api.elevenlabs.io"
WS_URL = "wss://api.elevenlabs.io/v1/speech-to-text/realtime"

# 100 ms of 16 kHz, 16-bit mono PCM. ElevenLabs asks for 0.1-1 s chunks.
CHUNK_BYTES = 3200
SAMPLE_RATE = 16000

# ElevenLabs keyterm limits. Live: 100 terms, 1,000 characters in all. Batch: 1,000
# terms of at most 50 characters and 5 words, but more than 100 bills every request
# as at least 20 s, so this integration caps both at 100.
MAX_KEYTERMS = 100
MAX_KEYTERM_CHARS_TOTAL = 1000
MAX_KEYTERM_CHARS = 50
MAX_KEYTERM_WORDS = 5
FORBIDDEN_KEYTERM_CHARS = set("<>{}[]\\")

# Languages offered to Assist. Only English has been tested.
LANGUAGES = ["en", "en-US", "en-GB", "en-AU", "en-CA", "en-IE", "en-IN", "en-NZ", "en-ZA"]
