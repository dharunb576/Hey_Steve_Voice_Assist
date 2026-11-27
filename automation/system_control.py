
from __future__ import annotations

import ctypes
import logging
import os
import subprocess

from config import DEFAULT_VOLUME_STEP

log = logging.getLogger(__name__)

# Windows multimedia virtual-key codes.
VK_VOLUME_MUTE = 0xAD
VK_VOLUME_DOWN = 0xAE
VK_VOLUME_UP = 0xAF

KEYEVENTF_KEYUP = 0x0002


class SystemController:
    """Fixed Windows actions. No arbitrary user-provided commands are executed."""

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

    @staticmethod
    def _press_key(virtual_key: int) -> None:
        """Simulate a Windows multimedia key press."""
        user32 = ctypes.windll.user32

        user32.keybd_event(
            virtual_key, 0, 0, 0
        )

        user32.keybd_event(
            virtual_key, 0, KEYEVENTF_KEYUP, 0
        )

    def _volume(self, action: str) -> tuple[bool, str]:
        try:
            if action == "mute":
                self._press_key(VK_VOLUME_MUTE)
                return True, "Mute key pressed."

            if action == "unmute":
                # Volume Up also unmutes Windows if audio is muted.
                self._press_key(VK_VOLUME_UP)
                return True, "Unmute requested."

            # Approximate DEFAULT_VOLUME_STEP using media-key presses.
            # Each press changes the Windows master volume by a small step.
            presses = max(
                1,
                min(10, round(DEFAULT_VOLUME_STEP / 2))
            )

            virtual_key = (
                VK_VOLUME_UP
                if action == "volume_up"
                else VK_VOLUME_DOWN
            )

            for _ in range(presses):
                self._press_key(virtual_key)

            if action == "volume_up":
                return True, "Volume increased."

            return True, "Volume decreased."

        except Exception as exc:
            log.exception("Volume simulation failed")
            return False, f"Volume control failed: {exc}"
