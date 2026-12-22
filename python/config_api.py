"""Corpus — /api/config, /api/tooltips, /api/pick-corpus blueprint.

Extracted from server.py on 2026-08-16 (Wave-3 blueprint split).

Owns:
  * Config store (plain JSON at ~/.corpus/config.json).
  * Secret store (OS Keychain via `keyring`; plain text in config.json only when the person agrees).
  * `_apply_env` — wires config values into env vars the extract
    scripts consume. Called from `/api/config` POST and from
    `server.init_app()` at boot.
  * `/api/config` GET / POST endpoints.
  * `/api/tooltips` GET.
  * `/api/pick-corpus` POST + `_bridge` state + `set_bridge()` for
    launcher.py's native folder-picker.

Reads `IS_DEV` from `current_app.config["CORPUS_IS_DEV"]` (set by
server.py at startup) — needed for the `dev_mode` field the
frontend consults to decide whether to load the dev-only bundle.

Wired in server.py via `app.register_blueprint(config_bp)`.
"""
from __future__ import annotations

import json
import logging
import os
import time
from pathlib import Path

from flask import Blueprint, current_app, jsonify, request

from _paths import ensure_corpus_layout, is_corpus_source_tree, set_corpus_root
from _version import __version__
from safe_write import write_bytes

logger = logging.getLogger("corpus.config_api")

config_bp = Blueprint("config", __name__)


# ---------- Config store (plain JSON) + secret store (OS Keychain) ----------

# Config path is overridable via CORPUS_CONFIG_PATH so tests can point at
# a scratch file instead of stomping on the real user's ~/.corpus/config.json.
# Left as an env var (not CLI) because the launcher never exposes flags.
_cfg_override = os.environ.get("CORPUS_CONFIG_PATH")
CONFIG_PATH = Path(_cfg_override).expanduser().resolve() if _cfg_override else (Path.home() / ".corpus" / "config.json")
CONFIG_DIR  = CONFIG_PATH.parent
TOOLTIPS_PATH = CONFIG_DIR / "tooltips.json"
KEYRING_SERVICE = "corpus"
SECRET_KEYS = ("semantic_scholar_key", "openalex_key")  # kept in Keychain
# Appearance. "system" follows the OS light/dark setting (pure CSS, no
# script); "light" / "dark" pin it. The Settings <select> lists exactly
# these (tests/test_theme.py).
THEMES = ("system", "light", "dark")
DEFAULT_THEME = "system"


def _load_json_config() -> dict:
    if not CONFIG_PATH.exists():
        return {}
    try:
        return json.loads(CONFIG_PATH.read_text())
    except Exception:
        logger.warning("config_load_failed path=%s", CONFIG_PATH, exc_info=True)
        return {}


def _readable_config() -> bool:
    try:
        return isinstance(json.loads(CONFIG_PATH.read_text()), dict)
    except (OSError, ValueError):
        return False


def _save_json_config(cfg: dict) -> None:
    try:
        CONFIG_DIR.mkdir(exist_ok=True)
        if CONFIG_PATH.exists() and not _readable_config():
            # It was read as empty; what it held may still be saved by hand.
            os.replace(CONFIG_PATH, CONFIG_PATH.with_name(f"{CONFIG_PATH.name}.damaged-{int(time.time())}"))
        write_bytes(CONFIG_PATH, json.dumps(cfg, indent=2).encode("ascii"))
        logger.info("config_saved path=%s keys=%s",
                    CONFIG_PATH, sorted(cfg.keys()))
    except Exception:
        logger.warning("config_save_failed path=%s", CONFIG_PATH, exc_info=True)
        raise


def _get_secret(name: str) -> str | None:
    """Try Keychain first (via keyring). Falls back to config.json if
    keyring isn't installed (e.g. minimal dev environment)."""
    try:
        import keyring
        val = keyring.get_password(KEYRING_SERVICE, name)
        if val:
            return val
    except Exception:
        pass
    cfg = _load_json_config()
    return (cfg.get("_secrets") or {}).get(name)


class KeychainRefused(Exception):
    """The Keychain (Mac) or Credential Locker (Windows) would not keep a key, and the person has not
    agreed to a plain-text file instead."""


def plain_key_names() -> list[str]:
    """Keys an earlier version (or an agreed save) left as plain text in config.json."""
    stored = _load_json_config().get("_secrets") or {}
    return [name for name in SECRET_KEYS if stored.get(name)]


def _forget_plain(name: str) -> None:
    cfg = _load_json_config()
    secrets = cfg.get("_secrets") or {}
    if name in secrets:
        secrets.pop(name)
        if secrets:
            cfg["_secrets"] = secrets
        else:
            del cfg["_secrets"]
        _save_json_config(cfg)


def _set_secret(name: str, value: str, allow_plain: bool = False) -> None:
    """Keep a key in the Keychain. When that refuses (the person said no to the Mac's password
    question, or there is no key store), the key is written as plain text in ~/.corpus/config.json
    ONLY when ``allow_plain`` (the person agreed in clear words); otherwise KeychainRefused and
    nothing is written. A key kept in the Keychain removes any plain copy; an empty value removes
    the key from both."""
    try:
        import keyring
        if value:
            keyring.set_password(KEYRING_SERVICE, name, value)
        else:
            try:
                keyring.delete_password(KEYRING_SERVICE, name)
            except Exception:
                pass
    except Exception:
        logger.warning("keychain_refused name=%s", name, exc_info=True)
        if not value:
            _forget_plain(name)   # removing a key needs nobody's agreement
            return
        if not allow_plain:
            raise KeychainRefused(name) from None
        cfg = _load_json_config()
        cfg["_secrets"] = {**(cfg.get("_secrets") or {}), name: value}
        _save_json_config(cfg)
        return
    _forget_plain(name)


def _apply_env() -> None:
    """Wire config values into env vars the extract scripts consume."""
    cfg = _load_json_config()
    corpus = cfg.get("corpus_dir")
    if corpus:
        try:
            set_corpus_root(corpus)
            ensure_corpus_layout()
        except Exception:
            # Usually benign: the corpus dir may not exist yet on first
            # boot. But this also catches the source-tree refusal from
            # ensure_corpus_layout, and a bare `pass` made that
            # invisible — which is how a bad corpus_dir stayed on disk
            # unnoticed. Every swallowing except logs; this one had none.
            logger.warning("corpus_layout_skipped path=%s", corpus, exc_info=True)
    mailto = cfg.get("mailto", "").strip()
    if mailto:
        os.environ["CORPUS_MAILTO"] = mailto
    else:
        os.environ.pop("CORPUS_MAILTO", None)
    for k in SECRET_KEYS:
        v = _get_secret(k)
        if v:
            os.environ[f"CORPUS_{k.upper()}"] = v
        else:
            os.environ.pop(f"CORPUS_{k.upper()}", None)


# ---------- Endpoints ------------------------------------------------

@config_bp.route("/api/config", methods=["GET"])
def get_config():
    cfg = _load_json_config()
    return jsonify({
        "corpus_dir": cfg.get("corpus_dir") or "",
        "mailto":     cfg.get("mailto") or "",
        "theme":      cfg.get("theme") if cfg.get("theme") in THEMES else DEFAULT_THEME,
        "keys": {
            k: bool(_get_secret(k))
            for k in SECRET_KEYS
        },
        # Keys kept as plain text in config.json (earlier versions did that without asking).
        "plain_keys": plain_key_names(),
        # dev_mode is true ONLY when dev_only/ dirs are on disk. Shipped
        # builds don't have those dirs, so this returns false and the
        # frontend skips loading the dev-only bundle. server.py sets
        # CORPUS_IS_DEV in app.config at boot.
        "dev_mode": bool(current_app.config.get("CORPUS_IS_DEV")),
        # Set by the launcher when the app window could not open and the
        # app is being shown in a browser instead (window_fallback.py).
        "window_error": _window_error,
    })


@config_bp.route("/api/config", methods=["POST"])
def set_config():
    data = request.get_json(silent=True) or {}
    cfg = _load_json_config()
    if "corpus_dir" in data:
        corpus = (data["corpus_dir"] or "").strip()
        if corpus:
            # Expand user + resolve to absolute so downstream paths are stable.
            corpus = str(Path(corpus).expanduser().resolve())
            # Refuse the Corpus source tree. Accepting it scaffolds
            # papers/ summaries/ inbox/ into the repo, where git cannot
            # see them (empty dirs are untracked) while the app shows an
            # empty corpus — a mistake with no visible symptom. Rejected
            # HERE rather than at scaffold time so the user finds out
            # when they pick the folder, not silently on the next boot.
            if is_corpus_source_tree(corpus):
                logger.info("config_rejected_source_tree path=%s", corpus)
                return jsonify({
                    "ok": False,
                    "error": "corpus_dir_is_source_tree",
                    "description": (
                        "That folder is the Corpus application's own source "
                        "code, not a corpus. Pick or create a separate "
                        "folder for your papers."),
                }), 400
        if corpus != (cfg.get("corpus_dir") or ""):
            from library_refresh_api import refresh_running
            if refresh_running():
                return jsonify({"ok": False, "error": "refresh_running",
                                "description": "Stop the refresh before changing the library folder."}), 409
        cfg["corpus_dir"] = corpus
    if "mailto" in data:
        cfg["mailto"] = (data["mailto"] or "").strip()
    if "theme" in data:
        if data["theme"] not in THEMES:
            return jsonify({"ok": False, "error": "bad_theme",
                            "description": f"theme must be one of {', '.join(THEMES)}"}), 400
        cfg["theme"] = data["theme"]
    _save_json_config(cfg)
    # Secrets go through the Keychain; the JSON file only with the person's agreement.
    keys = data.get("keys") or {}
    agreed = data.get("allow_plain_keys") is True   # only the person's own "yes", never a default
    refused = []
    for k in SECRET_KEYS:
        if k in keys:
            try:
                _set_secret(k, (keys.get(k) or "").strip(), allow_plain=agreed)
            except KeychainRefused:
                refused.append(k)
    _apply_env()
    if refused:   # everything else was saved; the page asks what to do with these keys
        return jsonify({"ok": False, "error": "keychain_refused", "keys": refused,
                        "description": "The Keychain wouldn't keep the key, so it was not saved."}), 409
    return jsonify({"ok": True})


@config_bp.route("/api/version", methods=["GET"])
def get_version():
    """Corpus version — read by the frontend for display and by future
    bug reports for error context. Single source of truth: _version.py."""
    return jsonify({"version": __version__})


@config_bp.route("/api/tooltips", methods=["GET"])
def get_tooltips():
    """Serve user overrides from ~/.corpus/tooltips.json. Frontend
    merges these on top of the defaults defined in tooltips.default.js.
    Returns {} if no overrides exist yet."""
    if not TOOLTIPS_PATH.exists():
        return jsonify({})
    try:
        return jsonify(json.loads(TOOLTIPS_PATH.read_text(encoding="utf-8")))
    except Exception:
        return jsonify({})


# ---------- Native-dialog bridge (called by launcher, not by browser JS) -----

# Set by launcher when it exposes pywebview to the app. When None, the
# /api/pick-corpus endpoint returns 501 (browser fallback: user types path).
_bridge = None
_window_error = None


def set_window_error(info):
    """Called by launcher.py when the app window failed to open, with
    `window_fallback.window_error_notice(...)`; GET /api/config reports it
    so the page can say why it is in a browser."""
    global _window_error
    _window_error = info


def set_bridge(bridge):
    """Called by launcher.py once pywebview is up, so /api/pick-corpus
    can invoke the OS folder-picker. server.py re-exports this for
    backward compat with older launcher versions that did
    `srv.set_bridge(...)`."""
    global _bridge
    _bridge = bridge


@config_bp.route("/api/pick-corpus", methods=["POST"])
def pick_corpus():
    """Ask the desktop shell to open a native folder-picker. Returns
    {path: <string>} or {path: null} if user cancelled. 501 if no
    native shell (running in browser)."""
    if _bridge is None:
        return jsonify({"error": "no_native_shell"}), 501
    path = _bridge.pick_folder()
    return jsonify({"path": path})
