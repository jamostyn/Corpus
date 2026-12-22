"""Code shared by projects in this workspace (the workspace's shared-code rules).

Each shared part is one module in this package. Projects load parts with
`use_part`, which lets a project replace one part with its own version.
"""
import importlib
import importlib.util
from types import ModuleType

OVERRIDES = "overrides"  # project subpackage holding its own versions of parts


def use_part(part: str, project_package: str) -> ModuleType:
    """Return the project's own version of `part` if it has one, else the shared one.

    The project's version lives at `<project_package>/overrides/<part>.py`;
    deleting that file reverts the project to the shared part.
    """
    override = f"{project_package}.{OVERRIDES}.{part}"
    try:
        has_override = importlib.util.find_spec(override) is not None
    except ModuleNotFoundError as err:
        # Only "the project has no overrides folder" means "use shared";
        # any other missing module is a real error and must surface.
        if err.name != f"{project_package}.{OVERRIDES}":
            raise
        has_override = False
    return importlib.import_module(override if has_override else f"{__name__}.{part}")
