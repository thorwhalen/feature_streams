"""Tests of the streams, with generated signals and no device."""

import importlib
import json
from itertools import cycle, islice, repeat
from threading import Event
from types import SimpleNamespace

import numpy as np
import pytest
from pynput.keyboard import Key

import util
from audio_input_stream import AudioInputConfig
from audio_input_stream import core as audio_core
from keyboard_stream.core import KeyboardConfig, KeyboardStreamState
from network_stream import NetworkConfig
from synth_stream.core import SynthConfig, SynthEngine, Waveform


# ---- command lines ----


@pytest.mark.parametrize("name", ["audio_input_stream", "trackpad_stream"])
def test_command_line_records(name, tmp_path, monkeypatch):
    main_module = importlib.import_module(f"{name}.__main__")
    items = ({"i": i} for i in range(3))
    monkeypatch.setattr(main_module, name, lambda config: items)
    filepath = tmp_path / "recorded.jsonl"
    monkeypatch.setattr("sys.argv", [name, "--record", str(filepath)])
    main_module.main()
    recorded = [json.loads(line) for line in filepath.read_text().splitlines()]
    assert [item["i"] for item in recorded] == [0, 1, 2]


# ---- synth ----


def _played(waveform, n_blocks=4, frames=1000):
    engine = SynthEngine(SynthConfig(sample_rate=44100, channels=1))
    engine.waveform = waveform
    engine.pitch_hz = engine.target_pitch_hz = 441.0  # 100 samples a cycle
    engine.amplitude = engine.target_amplitude = 1.0
    blocks = np.zeros((n_blocks, frames, 1))
    for block in blocks:
        engine._audio_callback(block, frames, None, None)
    return blocks.ravel()


@pytest.mark.parametrize("waveform", [Waveform.SAW, Waveform.TRIANGLE])
def test_waveforms_stay_in_range_and_repeat(waveform):
    samples = _played(waveform)
    assert np.abs(samples).max() <= 1
    assert samples.max() > 0.95 and samples.min() < -0.95
    # half a sample off the jumps, so that rounding does not matter
    middle = np.arange(25, 3900, 50)
    np.testing.assert_allclose(samples[middle], samples[middle + 100], atol=1e-6)


# ---- audio features ----


class HopPitch:
    """Like aubio.pitch: takes exactly hop_size samples at a time"""

    def __init__(self, method, buf_size, hop_size, sample_rate):
        self.hop_size = hop_size
        self.taken = []

    def set_unit(self, unit): ...
    def set_silence(self, silence): ...

    def __call__(self, samples):
        if len(samples) != self.hop_size:
            raise ValueError(f"input size of pitch should be {self.hop_size}")
        self.taken.extend(samples)
        return np.array([len(self.taken)], dtype="float32")

    def get_confidence(self):
        return 0.75


@pytest.mark.parametrize("block_size, n_taken", [(2048, 2048), (1300, 1024)])
def test_pitch_detector_takes_hops(monkeypatch, block_size, n_taken):
    monkeypatch.setattr(audio_core, "AUBIO_AVAILABLE", True)
    monkeypatch.setattr(
        audio_core, "aubio", SimpleNamespace(pitch=HopPitch), raising=False
    )
    config = AudioInputConfig(block_size=block_size, hop_size=512)
    extractor = audio_core.AudioFeatureExtractor(config)
    block = np.sin(np.arange(block_size) / 10).astype("float32")
    features = extractor.extract_features(block)
    assert features["pitch_hz"] == n_taken
    assert features["pitch_confidence"] == 0.75
    np.testing.assert_array_equal(extractor.pitch_detector.taken, block[-n_taken:])


def test_pitch_of_a_tone_with_aubio(monkeypatch):
    monkeypatch.setattr(audio_core, "aubio", pytest.importorskip("aubio"), raising=False)
    monkeypatch.setattr(audio_core, "AUBIO_AVAILABLE", True)
    extractor = audio_core.AudioFeatureExtractor(AudioInputConfig())
    tone = 0.5 * np.sin(2 * np.pi * 440 * np.arange(2048) / 44100)
    assert extractor.extract_features(tone)["pitch_hz"] == pytest.approx(440, rel=0.01)


# ---- keyboard ----


def _key_events(*presses_and_releases):
    state = KeyboardStreamState(KeyboardConfig())
    for action, key in presses_and_releases:
        key = SimpleNamespace(char=key) if len(key) == 1 else Key(key)
        getattr(state, f"on_{action}")(key)
        yield state.event_queue.get_nowait()


@pytest.mark.parametrize("modifier, shift", [("shift", 1), ("ctrl", -1)])
def test_the_pressed_note_is_released(modifier, shift):
    note = 60 + 12 * shift
    events = list(
        _key_events(
            ("press", modifier),
            ("press", "a"),
            ("release", modifier),
            ("release", "a"),
            ("press", "a"),
            ("press", modifier),
            ("release", "a"),
        )
    )
    notes = [(e["event_type"], e["midi_note"], e["octave_shift"]) for e in events]
    assert notes == [
        ("press", None, shift),
        ("press", note, shift),
        ("release", None, 0),
        ("release", note, shift),
        ("press", 60, 0),
        ("press", None, shift),
        ("release", 60, 0),
    ]


def test_a_digit_is_released_as_another_character():
    state = KeyboardStreamState(KeyboardConfig())
    for _ in range(2):
        state.on_press(SimpleNamespace(char="1", vk=18))
        state.on_press(Key("shift"))
        state.on_release(SimpleNamespace(char="!", vk=18))
        state.on_release(Key("shift"))
        press, _, release, _ = [state.event_queue.get_nowait() for _ in range(4)]
        assert (press["event_type"], press["key"], press["midi_note"]) == ("press", "1", 60)
        assert (release["key"], release["midi_note"]) == ("1", 60)


def test_a_letter_whose_code_changes_with_shift_is_released():
    lower, upper = (SimpleNamespace(char=c, vk=ord(c)) for c in "aA")  # as on X11
    state = KeyboardStreamState(KeyboardConfig())
    for pressed, released, note in [(lower, upper, 60), (upper, lower, 72)]:
        if pressed is upper:
            state.on_press(Key("shift"))
        state.on_press(pressed)
        press = [state.event_queue.get_nowait() for _ in range(state.event_queue.qsize())][-1]
        (state.on_release if pressed is upper else state.on_press)(Key("shift"))
        state.on_release(released)
        _, release = [state.event_queue.get_nowait() for _ in range(2)]
        assert (press["midi_note"], release["midi_note"]) == (note, note)
        state.on_release(Key("shift"))
        state.event_queue.get_nowait()
    assert not state.pressed_notes and not state.pressed_keys


def test_a_key_released_without_a_character():
    state = KeyboardStreamState(KeyboardConfig())
    state.on_press(SimpleNamespace(char="1", vk=18))
    state.on_release(SimpleNamespace(char=None, vk=18))
    _, release = [state.event_queue.get_nowait() for _ in range(2)]
    assert (release["event_type"], release["midi_note"]) == ("release", 60)


def test_release_of_a_key_that_was_not_seen_pressed():
    (event,) = _key_events(("release", "s"))
    assert (event["midi_note"], event["octave_shift"]) == (62, 0)


# ---- merge ----


def test_merge_latest_emits_each_value_of_each_stream():
    streams = [[{"stream": s, "i": i} for i in range(5)] for s in range(3)]
    merged = list(islice(util.merge_streams(*map(iter, streams)), 100))
    assert len(merged) == 15
    for s, stream in enumerate(streams):
        assert [item for item in merged if item["stream"] == s] == stream


def test_merge_latest_does_not_wait_for_silent_streams():
    stop = Event()

    def silent():
        stop.wait(10)
        yield from ()

    def ticks():
        for i in range(60):
            util.time.sleep(0.004)
            yield {"i": i}

    start = util.time.monotonic()
    merged = util.merge_streams(ticks(), *(silent() for _ in range(9)))
    items = list(islice(merged, 60))
    duration = util.time.monotonic() - start
    stop.set()
    assert [item["i"] for item in items] == list(range(60))
    assert duration < 3  # waiting 10 ms for each silent stream at each item takes 5.4 s
    assert list(islice(merged, 1)) == []  # the merged stream ends


def test_merge_latest_keeps_the_items_of_a_slow_stream():
    stop = Event()

    def fast():
        while not stop.is_set():
            util.time.sleep(0.001)
            yield {"fast": True}

    def slow():
        for i in range(8):
            util.time.sleep(0.02)
            yield {"i": i}

    items = []
    merged = util.merge_streams(fast(), slow())
    for item in islice(merged, 200):
        util.time.sleep(0.01)  # a consumer that is slower than the fast stream
        items.append(item)
        if len(items) == 60:
            stop.set()
    assert [item["i"] for item in items if "i" in item] == list(range(8))


def test_merge_combine_keeps_the_last_values():
    merged = util.merge_streams(repeat({"a": 1}), cycle([{"b": 2}]), strategy="combine")
    item = next(item for item in islice(merged, 100) if "b" in item)
    merged.close()
    assert (item["a"], item["b"]) == (1, 2)


# ---- network ----


def test_the_default_host_is_this_machine():
    assert NetworkConfig().host == "127.0.0.1"
