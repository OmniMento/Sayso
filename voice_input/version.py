"""Display the version stamped into the running Windows build."""

import sys

if sys.platform == "win32":
    import win32api


def version_label() -> str:
    if sys.platform != "win32" or not getattr(sys, "frozen", False):
        return "DEV"

    try:
        info = win32api.GetFileVersionInfo(sys.executable, "\\")
    except win32api.error:
        return "Version unavailable"

    major = win32api.HIWORD(info["ProductVersionMS"])
    minor = win32api.LOWORD(info["ProductVersionMS"])
    patch = win32api.HIWORD(info["ProductVersionLS"])
    return f"Version {major}.{minor}.{patch}"
