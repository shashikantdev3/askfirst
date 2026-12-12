"""The noise gate before the live model: untouched in a quiet room, clear turns in a loud one."""

from app.live.noise_gate import HOLD_CHUNKS, PRE_ROLL_CHUNKS, NoiseGate
from app.live.session import level_db
from tests.test_live_session import EXCEPTION, Harness, run
from tests.test_live_session import RuleBrain as Brain
from tests.test_screen_number import speech

NOISE, TALK, BANG = speech(-28), speech(-14), speech(-5)


def feed(gate, chunk, n, **kw):
    out, marks = [], []
    for _ in range(n):
        chunks, mark = gate.push(chunk, level_db(chunk), **kw)
        out += chunks
        marks += [mark] if mark else []
    return out, marks


def test_quiet_room_is_untouched():
    gate = NoiseGate()
    stream = [speech(-70)] * 60 + [speech(-20)] * 50 + [speech(-70)] * 60
    out = []
    for chunk in stream:
        out += gate.push(chunk, level_db(chunk))[0]
    assert out == stream


def test_noise_is_turned_down_and_speech_passes_with_its_first_syllable():
    gate = NoiseGate()
    feed(gate, NOISE, 100)
    assert max(level_db(c) for c in feed(gate, NOISE, 50)[0]) < -50
    opening, marks = feed(gate, TALK, 3)
    assert marks == ["start"] and gate.open
    assert opening.count(TALK) == 3 and NOISE in opening  # the pre-roll
    assert len(opening) <= PRE_ROLL_CHUNKS + 3
    assert feed(gate, TALK, 40) == ([TALK] * 40, [])


def test_own_turns_send_only_the_users_turn():
    gate = NoiseGate(own_turns=True)
    assert feed(gate, NOISE, 100) == ([], [])
    out, marks = feed(gate, TALK, 30)
    assert marks == ["start"] and out.count(TALK) == 30
    assert feed(gate, NOISE, 10) == ([NOISE] * 10, [])  # a 0.4 s pause inside the sentence
    feed(gate, TALK, 10)
    out, marks = feed(gate, NOISE, 60)
    assert marks == ["end"] and len(out) in (HOLD_CHUNKS, HOLD_CHUNKS + 1)


def test_own_turns_in_a_quiet_room():
    gate = NoiseGate(own_turns=True)
    assert feed(gate, speech(-75), 60) == ([], [])
    assert feed(gate, speech(-25), 30)[1] == ["start"]
    assert feed(gate, speech(-75), 30)[1] == ["end"]
    assert feed(gate, speech(-55), 30) == ([], [])  # a fan, a page turning


def test_talking_in_the_very_first_second_is_not_lost():
    gate = NoiseGate(own_turns=True)
    first, _ = feed(gate, NOISE, 8)
    out, marks = feed(gate, TALK, 40)
    assert first == [] and marks == ["start"] and out.count(TALK) == 40


def test_bangs_do_not_open_it_and_over_the_agent_it_takes_more():
    gate = NoiseGate(own_turns=True)
    feed(gate, NOISE, 100)
    feed(gate, BANG, 2)
    assert feed(gate, NOISE, 1)[1] == [] and not gate.open
    feed(gate, NOISE, 10, strict=True)
    feed(gate, BANG, 4, strict=True)  # would open it in silence
    assert not gate.open
    feed(gate, NOISE, 10, strict=True)
    assert feed(gate, TALK, 8, strict=True)[1] == ["start"]  # a real interruption does


def test_noise_before_the_first_turn_switches_the_session_and_never_after():
    async def scenario():
        async with Harness(Brain()) as h:
            t = [100.0]
            h.session.clock = lambda: t[0]
            first, marks = h.link, []
            for _ in range(60):
                t[0] += 0.04
                await h.session.client_audio(NOISE)
            assert h.link is not first and h.link.spec.own_turns and not first.spec.own_turns

            async def spy(started):
                marks.append(started)

            h.link.mark_turn = spy
            for chunk in [TALK] * 20 + [NOISE] * 30:
                t[0] += 0.04
                await h.session.client_audio(chunk)
            assert marks == [True, False]
            await h.say(EXCEPTION)  # the conversation goes on over the new link
            assert h.last_pending()["number_required"]
            second = h.link
            await h.session.client_message({"type": "shop_floor", "on": True})
            assert h.link is second

    run(scenario())


def test_shop_floor_mode_in_mid_conversation_does_not_restart():
    async def scenario():
        async with Harness(Brain()) as h:
            first = h.link
            await h.say(EXCEPTION)
            await h.session.client_message({"type": "shop_floor", "on": True})
            assert h.link is first and h.last_pending()["screen_number"]

    run(scenario())


def test_noise_that_cuts_off_the_read_back_makes_the_agent_say_it_again():
    from app.live.link import AgentTranscript, Interrupted, TurnComplete
    from tests.test_screen_number import FIELDS

    async def scenario():
        async with Harness(Brain()) as h:
            t, sent = [100.0], []
            h.session.clock = lambda: t[0]
            await h.session.client_message({"type": "shop_floor", "on": True})

            async def spy(text):
                sent.append(text)

            h.link.send_text = spy

            async def hear(chunk, n):
                for _ in range(n):
                    t[0] += 0.04
                    await h.session.client_audio(chunk)

            async def cut_by(words):
                await h.link.queue.put(AgentTranscript("Log a spend exception: two lakh"))
                await h.settle()
                await hear(TALK, 12)
                await h.link.queue.put(Interrupted())
                await h.link.queue.put(TurnComplete())
                await h.settle()
                await hear(NOISE, 25)
                if words:
                    from app.live.link import UserTranscript

                    await h.link.queue.put(UserTranscript(words, finished=True))
                    await h.settle()
                await hear(NOISE, 80)

            await hear(NOISE, 100)
            await h.session.propose("log_spend_exception", dict(FIELDS))
            await cut_by(None)  # a voice in the crowd: no words for us
            assert len(sent) == 1 and "background noise" in sent[0] and "two lakh" in sent[0]
            sent.clear()
            await cut_by("No wait, the amount is 2.4 lakh.")  # the user: no need to repeat
            assert not any("background noise" in s for s in sent)

    run(scenario())


def test_babble_is_left_to_the_models_own_turn_detection():
    """A crowd's level jumps from chunk to chunk, unlike a machine's."""
    crowd = [speech(v) for v in (-30, -24, -27, -21, -29, -23, -31, -25)] * 12

    async def scenario():
        async with Harness(Brain()) as h:
            t = [100.0]
            h.session.clock = lambda: t[0]
            await h.session.client_message({"type": "shop_floor", "on": True})
            assert h.link.spec.own_turns
            for chunk in crowd:
                t[0] += 0.04
                await h.session.client_audio(chunk)
            assert not h.link.spec.own_turns and not h.session.noise_gate.steady
            assert h.session.number_reason() == "shop-floor mode"  # the number is still asked for

    run(scenario())
    gate = NoiseGate()
    out = []
    for chunk in crowd:
        out += gate.push(chunk, level_db(chunk))[0]
    assert out == crowd


def test_a_microphone_that_starts_silent_does_not_make_the_noise_look_like_speech():
    """Seen in a recording: the agent greeted the factory."""
    gate = NoiseGate(own_turns=True)
    assert feed(gate, bytes(1280), 12) == ([], [])
    assert feed(gate, NOISE, 150)[1] == []
    assert feed(gate, TALK, 10)[1] == ["start"]


def test_a_bang_after_the_last_word_does_not_hold_the_turn_open():
    """Seen in a recording: a bang every second kept the turn open, and the reply took 5 s."""
    gate = NoiseGate(own_turns=True)
    feed(gate, NOISE, 120)
    feed(gate, TALK, 20)
    marks = []
    for chunk in ([NOISE] * 9 + [BANG]) * 4:
        marks += feed(gate, chunk, 1)[1]
    assert marks == ["end"]


def test_a_swell_right_after_the_microphone_opens_is_not_a_turn():
    gate = NoiseGate(own_turns=True)
    feed(gate, speech(-32), 28)
    assert feed(gate, speech(-24), 20)[1] == []  # 8 dB louder, but the room is hardly known yet
    assert feed(gate, TALK, 10)[1] == ["start"]  # the user is still heard
