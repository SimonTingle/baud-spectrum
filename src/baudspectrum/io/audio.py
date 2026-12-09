"""Audio device access via sounddevice.

sounddevice is imported lazily inside each function: importing it loads PortAudio,
which fails on machines without it. Keeping the import lazy lets the rest of the
package (and the test suite) work without audio hardware.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from typing import Any

import numpy as np
import numpy.typing as npt

SAMPLE_RATE = 44100


def devices() -> list[dict[str, Any]]:
    """Return the host's audio devices as sounddevice reports them."""
    import sounddevice as sd

    return [dict(d) for d in sd.query_devices()]


def play(
    x: npt.NDArray[np.float32],
    sr: int = SAMPLE_RATE,
    device: int | str | None = None,
) -> None:
    """Play mono float32 audio on the given output device and block until done."""
    import sounddevice as sd

    sd.play(np.asarray(x, dtype=np.float32), sr, device=device)
    sd.wait()


async def stream(
    device: int | str | None = None,
    sr: int = SAMPLE_RATE,
    blocksize: int = 2048,
) -> AsyncIterator[npt.NDArray[np.float32]]:
    """Yield mono float32 input blocks from the microphone until the consumer stops.

    The sounddevice callback runs on a PortAudio thread; each block is handed to the
    event loop with ``call_soon_threadsafe`` and queued for the consumer.
    """
    import sounddevice as sd

    loop = asyncio.get_running_loop()
    queue: asyncio.Queue[npt.NDArray[np.float32]] = asyncio.Queue()

    def callback(indata: Any, frames: int, time: Any, status: Any) -> None:
        # indata is reused by PortAudio after return, so copy the channel out.
        chunk = np.array(indata[:, 0], dtype=np.float32, copy=True)
        loop.call_soon_threadsafe(queue.put_nowait, chunk)

    with sd.InputStream(
        samplerate=sr,
        channels=1,
        dtype="float32",
        blocksize=blocksize,
        device=device,
        callback=callback,
    ):
        while True:
            yield await queue.get()
