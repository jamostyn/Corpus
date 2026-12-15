"""Sets a window's smallest size from what the page measured.

The page (window-fit.js) says how large its content needs the window to be;
this turns that into the window system's own smallest size, so the window
cannot be dragged smaller than its controls. The numbers are in page pixels
(the content area); the window frame (title bar, borders) is added here.
"""
from __future__ import annotations

import sys

_MAX = 10000


def clean(w, h):
    """Whole, sensible numbers, or None when the page sent something unusable."""
    try:
        w, h = int(round(float(w))), int(round(float(h)))
    except (TypeError, ValueError):
        return None
    if not (100 <= w <= _MAX and 100 <= h <= _MAX):
        return None
    return w, h


def grown(min_w, min_h, cur_w, cur_h):
    """The size to resize to when the window is already smaller than its new
    minimum; None when it is large enough (or its size is unknown)."""
    try:
        cur_w, cur_h = float(cur_w), float(cur_h)
    except (TypeError, ValueError):
        return None
    if cur_w >= min_w and cur_h >= min_h:
        return None
    return int(max(cur_w, min_w)), int(max(cur_h, min_h))


def set_min_size(window, w, h, cur_w=None, cur_h=None) -> bool:
    """Apply the smallest content size to one pywebview window. True when
    it was passed on; False when the numbers were unusable or this system's
    window could not be reached (the page then simply has no minimum)."""
    size = clean(w, h)
    if size is None or window is None:
        return False
    w, h = size
    try:
        window.min_size = (w, h)
        _native(window, w, h)
        bigger = grown(w, h, cur_w, cur_h)
        if bigger:
            window.resize(*bigger)
    except Exception:
        return False
    return True


def _native(window, w, h) -> None:
    native = getattr(window, "native", None)
    if native is None:
        return
    if sys.platform == "darwin":
        import AppKit
        from PyObjCTools import AppHelper

        def apply():
            frame = native.frameRectForContentRect_(AppKit.NSMakeRect(0, 0, w, h))
            native.setMinSize_(frame.size)
        AppHelper.callAfter(apply)
    elif sys.platform == "win32":
        from System import Func, Type
        from System.Drawing import Size

        def apply():
            scale = getattr(native, "_scale", 1.0)
            extra_w = native.Size.Width - native.ClientSize.Width
            extra_h = native.Size.Height - native.ClientSize.Height
            native.MinimumSize = Size(int(w * scale) + extra_w, int(h * scale) + extra_h)
        native.Invoke(Func[Type](apply))
