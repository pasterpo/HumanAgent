"""All UIA objects stay on the scanning thread. Coordinates are virtual desktop pixels."""
from collections import deque
import ctypes
from ctypes import wintypes
from dataclasses import dataclass
from io import BytesIO
import os
from pathlib import Path
from time import perf_counter

import comtypes.client
comtypes.client.gen_dir = None
import uiautomation
from uiautomation.uiautomation import _AutomationClient
import mss
from PIL import Image, ImageChops, ImageDraw, ImageFont

user32 = ctypes.windll.user32
kernel = ctypes.windll.kernel32
kernel.OpenProcess.restype = wintypes.HANDLE
kernel.QueryFullProcessImageNameW.argtypes = [
    wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD)]
kernel.CloseHandle.argtypes = [wintypes.HANDLE]
user32.FindWindowW.restype = wintypes.HWND
user32.GetForegroundWindow.restype = wintypes.HWND


def foreground():
    return user32.GetForegroundWindow()


def app_name(hwnd):
    pid = wintypes.DWORD()
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    handle = kernel.OpenProcess(0x1000, False, pid.value)
    if handle:
        try:
            size = wintypes.DWORD(32768)
            path = ctypes.create_unicode_buffer(size.value)
            if kernel.QueryFullProcessImageNameW(handle, 0, path, ctypes.byref(size)):
                return Path(path.value).stem
        finally:
            kernel.CloseHandle(handle)
    return "desktop"


def session():
    # Keep the apartment alive across steps for the library's singleton COM client.
    return uiautomation.UIAutomationInitializerInThread()


def initialize():
    with uiautomation.UIAutomationInitializerInThread():
        _AutomationClient.instance().IUIAutomation.CreateCacheRequest()


def scan(monitors, max_depth=5, budget=0.155):
    with uiautomation.UIAutomationInitializerInThread():
        return _walk(monitors, min(max_depth, 5), perf_counter() + budget)


_TARGETS = {"ButtonControl", "EditControl", "DocumentControl", "MenuItemControl",
            "TabItemControl", "ListItemControl", "HyperlinkControl", "ComboBoxControl",
            "CheckBoxControl", "RadioButtonControl", "TreeItemControl", "SplitButtonControl"}


def _walk(monitors, depth_limit, deadline):
    api = _AutomationClient.instance().IUIAutomation
    request = api.CreateCacheRequest()
    for prop in (30001, 30003, 30005, 30022):  # bounds, type, name, offscreen
        request.AddProperty(prop)
    condition = api.CreateTrueCondition()
    pending = deque()
    regions = []
    seen = set()
    partial = False
    app_target = False
    # Deadlines govern starting provider calls. A completed cache is useful even
    # when the provider itself took longer than the normal budget.
    slow_deadline = deadline + 1.0
    tray = user32.FindWindowW("Shell_TrayWnd", None)
    foreground_is_tray = foreground() == tray
    if not foreground_is_tray:
        try:
            active = uiautomation.GetForegroundControl()
            if active:
                pending.append((active.Element, 0, True))
        except (OSError, comtypes.COMError):
            pass
    # Resolve the exact HWND first to avoid any implicit desktop-tree search.
    if tray:
        try:
            taskbar = uiautomation.Control(ClassName="Shell_TrayWnd",
                                           element=api.ElementFromHandle(tray))
            pending.append((taskbar.Element, 0, False))
        except (OSError, comtypes.COMError):
            pass
    first = True
    while pending and len(regions) < 160:
        parent, depth, in_app = pending.popleft()
        if depth >= depth_limit:
            continue
        now = perf_counter()
        if not first and (now >= slow_deadline or (now >= deadline and app_target and depth)):
            return regions, True
        first = False
        try:
            # TreeScope_Children only. Cache four properties in one provider call.
            children = parent.FindAllBuildCache(2, condition, request)
            count = children.Length
            partial |= count > 256
            for index in range(min(count, 256)):
                if len(regions) >= 160:
                    return regions, True
                child = children.GetElement(index)
                bounds = child.CachedBoundingRectangle
                if child.CachedIsOffscreen or bounds.left >= bounds.right or bounds.top >= bounds.bottom:
                    continue
                pieces = []
                for monitor in monitors:
                    l = max(bounds.left, monitor["left"])
                    t = max(bounds.top, monitor["top"])
                    r = min(bounds.right, monitor["left"] + monitor["width"])
                    b = min(bounds.bottom, monitor["top"] + monitor["height"])
                    if l < r and t < b:
                        pieces.append((l, t, r, b))
                if not pieces:
                    continue
                box = max(pieces, key=lambda p: (p[2]-p[0]) * (p[3]-p[1]))
                kind = uiautomation.ControlTypeNames.get(child.CachedControlType, "Control")
                name = " ".join((child.CachedName or "").split())[:100]
                if depth + 1 < depth_limit and kind not in {
                    "TextControl", "ImageControl", "ButtonControl", "SeparatorControl",
                    "CheckBoxControl", "RadioButtonControl", "ThumbControl", "ProgressBarControl"
                }:
                    pending.append((child, depth + 1, in_app))
                if not name and kind in {"PaneControl", "GroupControl", "CustomControl"}:
                    continue
                if kind in _TARGETS and (in_app or foreground_is_tray):
                    app_target = True
                if box not in seen:
                    regions.append((box, name, kind))
                    seen.add(box)
        except (OSError, comtypes.COMError, ValueError):
            # A window or control may disappear during enumeration.
            continue
    return regions, partial or bool(pending)


def mark(image, regions, origin):
    draw = ImageDraw.Draw(image)
    try:
        font = ImageFont.truetype(str(Path(os.environ["WINDIR"]) / "Fonts/arialbd.ttf"), 15)
    except (OSError, KeyError):
        font = ImageFont.load_default(size=15)
    elements = {}
    labels = []
    for number, (box, name, kind) in enumerate(regions, 1):
        l, t, r, b = box
        elements[number] = ((l+r)//2, (t+b)//2, name, kind)
        x, y = l-origin[0], t-origin[1]
        rect = (x, y, r-1-origin[0], b-1-origin[1])
        draw.rectangle(rect, outline="#06162a", width=3)
        draw.rectangle(rect, outline="#00f5ff", width=1)
        label = f"[{number}]"
        width = int(draw.textlength(label, font=font)) + 9
        x = max(0, min(x, image.width-width))
        y = max(0, min(y, image.height-21))
        for offset in (0, -21, 21, 42, -42):
            row = y + offset
            if 0 <= row <= image.height-21 and not any(
                abs(row-yy) < 21 and x < xx+ww and xx < x+width
                for xx, yy, ww, _ in labels
            ):
                y = row
                break
        labels.append((x, y, width, label))
    for x, y, width, label in labels:
        draw.rectangle((x, y, x+width-1, y+19), fill="#ffed52", outline="#07111f")
        draw.text((x+4, y+1), label, fill="#080e19", font=font)
    return elements


@dataclass
class Frame:
    hwnd: int
    app: str
    jpeg: bytes
    elements: dict
    preview: Image.Image
    elapsed_ms: float
    partial: bool

    def diff(self, old):
        before = set(old.elements.values())
        after = set(self.elements.values())
        delta = ImageChops.difference(self.preview, old.preview)
        changed = sum(delta.histogram()[16:])
        return {"app_changed": self.app != old.app, "added": sorted(after-before)[:12],
                "removed": sorted(before-after)[:12], "changed_pixels_of_14400": changed}


def capture():
    hwnd = foreground()
    with mss.MSS() as screen:
        monitors = screen.monitors
        start = perf_counter()
        regions, partial = scan(monitors[1:])
        elapsed = (perf_counter()-start)*1000
        shot = screen.grab(monitors[0])
    image = Image.frombytes("RGB", shot.size, shot.bgra, "raw", "BGRX")
    preview = image.resize((160, 90)).convert("L")
    elements = mark(image, regions, (shot.left, shot.top))
    data = BytesIO()
    image.save(data, format="JPEG", quality=75)
    return Frame(hwnd, app_name(hwnd), data.getvalue(), elements, preview, elapsed, partial)
