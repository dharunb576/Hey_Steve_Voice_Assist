from __future__ import annotations
import logging, re, webbrowser
from urllib.parse import quote_plus
from config import ALLOWED_WEBSITES

log = logging.getLogger(__name__)

class BrowserManager:
    def open_default(self) -> tuple[bool, str]:
        try:
            if not webbrowser.open("https://www.google.com", new=2):
                return False, "Windows could not open the default browser."
            return True, "Opening your default browser."
        except Exception as exc:
            log.exception("Default browser launch failed")
            return False, f"Browser error: {exc}"

    def open_website(self, name: str) -> tuple[bool, str]:
        url = ALLOWED_WEBSITES.get(name.strip().lower())
        if not url:
            return False, "Website is not in the approved website list."
        try:
            webbrowser.open(url, new=2)
            return True, f"Opening {name}."
        except Exception as exc:
            log.exception("Website open failed")
            return False, f"Could not open website: {exc}"

    def search_google(self, query: str) -> tuple[bool, str]:
        query = query.strip()
        if not query or len(query) > 300 or re.search(r"[\x00-\x1f]", query):
            return False, "Search query is empty or invalid."
        url = "https://www.google.com/search?q=" + quote_plus(query)
        try:
            webbrowser.open(url, new=2)
            return True, f"Searching Google for: {query}"
        except Exception as exc:
            log.exception("Google search failed")
            return False, f"Search failed: {exc}"
