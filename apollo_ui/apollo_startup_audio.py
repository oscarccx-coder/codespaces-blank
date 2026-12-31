"""Local, replaceable startup sound; never uploads or tracks owner audio."""
from pathlib import Path
import os
import shutil
import tempfile
import wave

MAX_BYTES = 32 * 1024 * 1024
MAX_SECONDS = 60


def startup_sound_folder(base=None):
    base = Path(base) if base is not None else Path(__file__).resolve().parent
    return base / "storage" / "media" / "startup"


def custom_sound_path(base=None):
    return startup_sound_folder(base) / "startup.wav"


def validate_sound(path):
    """Accept ordinary mono/stereo integer PCM WAV that Qt can play."""
    path = Path(path)
    if path.suffix.lower() != ".wav" or path.stat().st_size > MAX_BYTES:
        raise ValueError("Choose a WAV file under 32 MB.")
    try:
        with wave.open(str(path), "rb") as wav:
            channels, width, rate, frames = (
                wav.getnchannels(), wav.getsampwidth(), wav.getframerate(), wav.getnframes())
            if (wav.getcomptype() != "NONE" or channels not in (1, 2)
                    or width not in (1, 2) or not 8000 <= rate <= 96000
                    or not 0 < frames <= rate * MAX_SECONDS):
                raise ValueError("Use 8- or 16-bit PCM WAV, mono/stereo, 8–96 kHz, up to 60 seconds.")
            # A valid header alone is not sufficient: reject truncated payloads.
            if len(wav.readframes(frames)) != frames * channels * width:
                raise ValueError("The WAV file is incomplete.")
            return frames / rate
    except (wave.Error, EOFError) as exc:
        raise ValueError("The file is not a readable PCM WAV.") from exc


def available_custom_sound(base=None):
    path = custom_sound_path(base)
    try:
        validate_sound(path)
    except (OSError, ValueError):
        return None
    return path


def install_custom_sound(source, base=None):
    """Validate and atomically copy; an invalid file never replaces a good one."""
    source = Path(source)
    validate_sound(source)
    target = custom_sound_path(base)
    target.parent.mkdir(parents=True, exist_ok=True)
    if source.resolve() == target.resolve():
        return target
    fd, name = tempfile.mkstemp(prefix=".startup-", suffix=".wav", dir=target.parent)
    os.close(fd)
    temporary = Path(name)
    try:
        shutil.copyfile(source, temporary)
        validate_sound(temporary)
        temporary.replace(target)
    finally:
        temporary.unlink(missing_ok=True)
    return target


def reset_custom_sound(base=None):
    custom_sound_path(base).unlink(missing_ok=True)
