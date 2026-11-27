from __future__ import annotations
import os, re, shutil, logging
from pathlib import Path

log = logging.getLogger(__name__)

ALIASES = {
    "chrome": "Google Chrome", "google chrome": "Google Chrome",
    "edge": "Microsoft Edge", "vs code": "Visual Studio Code",
    "vscode": "Visual Studio Code", "code": "Visual Studio Code",
    "notepad": "Notepad", "calculator": "Calculator",
    "discord": "Discord", "steam": "Steam",
}

def _key(value: str) -> str:
    return re.sub(r"[^a-z0-9]", "", value.casefold())

class ApplicationManager:
    def __init__(self):
        self._index: dict[str, Path] | None = None

    def _start_menu_dirs(self) -> list[Path]:
        roots = [os.getenv("APPDATA"), os.getenv("PROGRAMDATA")]
        result = []
        for root in roots:
            if root:
                result.append(Path(root) / "Microsoft/Windows/Start Menu/Programs")
        return result

    def discover(self, refresh: bool = False) -> dict[str, Path]:
        if self._index is not None and not refresh:
            return self._index
        index: dict[str, Path] = {}
        for root in self._start_menu_dirs():
            if root.exists():
                try:
                    for shortcut in root.rglob("*.lnk"):
                        index.setdefault(_key(shortcut.stem), shortcut)
                except OSError:
                    log.exception("Could not scan Start Menu: %s", root)
        self._index = index
        return index

    def launch(self, name: str) -> tuple[bool, str]:
        cleaned = name.strip().strip('"')
        if not cleaned or len(cleaned) > 100 or any(c in cleaned for c in '<>:"/\\|?*'):
            return False, "Invalid application name."
        target = ALIASES.get(cleaned.casefold(), cleaned)
        # Resolve Start Menu shortcut by normalized exact match, then conservative prefix match.
        index = self.discover()
        key = _key(target)
        shortcut = index.get(key)
        if shortcut is None:
            candidates = [p for k, p in index.items() if k.startswith(key) or key.startswith(k)]
            if len(candidates) == 1:
                shortcut = candidates[0]
        try:
            if shortcut and os.name == "nt":
                os.startfile(str(shortcut))
                log.info("Launched shortcut %s", shortcut)
                return True, f"Opening {cleaned}."
            # Windows App Paths registry lookup avoids guessing installation directories.
            if os.name == "nt":
                import winreg
                for hive in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
                    path = rf"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\{cleaned}.exe"
                    try:
                        with winreg.OpenKey(hive, path) as key_handle:
                            executable, _ = winreg.QueryValue(key_handle, None)
                        os.startfile(executable)
                        return True, f"Opening {cleaned}."
                    except OSError:
                        continue
            executable = shutil.which(cleaned)
            if executable:
                import subprocess
                subprocess.Popen([executable], shell=False)
                return True, f"Opening {cleaned}."
            return False, f"Couldn't find '{cleaned}' in the Start Menu or registered application paths."
        except Exception as exc:
            log.exception("Launch failed for %s", cleaned)
            return False, f"Could not launch {cleaned}: {exc}"
