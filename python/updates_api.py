"""Corpus — /api/update: the updater's routes. The work and the state are updates.py."""
from __future__ import annotations

import logging
import os
from pathlib import Path
from urllib.parse import urlsplit

from flask import Blueprint, jsonify, request

import _paths
import app_platform
import config_api
from app_platform import UpdateError
from updates import Updater

logger = logging.getLogger("corpus.updates")

updates_bp = Blueprint("updates", __name__)


def _kept_folders() -> list[Path]:
    folders = [config_api.CONFIG_DIR]
    try:
        folders.append(_paths.corpus_root())
    except RuntimeError:
        pass   # no library chosen yet
    return folders


def _keys_saved() -> bool:
    return any(os.environ.get(f"CORPUS_{key.upper()}") for key in config_api.SECRET_KEYS)


UPDATER = Updater(app_platform.app_location(), app_platform.updates_folder(), _kept_folders, _keys_saved)


def start(close, open_windows) -> None:
    """Called by launcher.py before the window opens. ``close()`` closes the app's windows;
    ``open_windows()`` counts those besides the main one."""
    UPDATER.close, UPDATER.open_windows = close, open_windows
    UPDATER.start()


@updates_bp.before_request
def _only_from_this_page():
    """Other web pages in the person's browser can send requests to this address too."""
    origin = request.headers.get("Origin")
    if request.method != "GET" and origin and urlsplit(origin).netloc != request.host:
        return jsonify({"error": "wrong_origin"}), 403
    return None


@updates_bp.errorhandler(UpdateError)
def _refused(exc):
    return jsonify({"error": "update_refused", "description": str(exc)}), 409


@updates_bp.route("/api/update", methods=["GET"])
def get_update():
    return jsonify(UPDATER.state())


@updates_bp.route("/api/update/<action>", methods=["POST"])
def act(action):
    if action == "check":
        UPDATER.check(quiet=bool((request.get_json(silent=True) or {}).get("quiet")))
    elif action in ("download", "cancel", "restart", "dismiss"):
        getattr(UPDATER, action)()
    else:
        return jsonify({"error": "unknown_action"}), 404
    logger.info("%s_update version=%s", action, UPDATER.release.version if UPDATER.release else "")
    return jsonify(UPDATER.state())
