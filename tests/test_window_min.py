"""The window's smallest size is passed on safely (python/window_min.py)."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "python"))
import window_min as W  # noqa: E402


class _Win:
    def __init__(self):
        self.min_size, self.resized = None, None

    def resize(self, w, h):
        self.resized = (w, h)


def test_unusable_numbers_change_nothing():
    """Catches: a page that sends nonsense (0, text, huge) giving the window a broken minimum."""
    for bad in [(0, 500), ("x", 500), (500, None), (99999, 500)]:
        win = _Win()
        assert W.set_min_size(win, *bad) is False
        assert win.min_size is None
    assert W.set_min_size(None, 800, 600) is False


def test_a_window_smaller_than_its_new_minimum_is_made_larger():
    """Catches: a window left smaller than its minimum until someone drags it."""
    win = _Win()
    assert W.set_min_size(win, 900.4, 500, 700, 800) is True
    assert win.min_size == (900, 500)
    assert win.resized == (900, 800)
    win2 = _Win()
    W.set_min_size(win2, 900, 500, 1200, 800)
    assert win2.resized is None


def test_the_bridge_passes_the_right_window():
    """Catches: a pop-out's minimum applied to the main window (or the reverse)."""
    src = (Path(__file__).resolve().parent.parent / "launcher.py").read_text(encoding="utf-8")
    body = src.split("def set_min_size", 1)[1].split("def close_detached", 1)[0]
    assert "self._detached.get(key) if key else self._main_window" in body


def test_the_shipped_build_includes_the_module_and_the_page_loads_it_first():
    """Catches: window_min left out of the build, or the page code used before it loads."""
    root = Path(__file__).resolve().parent.parent
    assert "'window_min'" in (root / "pyinstaller_corpus.spec").read_text(encoding="utf-8")
    html = (root / "src" / "index.html").read_text(encoding="utf-8")
    tags = [html.index(f'<script src="{n}"></script>') for n in
            ("window-size.js", "window-fit.js", "note-workspace.js", "app.js")]
    assert tags == sorted(tags)
    assert 'id="tabs-left"' in html and 'id="tabs-right"' in html
