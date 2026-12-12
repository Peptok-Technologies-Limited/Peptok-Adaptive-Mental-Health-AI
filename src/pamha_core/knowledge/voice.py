"""Built-in voice transcription and synthesis providers.

The providers are lazy-loaded so text-only deployments do not require voice
dependencies or native speech engines.
"""

from __future__ import annotations

import base64
import os
import tempfile
from pathlib import Path
from typing import TYPE_CHECKING

from ..integration import TenantPrincipal

if TYPE_CHECKING:
	from .api import VoiceAudio


class BuiltInWhisperTranscriber:
	"""Local speech-to-text provider backed by OpenAI Whisper."""

	def __init__(
		self,
		model_name: str = "base",
		device: str | None = None,
	):
		if model_name not in {
			"tiny", "tiny.en", "base", "base.en", "small", "small.en",
			"medium", "medium.en", "large", "large-v1", "large-v2",
			"large-v3",
		}:
			raise ValueError("Unsupported built-in Whisper model")
		if device not in {None, "cpu", "cuda"}:
			raise ValueError("device must be cpu, cuda, or omitted")
		self.model_name = model_name
		self.device = device
		self._model = None

	def transcribe(
		self,
		principal: TenantPrincipal,
		*,
		audio: bytes,
		media_type: str,
		language: str | None,
	) -> str:
		if not isinstance(principal, TenantPrincipal):
			raise TypeError("principal must be a verified TenantPrincipal")
		if not isinstance(audio, bytes) or not audio:
			raise ValueError("audio must be non-empty bytes")
		if len(audio) > 2_000_000:
			raise ValueError("Voice audio exceeds the configured size limit")
		try:
			import whisper
		except ImportError as exc:
			raise RuntimeError(
				"Install PAMHA voice dependencies with: pip install pamha-core[voice]",
			) from exc
		suffix = {
			"audio/wav": ".wav",
			"audio/x-wav": ".wav",
			"audio/mpeg": ".mp3",
			"audio/mp3": ".mp3",
			"audio/ogg": ".ogg",
			"audio/mp4": ".m4a",
			"audio/webm": ".webm",
		}.get(media_type)
		if suffix is None:
			raise ValueError("Unsupported voice media type")
		if self._model is None:
			self._model = whisper.load_model(
				self.model_name,
				device=self.device,
			)
		with tempfile.TemporaryDirectory(prefix="pamha-voice-") as temp_dir:
			audio_path = Path(temp_dir) / ("input" + suffix)
			audio_path.write_bytes(audio)
			options: dict[str, object] = {
				"fp16": False,
				"task": "transcribe",
			}
			if language:
				options["language"] = language
			result = self._model.transcribe(str(audio_path), **options)
		transcript = result.get("text") if isinstance(result, dict) else None
		if not isinstance(transcript, str) or not transcript.strip():
			raise RuntimeError("The built-in speech recognizer returned no transcript")
		return transcript.strip()


class BuiltInPyttsx3Synthesizer:
	"""Local text-to-speech provider backed by pyttsx3."""

	def __init__(self, *, rate: int = 175, volume: float = 1.0):
		if isinstance(rate, bool) or not isinstance(rate, int) or not 50 <= rate <= 400:
			raise ValueError("rate must be an integer from 50 to 400")
		if (
			isinstance(volume, bool)
			or not isinstance(volume, (int, float))
			or not 0.0 <= float(volume) <= 1.0
		):
			raise ValueError("volume must be in [0, 1]")
		self.rate = rate
		self.volume = float(volume)

	def synthesize(
		self,
		principal: TenantPrincipal,
		*,
		text: str,
		language: str | None,
		voice_profile: str | None,
	):
		if not isinstance(principal, TenantPrincipal):
			raise TypeError("principal must be a verified TenantPrincipal")
		if not isinstance(text, str) or not text.strip():
			raise ValueError("text must be non-empty")
		if len(text) > 4_000:
			raise ValueError("Text exceeds the built-in synthesis limit")
		try:
			import pyttsx3
		except ImportError as exc:
			raise RuntimeError(
				"Install PAMHA voice dependencies with: pip install pamha-core[voice]",
			) from exc

		engine = pyttsx3.init()
		try:
			engine.setProperty("rate", self.rate)
			engine.setProperty("volume", self.volume)
			preferred = " ".join(
				value for value in (language, voice_profile) if isinstance(value, str)
			).casefold()
			if preferred:
				for voice in engine.getProperty("voices") or []:
					voice_text = " ".join([
						str(getattr(voice, "id", "")),
						str(getattr(voice, "name", "")),
						" ".join(getattr(voice, "languages", ()) or ()),
					]).casefold()
					if any(value.strip().casefold() in voice_text for value in preferred.split()):
						engine.setProperty("voice", voice.id)
						break
			with tempfile.TemporaryDirectory(prefix="pamha-speech-") as temp_dir:
				output_path = Path(temp_dir) / "reply.wav"
				engine.save_to_file(text.strip(), str(output_path))
				engine.runAndWait()
				if not output_path.is_file() or output_path.stat().st_size == 0:
					raise RuntimeError("The built-in voice synthesizer produced no audio")
				content = output_path.read_bytes()
		finally:
			engine.stop()

		if len(content) > 2_000_000:
			raise RuntimeError("The built-in synthesized voice exceeds the configured size limit")
		from .api import VoiceAudio
		return VoiceAudio(
			media_type="audio/wav",
			content_base64=base64.b64encode(content).decode("ascii"),
		)


def create_builtin_voice_providers():
	"""Create built-in providers only when explicitly enabled."""
	if os.environ.get("PAMHA_BUILTIN_VOICE", "").strip().casefold() not in {
		"1", "true", "yes",
	}:
		return None, None
	model_name = os.environ.get("PAMHA_WHISPER_MODEL", "base").strip() or "base"
	device = os.environ.get("PAMHA_WHISPER_DEVICE", "").strip() or None
	rate = int(os.environ.get("PAMHA_VOICE_RATE", "175"))
	volume = float(os.environ.get("PAMHA_VOICE_VOLUME", "1"))
	return (
		BuiltInWhisperTranscriber(model_name=model_name, device=device),
		BuiltInPyttsx3Synthesizer(rate=rate, volume=volume),
	)
