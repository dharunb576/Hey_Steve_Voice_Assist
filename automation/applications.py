
from __future__ import annotations

import os
import re
import shutil
import logging
import subprocess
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
    "calc": "Calculator",
    "discord": "Discord",
    "steam": "Steam",
    "camera": "Camera",
    "settings": "Settings",
    "setting": "Settings",
}

# Windows applications with reliable direct launch commands.
BUILTIN_APPS = {
    "notepad": ["notepad.exe"],
    "calculator": ["calc.exe"],
    "calc": ["calc.exe"],
}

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
        return [
            Path(root) / "Microsoft/Windows/Start Menu/Programs"
            for root in roots if root
        ]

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
        normalized = cleaned.casefold()

        if (
            not cleaned
            or len(cleaned) > 100
            or any(c in cleaned for c in '<>:"/\\|?*')
        ):
            return False, "Invalid application name."

        if os.name != "nt":
            return False, "Application launching is supported only on Windows."

        try:
            # 1. Launch built-in Windows applications directly.
            if normalized in BUILTIN_APPS:
                subprocess.Popen(
                    BUILTIN_APPS[normalized],
                    shell=False
                )
                log.info("Launched built-in application: %s", normalized)
                return True, f"Opening {cleaned}."

            # 2. Launch Windows URI applications.
            if normalized in APP_URIS:
                os.startfile(APP_URIS[normalized])
                log.info("Launched Windows URI: %s", normalized)
                return True, f"Opening {cleaned}."

            # 3. Resolve application aliases.
            target = ALIASES.get(normalized, cleaned)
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

            if shortcut:
                os.startfile(str(shortcut))
                log.info("Launched shortcut: %s", shortcut)
                return True, f"Opening {cleaned}."

            # 4. Search Windows App Paths registry.
            import winreg

            for hive in (
                winreg.HKEY_CURRENT_USER,
                winreg.HKEY_LOCAL_MACHINE,
            ):
                registry_path = (
                    rf"SOFTWARE\Microsoft\Windows\CurrentVersion"
                    rf"\App Paths\{target}.exe"
                )

                try:
                    with winreg.OpenKey(hive, registry_path) as handle:
                        executable, _ = winreg.QueryValue(handle, None)

                    os.startfile(executable)
                    return True, f"Opening {cleaned}."

                except OSError:
                    continue

            # 5. Search PATH.
            executable = shutil.which(target)

            if executable:
                subprocess.Popen([executable], shell=False)
                return True, f"Opening {cleaned}."

            return False, (
                f"Couldn't find '{cleaned}' in Start Menu, "
                "App Paths or PATH."
            )

        except Exception as exc:
            log.exception("Launch failed for %s", cleaned)
            return False, f"Could not launch {cleaned}: {exc}"
