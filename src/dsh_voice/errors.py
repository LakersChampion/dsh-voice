"""Application-level failures with concise, actionable messages."""


class DshVoiceError(Exception):
    """Base class for expected gateway failures."""


class ConfigurationError(DshVoiceError):
    """The local configuration cannot be used as written."""


class AudioDeviceError(DshVoiceError):
    """A requested audio endpoint is unavailable or unusable."""


class NoSpeechError(DshVoiceError):
    """No usable speech was detected in a recording."""


class DeepSeekApiError(DshVoiceError):
    """DeepSeek ASR or TTS rejected a request."""


class SpeechInputError(DshVoiceError):
    """The selected local speech input provider failed."""


class DoubaoApiError(DshVoiceError):
    """Volcengine Doubao TTS rejected a request."""


class NoTranscriptError(DeepSeekApiError):
    """ASR completed successfully but found no usable speech."""


class DshRuntimeError(DshVoiceError):
    """The local DeepSeek Harness runtime failed."""
