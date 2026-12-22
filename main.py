import ctypes
try:
    _hr = ctypes.windll.shcore.SetProcessDpiAwareness(2)
    if _hr and _hr != -2147024891:  # E_ACCESSDENIED if already configured
        raise OSError(_hr)
except (AttributeError, OSError):
    ctypes.windll.user32.SetProcessDPIAware()

import argparse
import queue
import sys
import threading
import tkinter as tk
from urllib.error import HTTPError

import perception
import brain
import executor
from config import load_config
from controls import Controls
from memory import Memory


def request(settings, frame, rules, context, cancel):
    """Cancel the wait immediately, even while a socket is blocked in urlopen."""
    replies = queue.Queue()

    def call():
        try:
            replies.put(brain.decide(settings, frame, rules, context, cancel))
        except Exception as exc:
            replies.put(exc)

    threading.Thread(target=call, daemon=True, name="VLM").start()
    while not cancel.is_set():
        try:
            result = replies.get(timeout=.05)
        except queue.Empty:
            continue
        if isinstance(result, Exception):
            raise result
        return result
    raise brain.Interrupted


class Agent:
    def __init__(self, settings, controls, memory, goal):
        self.settings = settings
        self.controls = controls
        self.memory = memory
        self.goal = goal
        self.assigned = bool(goal)
        self.mentor = ""
        self.history = []
        self.previous = None
        self.unseen_edit = None
        self.cancel = threading.Event()
        self.active = threading.Event()
        self.active_before_pause = True
        self.stop = threading.Event()
        self.lock = threading.Lock()
        self.error = ""
        self.failures = 0

    def pause(self):
        with self.lock:
            self.active_before_pause = self.active.is_set()
            self.active.clear()
            self.cancel.set()

    def resume(self, message="", change_goal=False):
        with self.lock:
            if message:
                self.memory.teach(message)
                self.mentor = message
                if (change_goal or not self.active_before_pause
                        or message.lower().startswith(("goal:", "task:", "switch to "))):
                    self.goal = message
                    self.assigned = True
                    self.history.clear()
            # Never relate a user action in the popup to a previous prediction.
            self.previous = None
            self.unseen_edit = None
            self.error = ""
            self.failures = 0
            self.cancel = threading.Event()
            self.controls.pause_event.clear()
            self.active.set()

    def cancelled(self, token):
        return token.is_set() or self.controls.pause_event.is_set() or self.stop.is_set()

    def check(self, token):
        if self.cancelled(token):
            raise brain.Interrupted

    def step(self, token):
        self.check(token)
        frame = perception.capture()
        self.check(token)
        if not frame.hwnd or frame.hwnd != perception.foreground():
            return
        with self.lock:
            self.check(token)
            rules, notes = self.memory.read(frame.app)
            old = self.previous
            change = frame.diff(old) if old else {}
            if old and self.history and self.history[-1]["action"] == "type":
                self.unseen_edit = (old.hwnd, old.app)
            if self.unseen_edit and frame.hwnd == self.unseen_edit[0]:
                self.unseen_edit = None
            context = {
                "goal": self.goal or "Choose a learning goal and keep it in the status.",
                "latest_mentor_message": self.mentor, "recent_steps": self.history[-7:],
                "app": frame.app, "app_notes": notes, "current_marks": frame.elements,
                "partial_scan": frame.partial, "previous_app": old.app if old else None,
                "observed_changes": change, "last_error": self.error,
                "typing_result_not_observed_in": self.unseen_edit[1] if self.unseen_edit else None,
            }
        mode = "" if frame.elements else " | keyboard navigation"
        print(f"{frame.app} | {len(frame.elements)} marks | UIA {frame.elapsed_ms:.0f} ms{mode}")
        step = request(self.settings, frame, rules, context, token)
        self.check(token)
        if frame.hwnd != perception.foreground():
            print("Focus changed. Refreshing the observation.")
            return
        with self.lock:
            self.check(token)
            if step["action"] == "done" and self.unseen_edit:
                self.error = (f"Unable to verify typing in {self.unseen_edit[1]}. "
                              "Focus changed. Check the text before resuming.")
                print(self.error, flush=True)
                self.controls.interrupt()
                return
            # Require a new observation, a real change and the model's confirmation.
            if (old and not self.unseen_edit and step["new_learning"] and self.history[-1]["action"] != "wait"
                    and (change["app_changed"] or change["added"] or change["removed"]
                         or change["changed_pixels_of_14400"] >= 30)):
                self.memory.record(old.app, step["new_learning"])
        print(f'{step["action"]} | {step["thought"]}', flush=True)
        executor.execute(step, frame.elements, lambda: self.cancelled(token))
        with self.lock:
            self.check(token)
            self.failures = 0
            self.error = ""
            self.history = (self.history + [step])[-7:]
            inferred, separator, _ = step["thought"].partition("|")
            if separator and inferred.strip() and (self.mentor or not self.goal):
                if self.mentor and inferred.strip() != self.goal:
                    self.assigned = True
                self.goal = inferred.strip()
            self.mentor = ""
            self.previous = frame
            if step["action"] == "done":
                self.previous = None
                if self.assigned:
                    self.active.clear()
                    if self.settings.get("exit_on_done"):
                        self.controls.events.put("COMPLETE")
                    else:
                        print("Model reports done. Check the result. Ctrl+Shift+Space for another task, F12 to exit.")
                else:
                    self.goal = ""
                    self.history.clear()
                    print("Choosing another learning goal.")

    def run(self):
        try:
            with perception.session():
                perception.initialize()
                while not self.stop.is_set():
                    if not self.active.wait(.1):
                        continue
                    token = self.cancel
                    if token.wait(.4):
                        continue
                    try:
                        self.step(token)
                    except brain.Interrupted:
                        continue
                    except Exception as exc:
                        with self.lock:
                            if self.cancelled(token):
                                continue
                            self.failures += 1
                            self.error = f"{type(exc).__name__}: {exc}"
                            print("Step failed |", self.error)
                            if isinstance(exc, HTTPError) or self.failures >= 3:
                                self.controls.interrupt()
                        token.wait(1)
        except Exception as exc:
            print("Worker startup failed:", exc, file=sys.stderr)
            self.controls.events.put("FAILED")


class Mentor:
    def __init__(self, root, agent):
        self.root = root
        self.agent = agent
        self.popup = None
        self.failed = False

    def poll(self):
        try:
            while True:
                event = self.agent.controls.events.get_nowait()
                if event == "OPEN_MENTOR":
                    self.open()
                elif event in ("FAILED", "COMPLETE"):
                    self.failed = event == "FAILED"
                    self.root.quit()
                    return
        except queue.Empty:
            self.root.after(30, self.poll)

    def open(self):
        if self.popup is not None:
            self.popup.lift()
            self.entry.focus_force()
            return
        self.previous_window = perception.foreground()
        self.agent.pause()
        window = self.popup = tk.Toplevel(self.root)
        window.title("HumanAgent  |  Mentor Interrupt")
        window.attributes("-topmost", True)
        window.resizable(False, False)
        window.configure(bg="#132238", padx=24, pady=22)
        window.protocol("WM_DELETE_WINDOW", self.root.quit)

        def label(text, color, size, weight="normal"):
            return tk.Label(window, text=text, font=("Segoe UI", size, weight), anchor="w",
                            fg=color, bg="#132238", wraplength=465, justify="left")

        label("PAUSED    /    HUMANAGENT", "#63e5cb", 9, "bold").pack(fill="x")
        label("Mentor Interrupt", "white", 19, "bold").pack(fill="x", pady=(4, 8))
        if self.agent.error:
            label(self.agent.error[:240], "#ffbc97", 10).pack(fill="x", pady=(0, 8))
        label("Teach a rule or give a new task. Your message is saved locally.",
              "#c1d2e5", 10).pack(fill="x")
        self.entry = tk.Entry(window, width=48, font=("Segoe UI", 12), relief="flat",
                              bg="#f7fafc", fg="#14243a", insertbackground="#14243a")
        self.entry.pack(fill="x", ipady=7, pady=(12, 8))
        self.change = tk.BooleanVar(master=window)
        tk.Checkbutton(window, text="Replace the current goal", variable=self.change,
                       font=("Segoe UI", 10), bg="#132238", fg="white", selectcolor="#132238",
                       activebackground="#132238", activeforeground="#63e5cb",
                       highlightthickness=0).pack(anchor="w")
        self.status = label("F12 exits immediately. Closing this window stops the agent.",
                            "#aabfd6", 9)
        self.status.pack(fill="x", pady=(10, 14))
        tk.Button(window, text="Send & Resume", command=self.submit, font=("Segoe UI", 11, "bold"),
                  bg="#63e5cb", activebackground="#aeffeb", fg="#102437",
                  relief="flat", cursor="hand2", pady=7).pack(fill="x")
        window.bind("<Return>", self.submit)
        window.update_idletasks()
        x = (window.winfo_screenwidth()-window.winfo_width())//2
        y = (window.winfo_screenheight()-window.winfo_height())//2
        window.geometry(f"+{max(x, 0)}+{max(y, 0)}")
        self.entry.focus_force()

    def submit(self, event=None):
        message = self.entry.get().strip()
        try:
            self.agent.resume(message, self.change.get())
        except OSError as exc:
            self.status.config(text=str(exc), fg="#ffbc97")
            return
        self.popup.destroy()
        self.popup = None
        if self.previous_window:
            ctypes.windll.user32.SetForegroundWindow(self.previous_window)


def self_test(count):
    awareness = ctypes.c_int()
    if hasattr(ctypes.windll, "shcore"):
        if ctypes.windll.shcore.GetProcessDpiAwareness(None, ctypes.byref(awareness)) or awareness.value != 2:
            raise RuntimeError(f"DPI awareness is {awareness.value}, expected 2")
    root = tk.Tk()
    root.withdraw()
    root.update()
    root.destroy()
    errors = queue.Queue()

    def probe():
        try:
            with perception.session():
                perception.initialize()
                if perception.comtypes.client.gen_dir is not None:
                    raise RuntimeError("COM wrapper cache is enabled")
                for _ in range(count):
                    frame = perception.capture()
                    if not frame.jpeg.startswith(b"\xff\xd8"):
                        raise RuntimeError("Invalid JPEG")
                    print(f"UIA={frame.elapsed_ms:.1f}ms marks={len(frame.elements)} partial={frame.partial}")
        except Exception as exc:
            errors.put(exc)

    worker = threading.Thread(target=probe, name="UIA probe", daemon=True)
    worker.start()
    worker.join(30 + count*5)
    if worker.is_alive():
        raise TimeoutError("COM probe timed out")
    if not errors.empty():
        raise errors.get()
    print(f"PASS | DPI={awareness.value} | Tk {tk.TkVersion} | COM/UIA worker | in-memory wrappers")


def main():
    parser = argparse.ArgumentParser(description="HumanAgent for Windows")
    parser.add_argument("--self-test", action="store_true", help="Offline startup check")
    parser.add_argument("--benchmark", type=int, default=0, help="Offline capture/scan count")
    parser.add_argument("--goal", default="", help="Optional initial task")
    parser.add_argument("--exit-on-done", action="store_true", help="Exit after completing an assigned goal")
    args = parser.parse_args()
    if args.self_test or args.benchmark:
        self_test(args.benchmark)
        return 0
    print("HumanAgent | Ctrl+Shift+Space to teach and pause | F12 to exit")
    print("Live mode sends all visible monitors, UI labels and notes to your configured model.")
    print("It can change files and use your signed-in apps. Use a disposable Windows session.")
    settings = load_config()
    settings["exit_on_done"] = args.exit_on_done
    controls = Controls()
    agent = Agent(settings, controls, Memory(), args.goal)
    root = tk.Tk()
    root.withdraw()
    mentor = Mentor(root, agent)
    try:
        controls.install()
        mentor.poll()
        threading.Thread(target=agent.run, daemon=True, name="Desktop worker").start()
        print("Starting in 3 seconds. Focus the window you want to explore.", flush=True)
        root.after(3000, lambda: None if controls.pause_event.is_set() else agent.active.set())
        root.mainloop()
    finally:
        agent.stop.set()
        agent.cancel.set()
        controls.close()
        root.destroy()
    return int(mentor.failed)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as error:
        print(f"HumanAgent startup failed: {error}", file=sys.stderr)
        if sys.stdin.isatty() and "--self-test" not in sys.argv and "--benchmark" not in sys.argv:
            input("Press Enter to close.")
        sys.exit(1)
