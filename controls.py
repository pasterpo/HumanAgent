import os
import queue
import threading

import keyboard


class Controls:
    def __init__(self):
        self.pause_event = threading.Event()
        self.events = queue.Queue()
        self.handles = []

    def interrupt(self):
        self.pause_event.set()
        self.events.put("OPEN_MENTOR")

    def install(self):
        # A key hook also fires if a modifier is held down.
        self.handles.append(keyboard.on_press_key("f12", lambda event: os._exit(0)))
        self.handles.append(keyboard.add_hotkey("ctrl+shift+space", self.interrupt))

    def close(self):
        for remove in self.handles:
            remove()
        self.handles.clear()
