"""Tkinter window: encode/play/save a URL, toggle listening, log and confirm dialog.

Listening runs :func:`baudspectrum.rx.listener.run` on its own thread with its own
asyncio loop. All Tk calls stay on the main thread: the listener's events and
confirm requests are passed through queues that a periodic ``after`` poll drains.
"""

from __future__ import annotations

import asyncio
import queue
import threading
from typing import TYPE_CHECKING

import numpy as np

from baudspectrum.config import Config

if TYPE_CHECKING:
    from baudspectrum.codec.types import Mode
    from baudspectrum.rx.listener import Event

SAMPLE_RATE = 44100
POLL_MS = 100


def _mode_for(cfg: Config) -> Mode:
    from baudspectrum.codec.types import Mode

    name = cfg.mode.lower()
    if name == "afsk":
        return Mode.AFSK
    if name == "ultrasonic":
        return Mode.ULTRASONIC
    speed = cfg.speed.lower()
    if name == "acoustic":
        return {
            "fast": Mode.ACOUSTIC_FAST,
            "robust": Mode.ACOUSTIC_ROBUST,
            "ultra-fast": Mode.ACOUSTIC_ULTRA_FAST,
            "ultra-robust": Mode.ACOUSTIC_ULTRA_ROBUST,
        }.get(speed, Mode.ACOUSTIC_BALANCED)
    if speed == "rom":
        return Mode.SPECTRUM_ROM
    if speed == "hyper":
        return Mode.SPECTRUM_HYPER
    return Mode.SPECTRUM_TURBO


def encode_url(cfg: Config, url: str) -> np.ndarray:
    """Validate, prefix-encode and modulate ``url`` into one float32 burst pair."""
    from baudspectrum.codec import prefix
    from baudspectrum.modem import transmit
    from baudspectrum.rx import security

    clean = security.validate(url)
    return transmit(prefix.encode(clean), _mode_for(cfg))


class _App:
    def __init__(self, cfg: Config) -> None:
        import tkinter as tk

        self.cfg = cfg
        self.pcm: np.ndarray | None = None
        self.events: queue.Queue[tuple[str, object]] = queue.Queue()
        self.confirms: queue.Queue[tuple[str, queue.Queue[bool]]] = queue.Queue()
        self.loop: asyncio.AbstractEventLoop | None = None
        self.task: asyncio.Task[None] | None = None
        self.listening = False

        self.root = tk.Tk()
        self.root.title("baudspectrum")
        self.root.protocol("WM_DELETE_WINDOW", self.close)

        top = tk.Frame(self.root)
        top.pack(fill="x", padx=8, pady=8)
        tk.Label(top, text="URL").pack(side="left")
        self.url_var = tk.StringVar(master=self.root)
        self.entry = tk.Entry(top, textvariable=self.url_var, width=60)
        self.entry.pack(side="left", fill="x", expand=True, padx=6)
        self.entry.bind("<Return>", lambda _e: self.encode())

        buttons = tk.Frame(self.root)
        buttons.pack(fill="x", padx=8)
        tk.Button(buttons, text="Encode", command=self.encode).pack(side="left")
        tk.Button(buttons, text="Play", command=self.play).pack(side="left", padx=4)
        tk.Button(buttons, text="Save WAV", command=self.save).pack(side="left")
        self.listen_var = tk.BooleanVar(master=self.root, value=False)
        tk.Checkbutton(
            buttons,
            text="Listen",
            variable=self.listen_var,
            command=self.toggle_listen,
        ).pack(side="right")

        self.log = tk.Listbox(self.root, width=90, height=16)
        self.log.pack(fill="both", expand=True, padx=8, pady=8)

        self.status_var = tk.StringVar(master=self.root, value="ready")
        tk.Label(self.root, textvariable=self.status_var, anchor="w").pack(
            fill="x", padx=8, pady=(0, 8)
        )

        self.root.after(POLL_MS, self._poll)

    # -- encoding / playback -------------------------------------------------

    def _url(self) -> str:
        return self.url_var.get().strip()

    def _ensure_pcm(self) -> np.ndarray | None:
        from tkinter import messagebox

        if self.pcm is not None:
            return self.pcm
        try:
            self.pcm = encode_url(self.cfg, self._url())
        except Exception as exc:
            messagebox.showerror("baudspectrum", f"Cannot encode URL: {exc}", parent=self.root)
            return None
        return self.pcm

    def encode(self) -> None:
        self.pcm = None
        pcm = self._ensure_pcm()
        if pcm is not None:
            self.status_var.set(f"encoded {len(pcm) / SAMPLE_RATE:.2f}s")
            self._log("encoded", self._url())

    def play(self) -> None:
        from baudspectrum.io import audio

        pcm = self._ensure_pcm()
        if pcm is None:
            return
        self.status_var.set("playing")

        def _run() -> None:
            try:
                audio.play(pcm, sr=SAMPLE_RATE)
            except Exception as exc:
                self.events.put(("error", f"playback failed: {exc}"))

        threading.Thread(target=_run, daemon=True).start()

    def save(self) -> None:
        from tkinter import filedialog, messagebox

        from baudspectrum.io import wav

        pcm = self._ensure_pcm()
        if pcm is None:
            return
        path = filedialog.asksaveasfilename(
            parent=self.root,
            defaultextension=".wav",
            filetypes=[("WAV audio", "*.wav")],
        )
        if not path:
            return
        try:
            wav.write(path, pcm, sr=SAMPLE_RATE)
        except Exception as exc:
            messagebox.showerror("baudspectrum", f"Cannot save WAV: {exc}", parent=self.root)
            return
        self.status_var.set(f"saved {path}")

    # -- listening -----------------------------------------------------------

    def toggle_listen(self) -> None:
        if self.listen_var.get():
            self._start_listening()
        else:
            self._stop_listening()

    def _start_listening(self) -> None:
        if self.listening:
            return
        from baudspectrum.rx import listener

        loop = asyncio.new_event_loop()
        task = loop.create_task(listener.run(self.cfg, self._on_event, self._confirm))
        self.loop, self.task = loop, task
        self.listening = True
        self.status_var.set("listening")
        self._log("listening started", "")
        threading.Thread(target=self._listen_thread, args=(loop, task), daemon=True).start()

    def _stop_listening(self) -> None:
        if not self.listening or self.loop is None or self.task is None:
            return
        self.loop.call_soon_threadsafe(self.task.cancel)
        self.listening = False
        self.listen_var.set(False)
        self.status_var.set("stopped")
        self._log("listening stopped", "")

    def _listen_thread(self, loop: asyncio.AbstractEventLoop, task: asyncio.Task[None]) -> None:
        try:
            loop.run_until_complete(task)
        except asyncio.CancelledError:
            pass
        except Exception as exc:
            self.events.put(("error", f"listener stopped: {exc}"))
        finally:
            loop.close()
            self.events.put(("done", None))

    def _on_event(self, event: Event) -> None:
        # Runs on the listener thread; level events are too frequent for a log.
        if event.kind == "level":
            return
        self.events.put((event.kind, event.data))

    def _confirm(self, url: str) -> bool:
        # Runs on the listener thread: block until the Tk thread answers.
        reply: queue.Queue[bool] = queue.Queue(maxsize=1)
        self.confirms.put((url, reply))
        return reply.get()

    # -- Tk-thread polling ---------------------------------------------------

    def _log(self, kind: str, data: object) -> None:
        if kind == "mode":
            line = f"mode: {data}"
        elif kind == "bytes":
            line = f"bytes: {_printable(data)}"
        elif kind == "url":
            line = f"URL: {data}"
        elif kind == "error":
            line = f"error: {data}"
        else:
            line = f"{kind}: {data}" if data else kind
        self.log.insert("end", line)
        self.log.see("end")

    def _poll(self) -> None:
        from tkinter import messagebox

        while True:
            try:
                kind, data = self.events.get_nowait()
            except queue.Empty:
                break
            if kind == "done":
                self.listening = False
                self.listen_var.set(False)
                continue
            self._log(kind, data)

        while True:
            try:
                url, reply = self.confirms.get_nowait()
            except queue.Empty:
                break
            answer = messagebox.askyesno(
                "baudspectrum",
                f"Trust this domain and open the link?\n\n{url}",
                parent=self.root,
            )
            reply.put(bool(answer))

        self.root.after(POLL_MS, self._poll)

    def close(self) -> None:
        self._stop_listening()
        self.root.destroy()


def _printable(data: object) -> str:
    if isinstance(data, bytes):
        return "".join(chr(b) if 0x20 <= b < 0x7F else "." for b in data)
    return str(data)


def run(cfg: Config) -> None:
    """Open the baudspectrum window and run it until closed."""
    app = _App(cfg)
    app.root.mainloop()
