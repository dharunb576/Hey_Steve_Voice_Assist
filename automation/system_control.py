
from __future__ import annotations

import ctypes
import logging
import os
import subprocess

from config import DEFAULT_VOLUME_STEP

log = logging.getLogger(__name__)


class SystemController:
    """Fixed Windows actions with direct Windows audio endpoint control."""

    def execute(self, action: str) -> tuple[bool, str]:
        if os.name != "nt":
            return False, "Windows system controls are available only on Windows."

        try:
            if action == "lock":
                if not ctypes.windll.user32.LockWorkStation():
                    return False, "Windows refused the lock request."

                return True, "Locking Windows."

            if action == "sleep":
                ok = ctypes.windll.powrprof.SetSuspendState(
                    False, False, False
                )
                return (
                    bool(ok),
                    "Putting Windows to sleep."
                    if ok else "Sleep request failed."
                )

            fixed = {
                "shutdown": ["/s", "/t", "0"],
                "restart": ["/r", "/t", "0"],
                "cancel_shutdown": ["/a"],
            }

            if action in fixed:
                subprocess.run(
                    ["shutdown", *fixed[action]],
                    check=True,
                    capture_output=True,
                    text=True,
                    shell=False,
                )

                labels = {
                    "shutdown": "Shutting down.",
                    "restart": "Restarting.",
                    "cancel_shutdown": "Scheduled shutdown cancelled.",
                }

                return True, labels[action]

            if action in {
                "volume_up",
                "volume_down",
                "mute",
                "unmute",
            }:
                return self._volume(action)

            return False, "Unsupported system action."

        except subprocess.CalledProcessError as exc:
            log.exception("Windows command failed")
            detail = (exc.stderr or exc.stdout or str(exc)).strip()
            return False, f"Windows action failed: {detail}"

        except Exception as exc:
            log.exception("System action failed: %s", action)
            return False, f"System action failed: {exc}"

    def _volume(self, action: str) -> tuple[bool, str]:
        try:
            from pycaw.pycaw import AudioUtilities

            # Current pycaw API: GetSpeakers() returns an AudioDevice.
            device = AudioUtilities.GetSpeakers()
            volume = device.EndpointVolume

            if action == "mute":
                volume.SetMute(1, None)
                return True, "Audio muted."

            if action == "unmute":
                volume.SetMute(0, None)
                return True, "Audio unmuted."

            current = volume.GetMasterVolumeLevelScalar()
            delta = max(0.01, min(1.0, DEFAULT_VOLUME_STEP / 100))

            if action == "volume_up":
                updated = min(1.0, current + delta)
                volume.SetMasterVolumeLevelScalar(updated, None)
                return True, f"Volume increased to {round(updated * 100)}%."

            if action == "volume_down":
                updated = max(0.0, current - delta)
                volume.SetMasterVolumeLevelScalar(updated, None)
                return True, f"Volume decreased to {round(updated * 100)}%."

            return False, "Unsupported volume action."

        except ImportError:
            log.exception("pycaw or comtypes is not installed")
            return False, (
                "Volume control requires pycaw and comtypes. "
                "Install them using: pip install pycaw comtypes"
            )

        except Exception as exc:
            log.exception("Volume control failed")
            return False, f"Volume control failed: {exc}"
