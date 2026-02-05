import os
import time
import platform
import subprocess
from typing import Optional, List

import numpy as np
import sounddevice as sd


# =========================
# Configuration
# =========================

# Base amplitude threshold.
# Everything above this is considered "potentially interesting".
BASE_THRESHOLD = 0.15

# Maximum time (in seconds) between claps
# for them to be considered part of the same sequence.
CLAP_TIMEOUT = 2.5

# Minimum allowed time (in seconds) between two claps.
# Helps avoid counting echoes or noise bursts.
MIN_CLAP_INTERVAL = 0.15

# Volume level considered as silence.
# Used to detect when a clap has ended.
SILENCE_THRESHOLD = 0.05

# Automatically adapt threshold based on background noise.
AUTO_CALIBRATE = True

# File to open on double clap.
# Can be an image, executable, or any file.
# Absolute paths are also supported.
TARGET_FILENAME = "dota2.png"  # Example file used during testing

# Maximum allowed duration of a single clap (seconds).
# Longer sounds are ignored.
MAX_CLAP_DURATION = 0.2

# Minimum peak amplitude required to treat a sound as a clap.
MIN_CLAP_PEAK = 0.25


# =========================
# Runtime state
# =========================

last_clap_time: float = 0.0
clap_count: int = 0
is_in_clap: bool = False

background_noise_level: float = 0.0
dynamic_threshold: float = BASE_THRESHOLD

sound_start_time: float = 0.0
sound_peaks: List[float] = []

selected_input_device: Optional[int] = None
target_file_path: Optional[str] = None


# =========================
# Helpers
# =========================

def get_desktop_path() -> str:
    """Return the user's desktop path."""
    return os.path.join(os.path.expanduser("~"), "Desktop")


def find_target_file(filename: str) -> Optional[str]:
    """
    Try to locate the target file in common user directories.
    This avoids forcing the user to provide an absolute path.
    """
    search_paths = [
        get_desktop_path(),
        os.path.expanduser("~"),
        os.path.expanduser("~/Pictures"),
        os.path.expanduser("~/Downloads"),
        os.getcwd(),
    ]

    for path in search_paths:
        full_path = os.path.join(path, filename)
        if os.path.exists(full_path):
            return full_path

    return None


def select_microphone() -> Optional[int]:
    """
    Ask the user to select an input audio device.
    Defaults to the system default if no input is provided.
    """
    devices = sd.query_devices()
    input_devices = [
        index
        for index, device in enumerate(devices)
        if device["max_input_channels"] > 0
    ]

    if not input_devices:
        print("No input audio devices found.")
        return None

    for index in input_devices:
        print(f"[{index}] {devices[index]['name']}")

    choice = input("Select microphone (Enter = default): ").strip()

    if not choice:
        return sd.default.device[0]

    try:
        selected_index = int(choice)
        if selected_index in input_devices:
            return selected_index
    except ValueError:
        pass

    print("Invalid selection. Falling back to default microphone.")
    return sd.default.device[0]


def calibrate_background_noise(device_index: int) -> None:
    """
    Measure ambient noise and adjust the detection threshold.
    This makes the script usable in different environments.
    """
    global background_noise_level, dynamic_threshold

    collected_volumes: List[float] = []

    def calibration_callback(indata, frames, time_info, status):
        collected_volumes.append(np.abs(indata).max())

    with sd.InputStream(
        device=device_index,
        callback=calibration_callback,
        channels=1,
        samplerate=44100,
    ):
        time.sleep(2)

    if not collected_volumes:
        return

    background_noise_level = float(np.mean(collected_volumes))
    dynamic_threshold = max(0.1, background_noise_level * 3)


def open_target_file(path: str) -> None:
    """
    Open the target file using the OS default handler.
    Cross-platform by design.
    """
    if not os.path.exists(path):
        print(f"Target file not found: {path}")
        return

    try:
        system = platform.system()

        if system == "Windows":
            os.startfile(path)
        elif system == "Darwin":
            subprocess.run(["open", path], check=False)
        else:
            subprocess.run(["xdg-open", path], check=False)

    except Exception as exc:
        print(f"Failed to open file: {exc}")


# =========================
# Audio processing
# =========================

def audio_callback(indata, frames, time_info, status) -> None:
    """
    Core clap detection logic.
    This function is called continuously by the audio stream.
    """
    global clap_count, last_clap_time, is_in_clap
    global sound_start_time, sound_peaks

    current_volume = float(np.abs(indata).max())
    current_time = time.time()

    # Sound is loud enough to be interesting
    if current_volume > dynamic_threshold:
        if not is_in_clap:
            # Starting a new sound event
            is_in_clap = True
            sound_start_time = current_time
            sound_peaks = [current_volume]
        else:
            # Continuing the same sound
            sound_peaks.append(current_volume)

            # Sound is too long — not a clap
            if current_time - sound_start_time > MAX_CLAP_DURATION:
                is_in_clap = False
                sound_peaks.clear()

    # Sound dropped below silence level → clap ended
    elif current_volume < SILENCE_THRESHOLD and is_in_clap:
        duration = current_time - sound_start_time
        peak = max(sound_peaks) if sound_peaks else 0.0

        is_valid_clap = (
            duration <= MAX_CLAP_DURATION
            and peak >= max(MIN_CLAP_PEAK, dynamic_threshold * 1.5)
        )

        if is_valid_clap:
            time_since_last = current_time - last_clap_time

            if time_since_last > MIN_CLAP_INTERVAL:
                clap_count = clap_count + 1 if time_since_last < CLAP_TIMEOUT else 1
                last_clap_time = current_time

                print(f"Clap detected ({clap_count})")

                if clap_count == 2:
                    open_target_file(target_file_path)
                    clap_count = 0
                    time.sleep(0.3)  # Small cooldown to prevent double triggers

        is_in_clap = False
        sound_peaks.clear()


# =========================
# Entry point
# =========================

def main() -> None:
    global selected_input_device, target_file_path

    target_file_path = find_target_file(TARGET_FILENAME)
    if not target_file_path:
        print("Target file could not be found.")
        return

    selected_input_device = select_microphone()
    if selected_input_device is None:
        return

    if AUTO_CALIBRATE:
        calibrate_background_noise(selected_input_device)

    print("Listening for double clap...")
    print(f"Target file: {target_file_path}")

    try:
        with sd.InputStream(
            device=selected_input_device,
            callback=audio_callback,
            channels=1,
            samplerate=44100,
            blocksize=1024,
            dtype=np.float32,
        ):
            while True:
                time.sleep(0.1)

    except KeyboardInterrupt:
        print("Stopped by user.")


if __name__ == "__main__":
    main()