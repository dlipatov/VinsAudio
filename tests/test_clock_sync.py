import numpy as np
import pytest

from vins_audio.audio.clock_sync import ClockSync


@pytest.mark.parametrize("ppm", [-500, -300, 0, 300, 500])
def test_eight_hours_of_virtual_clock_error(ppm):
    sync = ClockSync(44100)
    initial = 0.060
    backlog = initial
    # Integrate the control loop in two-second windows on virtual clocks.
    for _ in range(8 * 60 * 30):
        sync.update(88200, backlog)
        backlog += 2 * (ppm / 1e6 - sync.trim)
        assert abs(backlog - initial) < 0.010
    assert abs(sync.trim - ppm / 1e6) < 1e-8


def test_packet_jitter_and_overload():
    rng = np.random.default_rng(42)
    sync = ClockSync(44100)
    backlog = 0.06
    for i in range(5000):
        jitter = rng.uniform(-0.008, 0.008)
        sync.update(1058, backlog + jitter)
        if i == 1000:
            backlog += 0.040
        backlog += 0.024 * (0.0003 - sync.trim)
        assert abs(sync.trim) <= 0.001
    assert abs(backlog - 0.06) < 0.005


@pytest.mark.parametrize("trim", [-0.001, 0, 0.0003, 0.001])
def test_cubic_resampling_across_uneven_blocks(trim):
    sync = ClockSync(44100)
    sync.trim = trim
    sample = np.sin(2 * np.pi * 1000 * np.arange(44100) / 44100).astype("f")
    parts = np.split(sample, [1, 5, 353, 354, 1411, 2469, 19590])
    output = np.concatenate([sync.process(piece) for piece in parts])
    assert abs(len(output) - len(sample) / (1 + trim)) < 1.00001
    expected = np.sin(2 * np.pi * 1000 * (np.arange(len(output)) * (1 + trim) - 2) / 44100)
    np.testing.assert_allclose(output[4:], expected[4:], atol=2e-5)
    assert np.isfinite(output).all()
