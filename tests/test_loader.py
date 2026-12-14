# test_loader.py
#
# Copyright 2026 Githopp
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Tests for the background workers in `loader.py`: no network and no GTK main loop.

Every fetch is a fake that records its arguments and can block on a
`threading.Event`, and every dispatch either runs the callback right away or
keeps it for the test to run, so the order of the callbacks and the cancel flag
are checked without a main loop.
"""

import threading
import time

import cairo
import numpy as np
import pytest

from mapground.data import Cancelled, DataError, MapFeatures, Way
from mapground.geo import Box
from mapground.loader import RenderJob, RenderQueue, SceneLoader
from mapground.render import RenderOptions, Scene

#: Seconds a test waits for a worker; generous, the fakes are fast.
TIMEOUT_S = 10.0

BOX = Box(9.935181, 51.532833, 10000.0)


def heights() -> np.ndarray:
    """A small height grid; no test here draws a picture from it."""
    return np.linspace(200.0, 400.0, 64).reshape(8, 8)


def features() -> MapFeatures:
    """One road and one river across the box."""
    west, south, east, north = BOX.lonlat_bounds()
    middle = 0.5 * (north + south)
    points = np.array([(west, middle), (east, middle)])
    return MapFeatures(
        roads=[Way(kind='road', cls='primary', major=True, points=points)],
        water=[Way(kind='waterway', cls='river', major=False, points=points)],
    )


def wait_for(predicate, timeout: float = TIMEOUT_S) -> None:
    """Wait until a predicate of callbacks that arrive in another thread holds."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return
        time.sleep(0.002)
    raise AssertionError('the callbacks did not arrive in time')


class FakeFetch:
    """A stand-in for fetch_dem or fetch_features: it records the call and can block."""

    def __init__(self, result=None, error: Exception | None = None):
        self.result = result
        self.error = error
        self.calls: list[dict] = []
        self.started = threading.Event()
        self.release = threading.Event()
        self.release.set()
        self._lock = threading.Lock()

    def block(self) -> None:
        """Hold every later call until `release` is set."""
        self.release.clear()

    def __call__(self, box, **kwargs):
        with self._lock:
            self.calls.append({'box': box, **kwargs})
        self.started.set()
        if not self.release.wait(TIMEOUT_S):
            raise AssertionError('the fetch was not released')
        if self.error is not None:
            raise self.error
        return self.result

    @property
    def cancel(self) -> threading.Event:
        """The cancel event that the first call got."""
        return self.calls[0]['cancel']


class FakeRender:
    """A stand-in for render_surface: it records the calls, blocks on request and fails once."""

    def __init__(self, error: Exception | None = None, fail_on: int | None = None):
        self.error = error
        self.fail_on = fail_on
        self.calls: list[tuple] = []
        self.release = threading.Event()
        self.release.set()
        self._lock = threading.Lock()

    def block(self) -> None:
        """Hold every later call until `release` is set."""
        self.release.clear()

    def __call__(self, scene, options, size, dark):
        with self._lock:
            index = len(self.calls)
            self.calls.append((scene, options, size, dark))
        if not self.release.wait(TIMEOUT_S):
            raise AssertionError('the render was not released')
        if index == self.fail_on and self.error is not None:
            raise self.error
        return cairo.ImageSurface(cairo.FORMAT_ARGB32, 4, 4)


class Recorder:
    """Collects what a loader or a queue delivered, in the order of the callbacks."""

    def __init__(self):
        self.scenes: list[tuple[Scene, bool]] = []
        self.errors: list[tuple[str, str]] = []
        self.renders: list[tuple] = []
        self.render_errors: list[tuple] = []
        self._lock = threading.Lock()

    def on_scene(self, scene: Scene, complete: bool) -> None:
        with self._lock:
            self.scenes.append((scene, complete))

    def on_error(self, part: str, message: str) -> None:
        with self._lock:
            self.errors.append((part, message))

    def on_done(self, key, surface) -> None:
        with self._lock:
            self.renders.append((key, surface))

    def on_render_error(self, key, message) -> None:
        with self._lock:
            self.render_errors.append((key, message))

    @property
    def keys(self) -> list:
        """The keys of the finished pictures, in the order they arrived."""
        with self._lock:
            return [key for key, _ in self.renders]

    @property
    def completions(self) -> list[bool]:
        """The `complete` flag of every delivered scene, in order."""
        with self._lock:
            return [complete for _, complete in self.scenes]


class SyncDispatch:
    """A dispatch for tests: it runs the callback at once, in the caller's thread."""

    def __call__(self, func, *args) -> None:
        func(*args)


class DeferredDispatch:
    """A dispatch that keeps the callbacks, so a test can run them like a main loop."""

    def __init__(self):
        self.queue: list[tuple] = []
        self._lock = threading.Lock()

    def __call__(self, func, *args) -> None:
        with self._lock:
            self.queue.append((func, args))

    @property
    def size(self) -> int:
        """How many callbacks wait for the main thread."""
        with self._lock:
            return len(self.queue)

    def run(self) -> int:
        """Run every waiting callback and report how many there were."""
        with self._lock:
            waiting, self.queue = self.queue, []
        for func, args in waiting:
            func(*args)
        return len(waiting)


def make_loader(
    recorder: Recorder,
    dem_fetch: FakeFetch,
    feature_fetch: FakeFetch,
    dispatch=None,
    cache_root=None,
    **kwargs,
) -> SceneLoader:
    """A loader of the test box over the fakes, with a dispatch that has no main loop."""
    return SceneLoader(
        BOX,
        'Göttingen',
        on_scene=recorder.on_scene,
        on_error=recorder.on_error,
        fetch_dem=dem_fetch,
        fetch_features=feature_fetch,
        dispatch=SyncDispatch() if dispatch is None else dispatch,
        cache_root=cache_root,
        **kwargs,
    )


def job(key, options: RenderOptions | None = None, size: int = 8) -> RenderJob:
    """One job of the test box; the fakes answer instead of cairo."""
    return RenderJob(
        key=key,
        scene=Scene(BOX, heights()),
        options=RenderOptions() if options is None else options,
        size=size,
    )


def test_the_heights_arrive_before_the_features(tmp_path):
    recorder = Recorder()
    dem_fetch = FakeFetch(heights())
    feature_fetch = FakeFetch(features())
    feature_fetch.block()
    loader = make_loader(recorder, dem_fetch, feature_fetch, cache_root=tmp_path)

    loader.start()
    assert feature_fetch.started.wait(TIMEOUT_S)
    # The heights scene is complete enough for the contour previews.
    assert recorder.completions == [False]
    early = recorder.scenes[0][0]
    assert early.features is None
    assert early.box == BOX and early.place_name == 'Göttingen'
    assert np.array_equal(early.dem, heights())

    feature_fetch.release.set()
    loader.join(TIMEOUT_S)

    assert recorder.completions == [False, True]
    late = recorder.scenes[1][0]
    assert late.features is not None
    assert len(late.features.roads) == 1 and len(late.features.water) == 1
    assert recorder.errors == []
    assert not loader.cancelled
    # Both downloads share the cancel event of the loader and the cache folder.
    assert dem_fetch.calls[0]['cache_root'] == tmp_path
    assert feature_fetch.calls[0]['cache_root'] == tmp_path
    assert feature_fetch.cancel is dem_fetch.cancel
    assert not dem_fetch.cancel.is_set()
    assert feature_fetch.calls[0]['roads'] is True
    assert feature_fetch.calls[0]['water'] is True


def test_without_features_the_heights_are_delivered_once(tmp_path):
    recorder = Recorder()
    dem_fetch = FakeFetch(heights())
    feature_fetch = FakeFetch(features())
    loader = make_loader(
        recorder, dem_fetch, feature_fetch, cache_root=tmp_path, need_features=False
    )

    loader.start()
    loader.join(TIMEOUT_S)

    assert recorder.completions == [True]
    assert recorder.scenes[0][0].features is None
    assert feature_fetch.calls == []
    assert recorder.errors == []


@pytest.mark.parametrize(
    'error, message',
    [(DataError('no elevation tiles'), 'no elevation tiles'), (RuntimeError('boom'), 'boom')],
)
def test_an_elevation_error_is_reported_and_stops_the_loader(tmp_path, error, message):
    recorder = Recorder()
    dem_fetch = FakeFetch(error=error)
    feature_fetch = FakeFetch(features())
    loader = make_loader(recorder, dem_fetch, feature_fetch, cache_root=tmp_path)

    loader.start()
    loader.join(TIMEOUT_S)

    assert recorder.scenes == []
    assert recorder.errors == [('elevation', message)]
    assert feature_fetch.calls == []


def test_a_map_error_keeps_the_heights_scene(tmp_path):
    recorder = Recorder()
    dem_fetch = FakeFetch(heights())
    feature_fetch = FakeFetch(error=DataError('Overpass did not answer'))
    loader = make_loader(recorder, dem_fetch, feature_fetch, cache_root=tmp_path)

    loader.start()
    loader.join(TIMEOUT_S)

    assert recorder.completions == [False]
    assert recorder.scenes[0][0].features is None
    assert recorder.errors == [('map', 'Overpass did not answer')]


def test_cancel_while_the_features_load_stops_the_callbacks(tmp_path):
    recorder = Recorder()
    dem_fetch = FakeFetch(heights())
    feature_fetch = FakeFetch(features())
    feature_fetch.block()
    loader = make_loader(recorder, dem_fetch, feature_fetch, cache_root=tmp_path)

    loader.start()
    assert feature_fetch.started.wait(TIMEOUT_S)
    assert not loader.cancelled

    loader.cancel()

    assert loader.cancelled
    assert feature_fetch.cancel.is_set()  # the fetch sees the cancel event
    feature_fetch.release.set()
    loader.join(TIMEOUT_S)
    assert recorder.completions == [False]
    assert recorder.errors == []


def test_cancel_drops_the_callbacks_that_wait_for_the_main_thread(tmp_path):
    recorder = Recorder()
    dispatch = DeferredDispatch()
    loader = make_loader(
        recorder,
        FakeFetch(heights()),
        FakeFetch(features()),
        dispatch=dispatch,
        cache_root=tmp_path,
    )

    loader.start()
    loader.join(TIMEOUT_S)
    assert dispatch.size == 2  # the heights scene and the scene with the features

    loader.cancel()

    assert dispatch.run() == 2
    # The wrapper checks the flag on the main thread, so nothing arrives.
    assert recorder.scenes == [] and recorder.errors == []


@pytest.mark.parametrize('stage', ['heights', 'features'])
def test_a_cancelled_download_is_silent(tmp_path, stage):
    recorder = Recorder()
    cancelled = Cancelled('the download was cancelled')
    dem_fetch = FakeFetch(heights(), cancelled if stage == 'heights' else None)
    feature_fetch = FakeFetch(features(), cancelled if stage == 'features' else None)
    loader = make_loader(recorder, dem_fetch, feature_fetch, cache_root=tmp_path)

    loader.start()
    loader.join(TIMEOUT_S)

    expected = [] if stage == 'heights' else [False]
    assert recorder.completions == expected
    assert recorder.errors == []


def test_the_queue_renders_in_the_order_of_submission():
    recorder = Recorder()
    render = FakeRender()
    queue = RenderQueue(
        recorder.on_done,
        recorder.on_render_error,
        dispatch=SyncDispatch(),
        render=render,
    )
    try:
        submitted = []
        for key in ('first', 'second', 'third'):
            one = job(key)
            submitted.append(one)
            queue.submit(one)
        wait_for(lambda: len(recorder.keys) == 3)
    finally:
        queue.shutdown()

    assert recorder.keys == ['first', 'second', 'third']
    assert [call[1] for call in render.calls] == [one.options for one in submitted]
    assert [call[2] for call in render.calls] == [one.size for one in submitted]
    assert all(isinstance(surface, cairo.ImageSurface) for _, surface in recorder.renders)
    assert recorder.render_errors == []


def test_a_new_job_with_the_same_key_replaces_the_pending_one():
    recorder = Recorder()
    render = FakeRender()
    render.block()  # the first job holds the worker until the test lets it go
    queue = RenderQueue(recorder.on_done, dispatch=SyncDispatch(), render=render)
    try:
        old = RenderOptions()
        newer = RenderOptions(line_count=9)
        newest = RenderOptions(line_count=15)
        queue.submit(job('preview', old))
        wait_for(lambda: len(render.calls) == 1)

        queue.submit(job('preview', newer))
        queue.submit(job('preview', newest))
        assert queue.pending == 1

        render.release.set()
        wait_for(lambda: len(recorder.keys) == 2)
    finally:
        queue.shutdown()

    assert [call[1] for call in render.calls] == [old, newest]
    assert recorder.keys == ['preview', 'preview']


def test_clear_drops_the_pending_jobs_and_the_running_picture():
    recorder = Recorder()
    render = FakeRender()
    render.block()
    queue = RenderQueue(recorder.on_done, dispatch=SyncDispatch(), render=render)
    try:
        queue.submit(job('running'))
        wait_for(lambda: len(render.calls) == 1)
        queue.submit(job('waiting'))
        assert queue.pending == 1

        queue.clear()

        assert queue.pending == 0
        render.release.set()  # the running picture is finished, but its surface is dropped
        queue.submit(job('after'))  # a sentinel behind the dropped result
        wait_for(lambda: len(recorder.keys) == 1)
    finally:
        queue.shutdown()

    assert recorder.keys == ['after']


def test_clear_drops_a_result_that_waits_for_the_main_thread():
    recorder = Recorder()
    dispatch = DeferredDispatch()
    render = FakeRender()
    queue = RenderQueue(recorder.on_done, dispatch=dispatch, render=render)
    try:
        queue.submit(job('drawn'))
        wait_for(lambda: dispatch.size == 1)  # drawn, the surface waits for the main thread

        queue.clear()

        assert dispatch.run() == 1
    finally:
        queue.shutdown()

    assert recorder.renders == []


def test_a_failing_picture_reports_an_error_and_the_queue_keeps_going():
    recorder = Recorder()
    render = FakeRender(error=RuntimeError('no surface'), fail_on=0)
    queue = RenderQueue(
        recorder.on_done,
        recorder.on_render_error,
        dispatch=SyncDispatch(),
        render=render,
    )
    try:
        queue.submit(job('broken'))
        queue.submit(job('fine'))
        wait_for(lambda: len(recorder.keys) == 1)
    finally:
        queue.shutdown()

    assert recorder.render_errors == [('broken', 'no surface')]
    assert recorder.keys == ['fine']


def test_shutdown_stops_the_thread_and_drops_later_jobs():
    recorder = Recorder()
    render = FakeRender()
    queue = RenderQueue(recorder.on_done, dispatch=SyncDispatch(), render=render)

    queue.shutdown()

    assert not queue._thread.is_alive()
    queue.submit(job('late'))
    assert queue.pending == 0
    assert render.calls == []
    assert recorder.renders == []
