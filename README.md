# HumanAgent

A portable Windows x64 desktop agent. A vision model proposes one action at a time. HumanAgent compares the next screen with the previous one and keeps app-specific notes and mentor instructions in Markdown. Learning happens through these files and recent actions. Model weights stay unchanged.

## Start on Windows

1. Download [HumanAgent.exe](https://github.com/pasterpo/HumanAgent/releases/latest/download/HumanAgent.exe) to a writable folder in an interactive Windows session. The executable is unsigned and includes Python.
2. Run `./HumanAgent.exe --self-test` in PowerShell to check DPI, Tk and COM. This mode skips configuration, keyboard hooks, network calls and screen capture.
3. Start `./HumanAgent.exe --goal "Explore the toolbar in Paint"` or double-click to let the model choose a goal. On first launch enter an OpenAI-compatible base URL including its version path, API key and vision model name. For example, a local service might use `http://localhost:1234/v1`. Leave the key blank for an unauthenticated local service. The endpoint must accept Chat Completions with JPEG data URLs.
4. Focus the window you want to explore during the three-second countdown. Press **Ctrl+Shift+Space** to teach. Press **F12** to exit immediately. Esc remains available to applications.

**Run in a disposable Windows account or VM with no sensitive data.** The model receives a marked screenshot of every monitor, control labels, recent actions, mentor rules and current app notes. A remote service can therefore receive private information. Use a trusted endpoint. A model can misinterpret screen content, change files or interact with signed-in services. The agent has no application or folder allowlist or shortcut denylist. Windows user permissions, protected desktops and input restrictions still apply.

## Teach and resume

The topmost Mentor Interrupt window pauses automation. Type a rule, warning or task and press Enter or **Send & Resume**. Check **Replace the current goal** or start with `Task:` or `Goal:` to force a switch. Other messages go directly to the next observation so the model can interpret them in context. A blank submission resumes. Closing the popup stops the program.

A pending reply is discarded on interruption. An HTTP request already transmitted can still complete at the server. F12 cannot undo actions already sent to Windows.

An assigned goal pauses on completion until the next mentor message. Add `--exit-on-done` with `--goal` to quit after completion. Autonomous exploration continues with another goal. HTTP 429 and 503 trigger retries after 2, 4, 8 and 15 seconds. A persistent API error opens the popup. For incorrect credentials, stop the program, edit the configuration and relaunch.

## Local files

All runtime files live next to the executable or, in source mode, next to `main.py`.

| File | Contents |
| --- | --- |
| `config.json` | Base URL, model and API key in plain text. Keep this file private. |
| `skills/human_rules.md` | Saved mentor messages. The entire file is included in every decision. |
| `skills/<process>.md` | Concise notes for the application that received the preceding action. |

Review these editable files for stale advice. For a discovery to be saved, the model must report a lesson and the next observation must show a change. This is a heuristic. Unrelated changes can lead to incorrect notes. No local screenshot archive is created.

## Diagnostics and development

Run `./HumanAgent.exe --benchmark 8` for eight offline captures. Images stay in memory. The UIA timing excludes JPEG encoding, screen capture and model latency. Scans use the foreground window and primary taskbar only, with a five-level limit, cached properties and at most 160 marks. The scanner processes returned controls even if a Windows provider takes longer than 155 ms. It allows up to an extra second to look for an interactive target when needed. Individual provider calls can take longer. A partial scan may omit elements.

If you see `0 marks`, the model receives the screenshot and a request to use keyboard navigation. HumanAgent rejects unknown click IDs. If the model reports completion after typing and the original window has not been observed again, the mentor popup asks you to check the result. Always review the destination window before relying on a completion message.

Build from this directory on x64 Windows with a Python installation that includes Tk. Tested with CPython 3.14.3.

```powershell
py -3.14 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m unittest -v
.\.venv\Scripts\pyinstaller.exe build.spec
.\dist\HumanAgent.exe --self-test
```

The build emits a one-file console application at `dist/HumanAgent.exe`. The tests use temporary storage, mocked actions and simulated model responses. The popup test needs an interactive desktop.
