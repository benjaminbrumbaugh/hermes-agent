"""Voice defaults shared by configuration loaders and the gateway."""

STT_DEFAULTS = {
    "enabled": True,
    # Echo the raw transcript of gateway voice messages back as a 🎙️ message.
    "echo_transcripts": True,
    # No seeded "provider" (a stored value is an explicit pick; unset = autodetect): local | groq |
    # openai | mistral | elevenlabs | deepinfra | xai. Global language hint unless a per-provider one
    # overrides it; "en" because Whisper auto-detect misreads short clips; "" = auto; "es", ...
    "language": "en",
    "streaming": False,  # live partial text while speaking (openai/xai/elevenlabs); failure = file path
    # Pre-upload ffmpeg silence trim (local whisper uses VAD); failure = raw upload.
    "cloud_trim_silence": True,
    "cloud_trim_threshold_db": -40,  # quieter than this counts as silence
    "cloud_trim_keep_ms": 300,  # how much of each pause survives (natural pacing)
    "local": {
        "model": "base",  # tiny, base, small, medium, large-v3, turbo
        "language": "",  # blank = inherit stt.language; set "en", "es", ... to force
        "initial_prompt": "",
        # Anti-hallucination (faster-whisper decodes junk from silence). vad: Silero filter
        # (false = raw audio, for music/ambient). A segment is dropped only if no_speech_prob
        # ABOVE no_speech_prob_threshold AND avg_logprob BELOW logprob_threshold.
        "vad": True,
        "vad_min_silence_ms": 500,  # min silence (ms) that splits speech chunks
        "no_speech_prob_threshold": 0.6,
        "logprob_threshold": -1.0,
        "unload_after_idle_seconds": 0,  # 0 = never; e.g. 300 frees the model after 5min
    },
    "groq": {
        "model": "whisper-large-v3-turbo",  # whisper-large-v3-turbo, whisper-large-v3
        "language": "",  # blank = inherit stt.language; set "en", "es", ... to force
    },
    "openai": {
        # whisper-1, gpt-4o-mini-transcribe, gpt-4o-transcribe, gpt-transcribe
        "model": "whisper-1",
        "streaming_model": "gpt-live-transcribe",  # stt.streaming; the one model with mid-utterance deltas
        "language": "",  # blank = inherit stt.language; set "en", "es", ... to force
        "timeout": 60,  # seconds; allow self-hosted backends time to cold-start
        "max_retries": 1,  # OpenAI SDK transport retries
    },
    "mistral": {
        "model": "voxtral-mini-latest",  # voxtral-mini-latest, voxtral-mini-2602
        "language": "",  # blank = inherit stt.language; set "en", "es", ... to force
    },
    "xai": {
        "model": "",  # "" = STT_XAI_MODEL or grok-voice-transcribe-2.0; or grok-voice-transcribe-1.0
        "language": "",  # blank = inherit stt.language; set "en", "es", ... to force
    },
    "elevenlabs": {
        "model_id": "scribe_v2",  # scribe_v2, scribe_v1
        "language_code": "",  # blank = inherit stt.language; set "eng", "spa", ... to force
        "tag_audio_events": False,
        "diarize": False,
    },
    "deepinfra": {
        "model": "",  # empty = first stt-tagged model from the live catalog
        # optional "base_url" key overrides DEEPINFRA_BASE_URL for STT only
    },
}


VOICE_DEFAULTS = {
    # How the Desktop voice conversation is wired:
    #   chained  — STT → Hermes turn → TTS (the stt.* / tts.* providers below)
    #   gpt-live — one full-duplex voice model (OpenAI GPT-Live) owns the mic and speaker and
    #              DELEGATES every real request to Hermes (any model / provider you have
    #              selected); needs an OpenAI API key. $0.05/min voice layer billing.
    "voice_chat_mode": "chained",
    "gpt_live": {
        "model": "gpt-live-1",
        "voice": "marin",  # marin | quartz | ripple | vesper | willow | stone | gleam | meridian | ...
        # Extra sentences appended to the live model's conversation persona (tone, pacing, language).
        "instructions": "",
        # optional "api_key" / "base_url" keys override the OpenAI audio credentials for this mode only
    },
    "record_key": "ctrl+b",
    "submit_mode": "direct",  # TUI: direct submits immediately; draft = editable transcript
    "max_recording_seconds": 120,
    "auto_tts": False,
    "auto_tts_mode": "all",  # all (legacy) | voice_only (audio only after voice input)
    # Desktop remote clients call STT/TTS providers DIRECTLY (config + key fetched over
    # authenticated REST at session start) instead of relaying via the gateway.
    "client_direct": True,
    "beep_enabled": True,  # record start/stop beeps in CLI voice mode
    "beep_volume": 0.3,  # beep amplitude multiplier, 0.0-1.0
    "thinking_sound": True,  # ambient bubble sound while the agent works (volume = beep_volume)
    "silence_threshold": 200,  # RMS below this = silence (0-32767)
    "silence_duration": 3.0,  # seconds of silence before auto-stop
    "barge_in": True,  # interrupt the agent / stop TTS when the user starts talking
    # Trip suppression after TTS onset (mic stays live the whole turn).
    "barge_in_grace_seconds": 0.5,
    # Speech trigger = quiet-room floor x this (floor calibrated BEFORE playback).
    "barge_in_threshold_multiplier": 3.0,
    # Saying EXACTLY one of these (case-insensitive, punctuation ignored) ends the voice chat
    # instead of going to the agent. [] disables.
    "stop_phrases": ["stop"],
}
