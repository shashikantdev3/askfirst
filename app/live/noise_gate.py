"""Hear the user's turns in a noisy room: a level gate on the microphone stream, with two uses.

Gemini Live decides from the audio when the user starts and stops talking. On a shop floor the
noise never stops, and it then misses turns and interruptions, or transcribes words nobody said.

- own_turns (steady noise such as machines or a road, heard before the first turn, or shop-floor
  mode): this gate marks the start and the end of every user turn; nothing is sent in between.
- otherwise, if steady noise starts later, the gaps between the user's words are turned down to
  near silence, so the model's own turn detection has something to work with.

A quiet room is untouched. So is babble: a crowd's level jumps about like the user's own voice, so
a level gate cannot tell them apart, and the model's own detection does better there.

It looks at the level in the speech band only (about 400 to 3,400 Hz), so engine rumble and hum do
not open it.
"""

from __future__ import annotations

import math
from array import array
from collections import deque
from itertools import pairwise
from typing import Literal

Event = Literal["start", "end"] | None

SILENCE_DB = -90.0  # digital silence
NOISY_FLOOR_DB = -50.0  # a room floor above this is a noisy place
QUIET_FLOOR_DB = -60.0  # own_turns in a quiet room: never listen for anything softer than this
FLOOR_CHUNKS = 250  # about 10 s of 40 ms chunks
FLOOR_PERCENTILE = 0.15
WARM_UP_CHUNKS = 25
# Until it has heard the room for 4 s the floor is a guess, and a swell of noise can look like a
# turn: an empty first turn, seen live, made the model lose the transcript of the real one.
EARLY_CHUNKS, EARLY_DB = 100, 4.0
JUDGE_CHUNKS = 38  # after 1.5 s: what kind of noise is this?
STEADY_STEP_DB = 2.0  # mean change between chunks: machines and roads up to 1, babble about 3
# Someone is talking: the speech band is this far above the floor, in this many of the last chunks.
OPEN_DB, OPEN_NEED, OPEN_OF = 6.0, 3, 4
QUIET_OPEN_DB = 12.0
# Over the agent's voice it takes more, so one bang does not cut off a read-back.
STRICT_DB, STRICT_NEED, STRICT_OF = 6.0, 5, 7
HOLD_MARGIN_DB = 0.5  # stays open down to this far below the opening level
SPEAKER_DROP_DB = 9.0  # an interruption may be this far below the user's usual level
HOLD_CHUNKS = 20  # 0.8 s: longer than the pauses inside a sentence
PRE_ROLL_CHUNKS = 12  # sent first when the gate opens, so the first syllable is not lost
LOW_HZ, HIGH_HZ = 400.0, 3400.0
CLOSED_GAIN = 0.03  # -30 dB


def quieter(pcm16: bytes, gain: float = CLOSED_GAIN) -> bytes:
    samples = array("h")
    samples.frombytes(pcm16[: len(pcm16) // 2 * 2])
    return array("h", [int(s * gain) for s in samples]).tobytes()


class SpeechBand:
    """Level of a 16 kHz stream between about 400 and 3,400 Hz: a second-order high-pass and two
    one-pole low-passes, kept running across chunks."""

    def __init__(self, low: float = LOW_HZ, high: float = HIGH_HZ, rate: int = 16_000) -> None:
        k = math.tan(math.pi * low / rate)
        norm = 1 / (1 + math.sqrt(2) * k + k * k)
        self.b0, self.a1 = norm, 2 * (k * k - 1) * norm
        self.a2 = (1 - math.sqrt(2) * k + k * k) * norm
        self.g = 1 - math.exp(-2 * math.pi * high / rate)
        self.state = (0.0, 0.0, 0.0, 0.0)

    def level_db(self, pcm16: bytes) -> float:
        samples = array("h")
        samples.frombytes(pcm16[: len(pcm16) // 2 * 2])
        if not samples:
            return -120.0
        b0, a1, a2, g = self.b0, self.a1, self.a2, self.g
        z1, z2, p, q = self.state
        power = 0.0
        for x in samples:
            y = b0 * x + z1
            z1 = -2 * b0 * x - a1 * y + z2
            z2 = b0 * x - a2 * y
            p += g * (y - p)
            q += g * (p - q)
            power += q * q
        self.state = (z1, z2, p, q)
        return 10 * math.log10(power / len(samples) / 32768.0**2 + 1e-12)


class NoiseGate:
    def __init__(self, own_turns: bool = False) -> None:
        self.own_turns = own_turns
        self.open = False
        self._band = SpeechBand()
        self._levels: deque[float] = deque(maxlen=FLOOR_CHUNKS)  # all frequencies: is it noisy?
        self._speech: deque[float] = deque(maxlen=FLOOR_CHUNKS)  # speech band: is someone talking?
        self._recent: deque[float] = deque(maxlen=STRICT_OF)
        self._pre_roll: deque[bytes] = deque(maxlen=WARM_UP_CHUNKS)
        self._hold = 0
        self._steady: bool | None = None
        self._turn: list[float] = []  # levels since the gate opened
        self.user_db: float | None = None  # the user's usual speaking level

    def learn_user(self) -> None:
        """The last turn had words for us: remember how loud this user is."""
        if len(self._turn) >= 5:
            level = self._p90(self._turn)
            self.user_db = level if self.user_db is None else 0.7 * self.user_db + 0.3 * level

    @staticmethod
    def _p90(levels: list[float]) -> float:
        return sorted(levels)[int(0.9 * (len(levels) - 1))]

    @staticmethod
    def _floor(levels: deque[float]) -> float | None:
        if len(levels) < WARM_UP_CHUNKS:
            return None
        ordered = sorted(levels)
        return ordered[int(len(ordered) * FLOOR_PERCENTILE)]

    @property
    def noisy(self) -> bool:
        floor = self._floor(self._levels)
        return floor is not None and floor >= NOISY_FLOOR_DB

    @property
    def judged(self) -> bool:
        return self._steady is not None

    @property
    def steady(self) -> bool:
        """Machines or a road, not a crowd. Judged once, on the first moments with the mic open,
        before anyone speaks."""
        return self._steady is not False

    def _judge(self) -> None:
        if self._steady is None and len(self._speech) >= JUDGE_CHUNKS:
            levels = list(self._speech)
            steps = [abs(b - a) for a, b in pairwise(levels)]
            self._steady = sum(steps) / len(steps) < STEADY_STEP_DB

    def push(
        self, pcm16: bytes, level_db: float, *, strict: bool = False
    ) -> tuple[list[bytes], Event]:
        """One microphone chunk in; the chunks to send on, in order, and a turn mark."""
        if level_db < SILENCE_DB and not self._levels:
            # The microphone is still starting: this is not how the room sounds.
            return ([] if self.own_turns else [pcm16]), None
        self._levels.append(level_db)
        level = self._band.level_db(pcm16)
        self._speech.append(level)
        floor = self._floor(self._speech)
        self._judge()
        if not self.own_turns and not (self.noisy and self._steady):
            self.open = False
            self._pre_roll.clear()
            return [pcm16], None
        if floor is None:  # own turns, first second: listen, and keep it for the first turn
            self._pre_roll.append(pcm16)
            self._recent.append(level)
            return [], None
        if len(self._speech) < EARLY_CHUNKS:
            floor += EARLY_DB
        opens_at = floor + OPEN_DB if self.noisy else max(floor, QUIET_FLOOR_DB) + QUIET_OPEN_DB
        if self.open:
            self._turn.append(level)
            # Speech goes on from chunk to chunk; one bang after the last word does not count.
            stays = sum(v > opens_at - HOLD_MARGIN_DB for v in self._turn[-3:]) >= 2
            self._hold = HOLD_CHUNKS if stays else self._hold - 1
            if self._hold > 0:
                return [pcm16], None
            self.open = False
            self._recent.clear()
            self._pre_roll.clear()
            return ([pcm16], "end") if self.own_turns else ([quieter(pcm16)], "end")
        self._recent.append(level)
        last = list(self._recent)
        if strict:
            over = opens_at + STRICT_DB - OPEN_DB
            if self.user_db is not None:  # once we know the user: not someone further away
                over = max(over, self.user_db - SPEAKER_DROP_DB)
            talking = sum(v > over for v in last) >= STRICT_NEED
        else:
            talking = sum(v > opens_at for v in last[-OPEN_OF:]) >= OPEN_NEED
        self._pre_roll.append(pcm16)
        if talking:
            self.open, self._hold = True, HOLD_CHUNKS
            self._turn = last[-OPEN_NEED:]
            out = list(self._pre_roll)
            self._pre_roll.clear()
            return out, "start"
        while len(self._pre_roll) > PRE_ROLL_CHUNKS:
            self._pre_roll.popleft()
        return ([] if self.own_turns else [quieter(pcm16)]), None
