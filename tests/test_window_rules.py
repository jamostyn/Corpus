"""Checks of the page's window rules that need no window (found by the interface check)."""
import re
from pathlib import Path

_SRC = Path(__file__).resolve().parent.parent / "src"


def _read(name):
    return (_SRC / name).read_text(encoding="utf-8")


def test_progress_bar_is_in_the_page_flow():
    """Catches: the job progress bar floating over a dialog's buttons again."""
    css = _read("styles.css")
    block = css.split(".job-progress {", 1)[1].split("}", 1)[0]
    assert "position: fixed" not in block


def test_back_and_forward_say_their_names():
    """Catches: arrow glyphs alone as the only label of Back and Forward."""
    html = _read("index.html")
    assert re.search(r'id="btn-back"[^>]*>[^<]*Back</button>', html)
    assert re.search(r'id="btn-fwd"[^>]*>[^<]*Forward', html)


def test_paper_tabs_have_the_same_order_everywhere():
    """Catches: Paper info and PDF in opposite orders in the page and in the note panel."""
    html, detail = _read("index.html"), _read("paper-detail.js")
    assert html.index('data-nw-tab="info"') < html.index('data-nw-tab="pdf"')
    assert detail.index('data-subtab="info"') < detail.index('data-subtab="pdf"')


def test_back_and_forward_keys_ignore_open_dialogs():
    """Catches: Back or Forward moving the page behind an open dialog."""
    app = _read("app.js")
    assert "if (Modals.anyOpen()) return;" in app.split("Back and Forward keys, per system", 1)[1][:900]


def _block(css, selector):
    return css.split(selector + " {", 1)[1].split("}", 1)[0]


def test_dialogs_stop_above_the_pop_up_message():
    """Catches: the pop-up message (toast) lying over a dialog's footer buttons."""
    css = _read("styles.css")
    zone = int(re.search(r"--toast-zone:\s*(\d+)px", css).group(1))
    toast = _block(css, ".toast")
    bottom = int(re.search(r"bottom:\s*(\d+)px", toast).group(1))
    height = int(re.search(r"max-height:\s*(\d+)px", toast).group(1))
    assert "overflow-y: auto" in toast
    # the message's top edge is bottom + max height from the window's bottom edge
    assert zone >= bottom + height
    overlay = _block(css, ".modal-overlay")
    assert "var(--toast-zone)" in overlay.split("padding:", 1)[1].split(";", 1)[0]
    assert "max-height: 100%" in _block(css, ".modal")
