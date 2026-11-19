"""
core/gpu.py — make NVIDIA CUDA libraries findable on Windows.

faster-whisper (CTranslate2) needs cuBLAS + cuDNN DLLs. We install them as pip packages
(nvidia-cublas-cu12, nvidia-cudnn-cu12), but Windows only finds DLLs in folders it was
told about — so we register those folders before Whisper is loaded.
"""

import importlib.util
import logging
import os
from pathlib import Path

log = logging.getLogger(__name__)

# Guard so we only register the folders once per process
_done = False


def setup_cuda_dlls() -> None:
    """Add the pip-installed NVIDIA DLL folders to the Windows DLL search path."""
    global _done
    if _done or os.name != "nt":
        return

    # Each package ships its DLLs in <site-packages>/nvidia/<name>/bin
    for package in ("nvidia.cublas", "nvidia.cudnn"):
        spec = importlib.util.find_spec(package)
        if spec is None or not spec.submodule_search_locations:
            log.warning("%s not installed — GPU transcription may fail", package)
            continue
        bin_dir = Path(next(iter(spec.submodule_search_locations))) / "bin"
        if bin_dir.is_dir():
            # add_dll_directory: for Python-loaded DLLs; PATH: for DLLs loaded by other DLLs
            os.add_dll_directory(str(bin_dir))
            os.environ["PATH"] = f"{bin_dir}{os.pathsep}{os.environ.get('PATH', '')}"

    _done = True


def cuda_device_count() -> int:
    """How many CUDA GPUs CTranslate2 can see (0 = CPU only)."""
    setup_cuda_dlls()
    try:
        import ctranslate2

        return int(ctranslate2.get_cuda_device_count())
    except Exception:  # pragma: no cover - depends on drivers
        return 0
