from __future__ import annotations

from dataclasses import asdict, dataclass
import logging
from typing import Any

log = logging.getLogger(__name__)


class AudioEngineError(RuntimeError):
    """Base exception for Phase 2 audio engine failures."""


class AudioConfigurationError(AudioEngineError, ValueError):
    """Raised when audio stream configuration is invalid or unsupported."""


class AudioDeviceError(AudioEngineError):
    """Raised when a microphone device is unavailable, invalid, or disconnected."""


class AudioStreamError(AudioEngineError):
    """Raised when starting, running, or recovering the PortAudio stream fails."""


@dataclass(frozen=True)
class AudioDeviceInfo:
    """Metadata describing an available input (microphone) audio device."""

    index: int
    name: str
    host_api: str
    max_input_channels: int
    default_samplerate: float
    is_default_input: bool
    default_low_input_latency: float = 0.0
    default_high_input_latency: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _import_sounddevice():
    try:
        import sounddevice as sd
        return sd
    except ImportError as exc:
        raise AudioEngineError(
            "sounddevice is required for audio capture. Install it with: pip install sounddevice"
        ) from exc


def _get_default_input_index(sd: Any) -> int | None:
    try:
        default_pair = sd.default.device
        try:
            idx = default_pair[0]
        except (TypeError, KeyError, IndexError):
            idx = default_pair
        if idx is not None and int(idx) >= 0:
            return int(idx)
    except Exception:
        log.debug("Could not read default input device index", exc_info=True)
    return None


def list_input_devices(refresh: bool = False) -> list[AudioDeviceInfo]:
    """Return all available audio input devices reported by PortAudio."""
    sd = _import_sounddevice()
    if refresh:
        try:
            sd._terminate()
            sd._initialize()
        except Exception:
            log.debug("PortAudio reinitialization failed during device refresh", exc_info=True)

    try:
        devices = sd.query_devices()
        hostapis = sd.query_hostapis()
    except Exception as exc:
        raise AudioDeviceError(f"Failed to query audio devices: {exc}") from exc

    default_idx = _get_default_input_index(sd)
    results: list[AudioDeviceInfo] = []

    for idx, dev in enumerate(devices):
        max_in = int(dev.get("max_input_channels", 0))
        if max_in <= 0:
            continue
        host_idx = int(dev.get("hostapi", 0))
        host_name = (
            str(hostapis[host_idx].get("name", "Unknown"))
            if 0 <= host_idx < len(hostapis)
            else "Unknown"
        )
        results.append(
            AudioDeviceInfo(
                index=idx,
                name=str(dev.get("name", f"Device {idx}")),
                host_api=host_name,
                max_input_channels=max_in,
                default_samplerate=float(dev.get("default_samplerate", 16000.0)),
                is_default_input=(idx == default_idx),
                default_low_input_latency=float(dev.get("default_low_input_latency", 0.0)),
                default_high_input_latency=float(dev.get("default_high_input_latency", 0.0)),
            )
        )

    return results


def get_default_input_device(refresh: bool = False) -> AudioDeviceInfo | None:
    """Return the system default input device if available."""
    devices = list_input_devices(refresh=refresh)
    for dev in devices:
        if dev.is_default_input:
            return dev
    return devices[0] if devices else None


def resolve_input_device(
    device: int | str | None = None,
    refresh: bool = False,
) -> AudioDeviceInfo:
    """Resolve and validate a target microphone by index, name/substring, or default."""
    devices = list_input_devices(refresh=refresh)
    if not devices:
        raise AudioDeviceError(
            "No microphone input devices were detected. Check Windows microphone permissions and connections."
        )

    if device is None:
        default_dev = next((d for d in devices if d.is_default_input), None)
        if default_dev is not None:
            return default_dev
        raise AudioDeviceError(
            "No default input microphone is configured in Windows sound settings."
        )

    if isinstance(device, bool):
        raise AudioDeviceError("Device selector cannot be a boolean.")

    if isinstance(device, int):
        for dev in devices:
            if dev.index == device:
                return dev
        raise AudioDeviceError(
            f"Audio input device index {device} is invalid or not an input device."
        )

    if isinstance(device, str):
        cleaned = device.strip()
        if not cleaned:
            return resolve_input_device(None, refresh=False)
        if cleaned.isdigit():
            return resolve_input_device(int(cleaned), refresh=False)

        needle = cleaned.casefold()
        exact = [d for d in devices if d.name.casefold() == needle]
        if len(exact) == 1:
            return exact[0]
        if len(exact) > 1:
            # Prefer default input among identical names (e.g., across host APIs), else first.
            default_match = next((d for d in exact if d.is_default_input), None)
            return default_match or exact[0]

        partial = [d for d in devices if needle in d.name.casefold()]
        if len(partial) == 1:
            return partial[0]
        if len(partial) > 1:
            default_match = next((d for d in partial if d.is_default_input), None)
            if default_match is not None:
                return default_match
            names = ", ".join(f"[{d.index}] {d.name} ({d.host_api})" for d in partial)
            raise AudioDeviceError(
                f"Ambiguous microphone name '{device}'. Matching devices: {names}"
            )

        raise AudioDeviceError(f"No input microphone matching '{device}' was found.")

    raise AudioDeviceError(f"Unsupported device selector type: {type(device).__name__}")


def validate_input_settings(
    device_index: int,
    sample_rate: int,
    channels: int = 1,
    dtype: str = "int16",
) -> tuple[bool, str | None]:
    """Validate whether PortAudio accepts the requested input stream parameters."""
    sd = _import_sounddevice()
    try:
        sd.check_input_settings(
            device=device_index,
            channels=channels,
            dtype=dtype,
            samplerate=float(sample_rate),
        )
        return True, None
    except Exception as exc:
        return False, str(exc)
