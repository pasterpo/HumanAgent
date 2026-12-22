"""One action per observation. Never translate virtual-screen points to primary-screen points."""
import time
import keyboard
import pyautogui as gui

from brain import Interrupted


def execute(step, elements, cancelled):
    def check():
        if cancelled():
            raise Interrupted

    action = step["action"]
    target = step["element_id"]
    check()
    if target is not None:
        if target not in elements:
            raise ValueError("Unknown mark. A fresh observation is required.")
        x, y = elements[target][:2]
    if action.endswith("click"):
        click = {"click": gui.click, "double_click": gui.doubleClick, "right_click": gui.rightClick}
        click[action](x, y)
    elif action == "type":
        if target is not None:
            gui.click(x, y)
        for char in step["text"].replace("\r\n", "\n"):
            check()
            if char in "\r\n\t":
                gui.press("tab" if char == "\t" else "enter", _pause=False)
            else:
                keyboard.write(char, exact=True)
    elif action == "hotkey":
        aliases = {"windows": "win", "control": "ctrl", "return": "enter", "escape": "esc"}
        keys = [aliases.get(k.lower(), k.lower()) for k in step["keys"]]
        if all(gui.platformModule.keyboardMapping.get(key) is not None for key in keys):
            gui.hotkey(*keys)
        else:
            keyboard.send("+".join(keys))
    elif action == "scroll":
        if target is not None:
            gui.moveTo(x, y)
        check()
        # PyAutoGUI's Windows backend forwards raw WHEEL_DELTA units.
        gui.scroll(120 * int(step["text"]))
    elif action == "wait":
        for _ in range(20):
            check()
            time.sleep(.05)
    elif action != "done":
        raise ValueError("Missing action implementation")
