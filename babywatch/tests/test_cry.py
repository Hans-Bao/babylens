import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from cry import CryEpisodes, describe, to_wav  # noqa: E402

CRY = {"status": "ok", "is_crying": True, "cry_probability": 0.95, "confidence": "medium",
       "predictions": [{"label": "hungry", "title": "饿了", "probability": 0.41},
                       {"label": "tired", "title": "困了", "probability": 0.25}],
       "context_reasons": ["距上次喂奶已 170 分钟，饿的可能性较大"]}
NOT_CRY = {"status": "no_cry_detected", "is_crying": False, "cry_probability": 0.12, "predictions": []}


def test_episode_from_frigate_on_off_and_merge_gap():
    c = CryEpisodes(tail_s=30, merge_gap_s=120, lead_s=2)
    c.frigate(1000, True)
    assert c.active and c.current.start == 998
    c.frigate(1100, False)                 # Frigate only sends OFF 30 s after it stops hearing crying
    assert not c.active and c.current.end == 1070
    assert c.pop_finished(1150) is None    # still inside the merge gap
    c.frigate(1160, True)                  # cries again after a soothing pause: same episode
    assert c.active and c.current.end is None and c.current.start == 998
    c.frigate(1300, False)
    assert c.pop_finished(1419) is None
    ep = c.pop_finished(1420)
    assert ep.start == 998 and ep.end == 1270 and ep.duration == 272
    assert c.current is None


def test_short_blip_still_has_positive_duration():
    c = CryEpisodes(tail_s=30, lead_s=2)
    c.frigate(1000, True)
    c.frigate(1010, False)                 # OFF arrives earlier than tail_s
    assert c.current.duration == 1


def test_analysis_schedule():
    c = CryEpisodes(first_after_s=4, every_s=30, max_analyses=2, lead_s=2)
    assert not c.analysis_due(1000)
    c.frigate(1000, True)                  # start = 998
    assert not c.analysis_due(1003)
    assert c.analysis_due(1004)
    c.add_analysis(1004, NOT_CRY)
    assert not c.analysis_due(1020)
    assert c.analysis_due(1034)
    c.add_analysis(1034, CRY)
    assert not c.analysis_due(1100)        # at most 2 analyses
    c.frigate(1200, False)
    assert not c.analysis_due(1300)        # no more analysis once it has stopped


def test_confirmation_and_best_result():
    c = CryEpisodes()
    c.frigate(0, True)
    assert c.current.confirmed is None     # never analysed (babycry not installed / no audio)
    c.add_analysis(5, {"status": "error", "error": "音频流没有数据"})
    assert c.current.confirmed is None
    c.add_analysis(35, NOT_CRY)
    assert c.current.confirmed is False
    c.add_analysis(65, CRY)
    assert c.current.confirmed is True and c.current.best is CRY and c.current.probability == 0.95


def test_describe():
    c = CryEpisodes(tail_s=0, lead_s=0)
    c.frigate(0, True)
    c.add_analysis(5, CRY)
    c.frigate(200, False)
    summary, detail = describe(c.current)
    assert summary == "哭了 3 分 20 秒，可能：饿了"
    assert "饿了 41%" in detail and "置信度中" in detail and "距上次喂奶" in detail
    c2 = CryEpisodes(tail_s=0, lead_s=0)
    c2.frigate(0, True)
    c2.frigate(45, False)
    assert describe(c2.current) == ("哭了 45 秒", "")


def test_to_wav_roundtrip():
    import io
    import wave
    x = (np.sin(np.arange(8000) / 8000 * 2 * np.pi * 440) * 10000).astype(np.int16)
    with wave.open(io.BytesIO(to_wav(x))) as w:
        assert w.getframerate() == 8000 and w.getnchannels() == 1 and w.getnframes() == 8000
