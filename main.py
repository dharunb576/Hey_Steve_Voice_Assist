from __future__ import annotations
import argparse
import logging
from assistant.command_router import CommandRouter
from assistant.brain import Assistant
from speech.microphone import record_audio
from speech.recognition import SpeechRecognizer
from config import LOG_DIR

def setup_logging() -> None:
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
        handlers=[logging.FileHandler(LOG_DIR / "hey_steve.log", encoding="utf-8"),
                  logging.StreamHandler()]
    )

def main() -> None:
    parser = argparse.ArgumentParser(description="HEY STEVE - Phase 1")
    parser.add_argument("--mode", choices=("text", "voice"), default="text",
                        help="text command mode or one-shot microphone test mode")
    parser.add_argument("--record-seconds", type=float, default=5.0)
    parser.add_argument("--model", default="base.en",
                        help="Faster-Whisper model name (e.g. tiny.en, base.en)")
    args = parser.parse_args()
    setup_logging()
    assistant = Assistant(CommandRouter())
    recognizer = None

    print("\nHEY STEVE | Phase 1")
    print("Type 'help' for examples, 'exit' to quit.\n")
    while True:
        try:
            if args.mode == "voice":
                if recognizer is None:
                    recognizer = SpeechRecognizer(args.model)
                audio_path = record_audio(args.record_seconds)
                command = recognizer.transcribe(audio_path)
                print(f"You said: {command}")
            else:
                command = input("You > ").strip()
            if command.lower() in {"exit", "quit", "close assistant"}:
                print("HEY STEVE: Goodbye.")
                break
            if not command:
                continue
            result = assistant.handle(command)
            if result.confirmation_required:
                answer = input(f"{result.message} Type YES to confirm: ").strip()
                if answer == "YES":
                    result = assistant.confirm()
                else:
                    assistant.cancel_pending()
                    print("HEY STEVE: Cancelled.")
                    continue
            print(f"HEY STEVE: {result.message}")
        except KeyboardInterrupt:
            print("\nHEY STEVE: Exiting.")
            break
        except Exception:
            logging.getLogger(__name__).exception("Unexpected main-loop failure")
            print("HEY STEVE: Something went wrong. See logs/hey_steve.log.")

if __name__ == "__main__":
    main()
