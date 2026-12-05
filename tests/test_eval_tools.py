import pytest

np = pytest.importorskip("numpy")

from eval.audio_tools import RATE, mix, pink_noise, rms  # noqa: E402
from eval.run_noise_eval import heard, matches  # noqa: E402


def test_mix_hits_target_snr():
    rng = np.random.default_rng(0)
    t = np.arange(RATE) / RATE
    speech = (0.3 * np.sin(2 * np.pi * 220 * t)).astype(np.float32)
    noise = pink_noise(RATE, rng)
    out = mix(speech, noise, 10.0)
    measured = 20 * np.log10(rms(speech) / rms(out - speech))
    assert abs(measured - 10.0) < 0.5
    assert np.array_equal(mix(speech, noise, None), speech)


def test_matches_and_heard():
    assert matches(
        {"vendor": "deccan hydraulics", "amount_inr": 230000},
        {"vendor": "Deccan Hydraulics", "amount_inr": 230000},
    )
    assert not matches(
        {"vendor": "Deccan Hydraulics", "amount_inr": 220000},
        {"vendor": "Deccan Hydraulics", "amount_inr": 230000},
    )
    h = heard(
        "I need a 2.3 lakh pump from Decan Hydraulics today",
        {"vendor": "Deccan Hydraulics", "amount_inr": 230000},
    )
    assert h == {"amount": True, "vendor": True}
