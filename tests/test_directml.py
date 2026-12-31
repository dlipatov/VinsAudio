import os
from unittest.mock import Mock

import numpy as np
import pytest

from vins_audio.config.paths import MODEL_DIR
from vins_audio.models import directml
from vins_audio.models.stream import Stream


def test_binding_failure_retries_a_clean_standard_stream(monkeypatch):
    model = object.__new__(directml.GpuModel)
    model.binding = True
    model.warmed = False
    model.state = (2,)
    model.enroll = Mock()
    model.enroll.run.return_value = [1, 2, 3]
    model.chunk = Mock()
    model.chunk.run.return_value = (np.zeros((1, 3, 512), "f"), None, None)
    broken = Mock(side_effect=RuntimeError("Device storage unavailable"))
    monkeypatch.setattr(directml, "_DeviceDecoder", broken)
    ref = np.ones(48000, "f")
    stream = model.stream(ref)
    assert not model.binding and model.warmed
    assert stream.decoder is model.chunk
    assert stream.initial and not stream.pending.size and not stream.hidden.any()
    assert model.chunk.run.call_count == 8
    assert model.stream(ref) is not stream
    broken.assert_called_once()
    assert model.chunk.run.call_count == 8


def test_binding_fallback_propagates_unavailable_standard_inference(monkeypatch):
    model = object.__new__(directml.GpuModel)
    model.binding, model.warmed = True, False
    prepare = Mock(side_effect=[RuntimeError("Bind failed"), RuntimeError("Driver failed")])
    monkeypatch.setattr(model, "_prepare", prepare)
    with pytest.raises(RuntimeError, match="Driver failed"):
        model.stream(np.ones(48000, "f"))
    assert prepare.call_count == 2
    assert not model.binding and not model.warmed


@pytest.mark.integration
@pytest.mark.skipif(os.getenv("VINS_AUDIO_TEST_GPU") != "1", reason="Requires DirectML")
def test_device_states_are_private_and_match_standard_inference(monkeypatch):
    monkeypatch.setenv("VINS_AUDIO_NO_BINDING", "0")
    model = directml.GpuModel(MODEL_DIR)
    rng = np.random.default_rng(216)
    refs = [rng.normal(0, 0.08, 48000).astype("f") for _ in range(2)]
    streams = [(model.stream(ref), Stream(model, ref)) for ref in refs]
    assert model.warmed and model.binding
    assert streams[0][0].decoder is not streams[1][0].decoder
    first = None
    for i in range(16):
        for index, (bound, ordinary) in enumerate(streams):
            x = rng.normal(0, 0.05, 384 if i else 512).astype("f")
            expected = ordinary.push(x)
            actual = bound.push(x)
            np.testing.assert_allclose(actual, expected, atol=1e-5, rtol=0)
            assert np.isfinite(actual).all() and actual.any()
            if not index and not i:
                first = (x, expected.copy())
    # A reset with the same profile must discard all previous recurrent state.
    x, expected = first
    np.testing.assert_allclose(model.stream(refs[0]).push(x), expected, atol=1e-5, rtol=0)
