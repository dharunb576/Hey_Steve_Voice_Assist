
from __future__ import annotations

import os
import re
import shutil
import logging
from pathlib import Path

log = logging.getLogger(__name__)

ALIASES = {
    "chrome": "Google Chrome",
    "google chrome": "Google Chrome",
    "edge": "Microsoft Edge",
    "vs code": "Visual Studio Code",
    "vscode": "Visual Studio Code",
    "code": "Visual Studio Code",
    "notepad": "Notepad",
    "calculator": "Calculator",
    "discord": "Discord",
    "steam": "Steam",
    "camera": "Camera",
    "settings": "Settings",
    "setting": "Settings",
}

# Windows apps that can be opened through their application URI.
APP_URIS = {
    "camera": "microsoft.windows.camera:",
    "settings": "ms-settings:",
    "setting": "ms-settings:",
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
                result.append(
                    Path(root) / "Microsoft/Windows/Start Menu/Programs"
                )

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

        if (
            not cleaned
            or len(cleaned) > 100
            or any(c in cleaned for c in '<>:"/\\|?*')
        ):
            return False, "Invalid application name."

        if os.name != "nt":
            return False, "Application launching is supported only on Windows."

        # Handle Windows URI-based apps first.
        uri = APP_URIS.get(cleaned.casefold())

        if uri:
            try:
                os.startfile(uri)
                log.info("Launched Windows app URI: %s", uri)
                return True, f"Opening {cleaned}."
            except Exception as exc:
                log.exception("Could not open Windows app URI: %s", uri)
                return False, f"Could not open {cleaned}: {exc}"

        target = ALIASES.get(cleaned.casefold(), cleaned)
        index = self.discover()
        key = _key(target)

        shortcut = index.get(key)

        if shortcut is None:
            candidates = [
                path for item_key, path in index.items()
                if item_key.startswith(key) or key.startswith(item_key)
            ]

            if len(candidates) == 1:
                shortcut = candidates[0]

        try:
            if shortcut:
                os.startfile(str(shortcut))
                log.info("Launched shortcut %s", shortcut)
                return True, f"Opening {cleaned}."

            # Check Windows App Paths registry.
            import winreg

            for hive in (
                winreg.HKEY_CURRENT_USER,
                winreg.HKEY_LOCAL_MACHINE,
            ):
                registry_path = (
                    rf"SOFTWARE\Microsoft\Windows\CurrentVersion"
                    rf"\App Paths\{cleaned}.exe"
                )

                try:
                    with winreg.OpenKey(hive, registry_path) as handle:
                        executable, _ = winreg.QueryValue(handle, None)

                    os.startfile(executable)
                    return True, f"Opening {cleaned}."

                except OSError:
                    continue

            executable = shutil.which(cleaned)

            if executable:
                import subprocess

                subprocess.Popen([executable], shell=False)
                return True, f"Opening {cleaned}."

            return False, (
                f"Couldn't find '{cleaned}' in the Start Menu "
                "or registered application paths."
            )

        except Exception as exc:
            log.exception("Launch failed for %s", cleaned)
            return False, f"Could not launch {cleaned}: {exc}"
