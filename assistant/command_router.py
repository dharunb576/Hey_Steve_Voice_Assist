
from __future__ import annotations

from dataclasses import dataclass
import re

from automation.applications import ApplicationManager
from automation.browser import BrowserManager
from automation.system_control import SystemController


@dataclass
class CommandResult:
    success: bool
    message: str
    confirmation_required: bool = False
    action: str | None = None
    argument: str | None = None


class CommandRouter:
    """Deterministic phrase router. Never executes arbitrary user commands."""

    def __init__(self, apps=None, browser=None, system=None):
        self.apps = apps or ApplicationManager()
        self.browser = browser or BrowserManager()
        self.system = system or SystemController()
        self._pending: tuple[str, str | None] | None = None

    @staticmethod
    def normalize(text: str) -> str:
        return re.sub(
            r"\s+", " ", text.strip().lower().rstrip(".!?")
        )

    def route(self, raw: str) -> CommandResult:
        text = self.normalize(raw)

        if not text:
            return CommandResult(False, "Please say or type a command.")

        if text in {"help", "what can you do", "show commands"}:
            return CommandResult(
                True,
                "Try: open Chrome; open Camera; open Settings; "
                "open YouTube; search for Java DSA; lock my laptop; "
                "volume up; volume down; mute; unmute."
            )

        # Lock
        if text in {
            "lock",
            "lock windows",
            "lock my laptop",
            "lock computer",
        }:
            return self._run("lock")

        # Shutdown / restart / sleep require confirmation.
        if any(x in text for x in (
            "shut down", "shutdown", "power off"
        )):
            return self._confirm("shutdown")

        if any(x in text for x in ("restart", "reboot")):
            return self._confirm("restart")

        if any(x in text for x in (
            "sleep", "go to sleep", "put my laptop to sleep"
        )):
            return self._confirm("sleep")

        if text in {
            "cancel shutdown",
            "abort shutdown",
            "cancel scheduled shutdown",
        }:
            return self._run("cancel_shutdown")

        # Volume controls.
        if text in {
            "volume up",
            "increase volume",
            "turn volume up",
            "louder",
            "increase the volume",
        }:
            return self._run("volume_up")

        if text in {
            "volume down",
            "decrease volume",
            "turn volume down",
            "quieter",
            "decrease the volume",
        }:
            return self._run("volume_down")

        if text in {
            "mute",
            "mute volume",
            "mute audio",
            "turn off sound",
        }:
            return self._run("mute")

        if text in {
            "unmute",
            "unmute volume",
            "unmute audio",
            "turn on sound",
        }:
            return self._run("unmute")

        # Default browser.
        if text in {
            "open browser",
            "open default browser",
            "launch browser",
        }:
            return self._run("browser")

        # Google search.
        search = re.match(
            r"^(?:search(?: google)?(?: for)?|google)\s+(.+)$",
            text,
        )

        if search:
            return self._run("search", search.group(1))

        # Application / website launching.
        website = re.match(
            r"^(?:open|go to|visit|launch)\s+(.+)$",
            text,
        )

        if website:
            target = website.group(1).strip()

            # Normalize common Windows app names.
            app_aliases = {
                "my camera": "camera",
                "windows camera": "camera",
                "camera app": "camera",
                "windows settings": "settings",
                "system settings": "settings",
                "setting": "settings",
            }

            target = app_aliases.get(target, target)

            if target in {
                "youtube",
                "google",
                "github",
                "gmail",
            }:
                return self._run("website", target)

            if target in {"browser", "default browser"}:
                return self._run("browser")

            return self._run("app", target)

        return CommandResult(
            False,
            "I didn't recognize that command. Type 'help' to see examples.",
        )

    def _confirm(self, action: str) -> CommandResult:
        self._pending = (action, None)

        return CommandResult(
            True,
            f"This will {action.replace('_', ' ')} your computer. Continue?",
            True,
            action,
        )

    def confirm_pending(self) -> CommandResult:
        if not self._pending:
            return CommandResult(
                False,
                "There is no pending action to confirm.",
            )

        action, argument = self._pending
        self._pending = None

        return self._run(action, argument)

    def clear_pending(self) -> None:
        self._pending = None

    def _run(
        self,
        action: str,
        argument: str | None = None,
    ) -> CommandResult:
        try:
            if action == "app":
                ok, msg = self.apps.launch(argument or "")

            elif action == "website":
                ok, msg = self.browser.open_website(argument or "")

            elif action == "browser":
                ok, msg = self.browser.open_default()

            elif action == "search":
                ok, msg = self.browser.search_google(argument or "")

            else:
                ok, msg = self.system.execute(action)

            return CommandResult(
                ok,
                msg,
                action=action,
                argument=argument,
            )

        except Exception as exc:
            return CommandResult(
                False,
                f"Command failed: {exc}",
                action=action,
            )
