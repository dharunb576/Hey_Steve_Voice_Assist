import unittest
from automation.applications import ApplicationManager
from automation.browser import BrowserManager
from speech.microphone import record_audio
from speech.recognition import SpeechRecognizer

class ValidationTests(unittest.TestCase):
    def test_invalid_application_name_rejected(self):
        ok, message = ApplicationManager().launch('../malicious')
        self.assertFalse(ok)
        self.assertIn('Invalid', message)

    def test_unknown_website_rejected(self):
        ok, message = BrowserManager().open_website('not-an-approved-site')
        self.assertFalse(ok)

    def test_invalid_recording_duration_rejected_before_device_access(self):
        with self.assertRaises(ValueError):
            record_audio(0)
        with self.assertRaises(ValueError):
            record_audio(31)

    def test_missing_audio_file_reports_failure(self):
        recognizer = SpeechRecognizer.__new__(SpeechRecognizer)
        with self.assertRaises(FileNotFoundError):
            recognizer.transcribe('this-file-does-not-exist.wav')

if __name__ == '__main__':
    unittest.main()
