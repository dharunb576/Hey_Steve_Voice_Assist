# HEY STEVE — Phase 1

Python 3.11 Windows desktop automation foundation. This phase deliberately excludes wake-word detection, continuous listening, LLM integration, and voice authentication.

## Requirements
- Windows 11
- Python 3.11 (64-bit recommended)
- VS Code or PowerShell
- Internet connection only for installing packages / downloading the speech model

## Setup (PowerShell)
```powershell
cd path\to\HEY-STEVE
py -3.11 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
pip install -r requirements.txt
```
If PowerShell blocks activation, run:
```powershell
Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass
.\.venv\Scripts\Activate.ps1
```

## Run text mode (default; no microphone/model initialization)
```powershell
python main.py
# or
python main.py --mode text
```

Try:
- `open Chrome`
- `launch VS Code`
- `open YouTube`
- `open Gmail`
- `search for Java DSA`
- `lock my laptop`
- `volume up`
- `mute`
- `cancel shutdown`

Type `help` for a short guide and `exit` to quit.

## Run one-shot voice test
```powershell
python main.py --mode voice --record-seconds 5 --model base.en
```
The model downloads on first use. For a lighter/faster initial test use `tiny.en`; `base.en` may be more accurate but takes more resources. This is push-to-record testing only, not background listening.

If microphone access fails, check Windows Settings → Privacy & security → Microphone, then confirm the correct input device is the Windows default.

## Safety
- Shutdown, restart, and sleep require typing exactly `YES` at the confirmation prompt.
- Lock Windows does not require confirmation.
- The router dispatches only known actions. It does not pass arbitrary text to PowerShell, CMD, or a shell.
- Do not test shutdown/restart while unsaved work is open. Test confirmation first, then cancel at the prompt. To test cancellation of an already scheduled Windows shutdown, use `cancel shutdown`.

## Tests
```powershell
python -m unittest discover -s tests -v
```
The router tests use fake automation backends and do not perform real Windows actions.

## Application discovery
The launcher indexes `.lnk` shortcuts under the current-user and all-users Start Menu Programs folders. It then checks the Windows App Paths registry and finally `PATH`. Add a Start Menu shortcut for applications that are installed but not discoverable. The application name is never interpreted as a terminal command.

## Notes / limitations
- Real Windows-only checks (LockWorkStation, sleep, shutdown, registry, pycaw, microphone) must be performed on Windows 11.
- Browser URLs are restricted to an allowlist; Google search terms are URL-encoded.
- pycaw volume support is Windows-only.
- Some packaged Store apps may expose Start Menu shortcuts with names different from their common names; if so, use the visible shortcut name or add a safe alias.
- Phase 2 can add wake-word/audio streaming around `Assistant.handle()` without coupling it to Windows automation.
