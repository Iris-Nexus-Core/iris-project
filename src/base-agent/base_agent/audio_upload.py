"""Recorded-audio upload hook for server-side post-processing (tone and tempo).

STUB. There is no real endpoint and no network code in this module. The hook is
disabled by default. A clip may be queued only when all three hold:
  1. audio_upload.enabled is true in configuration,
  2. audio_upload.consent_given is true (the user's informed consent),
  3. an endpoint is configured.
Audio may leave the PC when needed for processing (for example, cloud
speech-to-text), with Drayden's explicit approval given on voice call
c772f89e, November 18, 2026. This stub still stays off until all three
gates hold, and even then the transport is a placeholder that refuses
to send (TODO: real transport after review). Where another person's
audio is involved, their consent is still required.
"""
from dataclasses import dataclass

from .datapath import ClipRef
from .errors import ConsentRequired


class Transport:
    """Interface for a future uploader. Implementations must not exist in V1."""

    def send(self, clip: ClipRef, endpoint: str) -> dict:  # pragma: no cover - interface
        raise NotImplementedError


class NullTransport(Transport):
    """Placeholder. Records the request and sends nothing."""

    def __init__(self):
        self.requests: list[tuple[ClipRef, str]] = []

    def send(self, clip: ClipRef, endpoint: str) -> dict:
        self.requests.append((clip, endpoint))
        return {"status": "stub", "sent": False,
                "note": "TODO: server-side post-processing transport not built"}


@dataclass
class UploadDecision:
    allowed: bool
    reason: str


class AudioUploadHook:
    def __init__(self, cfg: dict, transport: Transport | None = None):
        a = cfg.get("audio_upload", {})
        self.enabled = bool(a.get("enabled", False))
        self.consent = bool(a.get("consent_given", False))
        self.endpoint = a.get("endpoint")
        self.transport = transport or NullTransport()

    def check(self) -> UploadDecision:
        if not self.enabled:
            return UploadDecision(False, "disabled by configuration")
        if not self.consent:
            return UploadDecision(False, "no consent recorded")
        if not self.endpoint:
            return UploadDecision(False, "no endpoint configured")
        return UploadDecision(True, "enabled with consent and endpoint")

    def submit(self, clip: ClipRef) -> dict:
        d = self.check()
        if not d.allowed:
            raise ConsentRequired(f"audio stays local: {d.reason}")
        return self.transport.send(clip, self.endpoint)
