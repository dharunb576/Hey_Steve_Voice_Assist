from __future__ import annotations
import ctypes, logging, os, subprocess
from config import DEFAULT_VOLUME_STEP

log = logging.getLogger(__name__)

class SystemController:
    """Fixed Windows actions only. No user-provided command strings are executed."""
    def execute(self, action: str) -> tuple[bool, str]:
        if os.name != "nt":
            return False, "Windows system controls are available only on Windows."
        try:
            if action == "lock":
                if not ctypes.windll.user32.LockWorkStation():
                    return False, "Windows refused the lock request."
                return True, "Locking Windows."
            if action == "sleep":
                # SetSuspendState(hibernate, forceCritical, disableWakeEvent)
                ok = ctypes.windll.powrprof.SetSuspendState(False, False, False)
                return (bool(ok), "Putting Windows to sleep." if ok else "Sleep request failed.")
            fixed = {
                "shutdown": ["/s", "/t", "0"],
                "restart": ["/r", "/t", "0"],
                "cancel_shutdown": ["/a"],
            }
            if action in fixed:
                subprocess.run(["shutdown", *fixed[action]], check=True,
                               capture_output=True, text=True, shell=False)
                labels = {"shutdown": "Shutting down.", "restart": "Restarting.",
                          "cancel_shutdown": "Scheduled shutdown cancelled."}
                return True, labels[action]
            if action in {"volume_up", "volume_down", "mute", "unmute"}:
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
            from ctypes import POINTER, cast
            from comtypes import CLSCTX_ALL
            from pycaw.pycaw import AudioUtilities, IAudioEndpointVolume
            device = AudioUtilities.GetSpeakers()
            interface = device.Activate(IAudioEndpointVolume._iid_, CLSCTX_ALL, None)
            volume = cast(interface, POINTER(IAudioEndpointVolume))
            if action == "mute":
                volume.SetMute(1, None)
            elif action == "unmute":
                volume.SetMute(0, None)
            else:
                current = volume.GetMasterVolumeLevelScalar()
                delta = DEFAULT_VOLUME_STEP / 100
                value = min(1.0, current + delta) if action == "volume_up" else max(0.0, current - delta)
                volume.SetMasterVolumeLevelScalar(value, None)
            return True, {"volume_up": "Volume increased.", "volume_down": "Volume decreased.",
                          "mute": "Audio muted.", "unmute": "Audio unmuted."}[action]
        except ImportError:
            return False, "Volume control requires pycaw and comtypes. Install requirements.txt."
