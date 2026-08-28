import os
from pathlib import Path

# Keep this handle alive while Python is running. On Windows, os.add_dll_directory()
# removes the directory from the DLL search path when the handle is closed.
_CYCLONEDDS_DLL_DIR = None


def _configure_cyclonedds_windows() -> None:
    """Prepare CycloneDDS DLL loading on Windows before importing cyclonedds."""
    global _CYCLONEDDS_DLL_DIR

    if os.name != "nt":
        return

    # Prefer the environment variable. Fall back to the location used in this setup.
    cyclonedds_home = Path(
        os.environ.get("CYCLONEDDS_HOME", r"C:\unitree\cyclonedds\install")
    )
    bin_dir = cyclonedds_home / "bin"

    if not bin_dir.is_dir():
        raise RuntimeError(
            "CycloneDDS no encontrado. Configure CYCLONEDDS_HOME con la carpeta "
            "de instalacion, por ejemplo:\n"
            r"  set CYCLONEDDS_HOME=C:\unitree\cyclonedds\install"
        )

    os.environ["CYCLONEDDS_HOME"] = str(cyclonedds_home)
    os.environ["PATH"] = str(bin_dir) + os.pathsep + os.environ.get("PATH", "")

    if hasattr(os, "add_dll_directory"):
        _CYCLONEDDS_DLL_DIR = os.add_dll_directory(str(bin_dir))


_configure_cyclonedds_windows()

from dataclasses import dataclass
from cyclonedds.idl import IdlStruct


@dataclass
class UserData(IdlStruct, typename="UserData"):
    """DDS sample containing a string and a floating-point value."""

    string_data: str
    float_data: float
