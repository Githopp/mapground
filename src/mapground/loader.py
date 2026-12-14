# loader.py
#
# Copyright 2026 Githopp
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""The background work of the app: loading the data of a box and rendering previews.

Two kinds of worker live here. A `SceneLoader` downloads the heights of one box
first, so the contour previews can appear early, and the streets and water after
them. A `RenderQueue` renders submitted jobs one at a time. Both hand their
results to the GTK main thread through a `Dispatch` function, so no widget is
touched from a worker thread.
"""

import threading
from collections import OrderedDict
from collections.abc import Callable, Hashable
from dataclasses import dataclass
from pathlib import Path

import cairo
import numpy as np
from gi.repository import GLib

from . import data, render
from .data import MapFeatures
from .geo import Box
from .render import RenderOptions, Scene

#: How a callback reaches the main thread: dispatch(func, *args) runs func(*args) there.
Dispatch = Callable[..., None]

#: Seconds `RenderQueue.shutdown` waits for a picture that is still being drawn.
SHUTDOWN_TIMEOUT_S = 2.0


def main_loop_dispatch(func: Callable[..., None], *args) -> None:
    """Run func(*args) on the GTK main thread, in an idle callback that never repeats."""
    def deliver():
        func(*args)
        return GLib.SOURCE_REMOVE

    GLib.idle_add(deliver)


class SceneLoader:
    """Loads the data of one box in a worker thread: first the heights, then the streets and water."""

    def __init__(
        self,
        box: Box,
        place_name: str,
        *,
        on_scene: Callable[[Scene, bool], None],
        on_error: Callable[[str, str], None],
        need_features: bool = True,
        fetch_dem: Callable[..., np.ndarray] = data.fetch_dem,
        fetch_features: Callable[..., MapFeatures] = data.fetch_features,
        dispatch: Dispatch = main_loop_dispatch,
        cache_root: Path | None = None,
    ) -> None:
        self.box = box
        self.place_name = place_name
        self._on_scene = on_scene
        self._on_error = on_error
        self._need_features = need_features
        self._fetch_dem = fetch_dem
        self._fetch_features = fetch_features
        self._dispatch = dispatch
        self._cache_root = cache_root
        self._cancel = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        """Start the one worker thread of this loader; a second call does nothing."""
        if self._thread is not None:
            return
        self._thread = threading.Thread(
            target=self._run, name='scene-loader', daemon=True
        )
        self._thread.start()

    def cancel(self) -> None:
        """Stop the worker; no callback is dispatched after this."""
        self._cancel.set()

    def join(self, timeout: float | None = None) -> None:
        """Wait for the worker thread, for tests and for shutdown."""
        if self._thread is not None:
            self._thread.join(timeout)

    @property
    def cancelled(self) -> bool:
        """Whether the loader was cancelled."""
        return self._cancel.is_set()

    def _run(self) -> None:
        """Download the heights and then the features, and report both to the main thread."""
        try:
            dem = self._fetch_dem(
                self.box, cancel=self._cancel, cache_root=self._cache_root
            )
        except data.Cancelled:
            return
        except Exception as error:  # every failure becomes one readable message
            self._post_error('elevation', str(error))
            return

        scene = Scene(self.box, dem, None, self.place_name)
        if not self._need_features:
            self._post_scene(scene, True)
            return
        self._post_scene(scene, False)

        try:
            features = self._fetch_features(
                self.box,
                roads=True,
                water=True,
                cancel=self._cancel,
                cache_root=self._cache_root,
            )
        except data.Cancelled:
            return
        except Exception as error:  # the heights scene stays usable
            self._post_error('map', str(error))
            return
        self._post_scene(scene.with_features(features), True)

    def _post_scene(self, scene: Scene, complete: bool) -> None:
        """Dispatch one scene, unless the loader was cancelled before it."""
        if self._cancel.is_set():
            return
        self._dispatch(self._deliver_scene, scene, complete)

    def _post_error(self, part: str, message: str) -> None:
        """Dispatch one error, unless the loader was cancelled before it."""
        if self._cancel.is_set():
            return
        self._dispatch(self._deliver_error, part, message)

    def _deliver_scene(self, scene: Scene, complete: bool) -> None:
        """Hand one scene to the app, unless the loader was cancelled meanwhile."""
        if self._cancel.is_set():
            return
        self._on_scene(scene, complete)

    def _deliver_error(self, part: str, message: str) -> None:
        """Hand one error to the app, unless the loader was cancelled meanwhile."""
        if self._cancel.is_set():
            return
        self._on_error(part, message)


@dataclass(frozen=True)
class RenderJob:
    """One picture to render: what to draw, how, and under which key to report it."""

    key: Hashable
    scene: Scene
    options: RenderOptions
    size: int
    dark: bool = True


class RenderQueue:
    """One daemon worker thread that renders jobs in submission order and hands the surfaces to the main thread."""

    def __init__(
        self,
        on_done: Callable[[Hashable, cairo.ImageSurface], None],
        on_error: Callable[[Hashable, str], None] | None = None,
        dispatch: Dispatch = main_loop_dispatch,
        render: Callable[..., cairo.ImageSurface] = render.render_surface,
    ) -> None:
        self._on_done = on_done
        self._on_error = on_error
        self._dispatch = dispatch
        self._render = render
        self._condition = threading.Condition()
        self._jobs: OrderedDict[Hashable, RenderJob] = OrderedDict()
        self._generation = 0
        self._stopped = False
        self._thread = threading.Thread(
            target=self._work, name='render-queue', daemon=True
        )
        self._thread.start()

    def submit(self, job: RenderJob) -> None:
        """Queue a job; a pending job of the same key is replaced and keeps its place."""
        with self._condition:
            if self._stopped:
                return
            self._jobs[job.key] = job
            self._condition.notify()

    def clear(self) -> None:
        """Drop the pending jobs and the result of the picture that is being drawn."""
        with self._condition:
            self._jobs.clear()
            self._generation += 1

    def shutdown(self) -> None:
        """Drop everything and stop the worker; a picture that is being drawn is finished."""
        self.clear()
        with self._condition:
            self._stopped = True
            self._condition.notify_all()
        self._thread.join(SHUTDOWN_TIMEOUT_S)

    @property
    def pending(self) -> int:
        """How many jobs wait for the worker."""
        with self._condition:
            return len(self._jobs)

    def _work(self) -> None:
        """Render the pending jobs until shutdown; a broken picture keeps the queue alive."""
        while True:
            with self._condition:
                while not self._jobs and not self._stopped:
                    self._condition.wait()
                if self._stopped:
                    return
                _, job = self._jobs.popitem(last=False)
                generation = self._generation
            try:
                surface = self._render(job.scene, job.options, job.size, job.dark)
            except Exception as error:  # one bad picture must not end the queue
                self._post_error(job.key, str(error), generation)
                continue
            self._post_surface(job.key, surface, generation)

    def _post_surface(
        self, key: Hashable, surface: cairo.ImageSurface, generation: int
    ) -> None:
        """Dispatch a finished picture, unless the queue was cleared meanwhile."""
        if self._is_cleared(generation):
            return
        self._dispatch(self._deliver_surface, key, surface, generation)

    def _post_error(self, key: Hashable, message: str, generation: int) -> None:
        """Dispatch a failed picture, unless nobody listens or the queue was cleared."""
        if self._on_error is None or self._is_cleared(generation):
            return
        self._dispatch(self._deliver_error, key, message, generation)

    def _deliver_surface(
        self, key: Hashable, surface: cairo.ImageSurface, generation: int
    ) -> None:
        """Hand one picture to the app, unless the queue was cleared meanwhile."""
        if self._is_cleared(generation):
            return
        self._on_done(key, surface)

    def _deliver_error(self, key: Hashable, message: str, generation: int) -> None:
        """Hand one error to the app, unless the queue was cleared meanwhile."""
        if self._on_error is None or self._is_cleared(generation):
            return
        self._on_error(key, message)

    def _is_cleared(self, generation: int) -> bool:
        """Whether a result of that generation was dropped by `clear`."""
        with self._condition:
            return generation != self._generation
