import unittest
from assistant.command_router import CommandRouter

class FakeApps:
    def launch(self, name): return True, f"app:{name}"
class FakeBrowser:
    def open_default(self): return True, "browser"
    def open_website(self, name): return True, f"site:{name}"
    def search_google(self, query): return True, f"search:{query}"
class FakeSystem:
    def execute(self, action): return True, f"system:{action}"

class RouterTests(unittest.TestCase):
    def setUp(self):
        self.router = CommandRouter(FakeApps(), FakeBrowser(), FakeSystem())
    def test_open_app(self):
        self.assertEqual(self.router.route("Open Chrome").message, "app:chrome")
    def test_website(self):
        self.assertEqual(self.router.route("Open YouTube").message, "site:youtube")
    def test_search(self):
        self.assertEqual(self.router.route("Search for Java DSA").message, "search:java dsa")
    def test_lock(self):
        self.assertEqual(self.router.route("Lock my laptop").message, "system:lock")
    def test_shutdown_confirmation(self):
        result = self.router.route("Shut down my laptop")
        self.assertTrue(result.confirmation_required)
        self.assertEqual(self.router.confirm_pending().message, "system:shutdown")
    def test_cancel_confirmation(self):
        self.router.route("restart")
        self.router.clear_pending()
        self.assertFalse(self.router.confirm_pending().success)
    def test_unknown(self):
        self.assertFalse(self.router.route("do something random").success)
    def test_sleep_confirmation(self):
        self.assertTrue(self.router.route("put my laptop to sleep").confirmation_required)

if __name__ == "__main__":
    unittest.main()
