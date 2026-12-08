import asyncio

import pytest
from amp.rig import option1_config_data

from stereo.amp.model import ZoneId
from stereo.clock import FakeClock
from stereo.config import validate_config
from stereo.ir.codec import Code, Denon15, DenonK, chunk, encode_press, press_with_gap
from stereo.ir.codes import CODES, MAIN_INPUTS, ZONE2_INPUTS, Cmd
from stereo.ir.fake import (
    FakeAmpConfig,
    FakeDenonAmp,
    FakeIrTransport,
    FakeZoneState,
    HeldKeyError,
)
from stereo.ir.transport import IrNotConnected, IrSendUnknown

MAIN, ZONE2 = ZoneId.MAIN, ZoneId.ZONE2
GAP = 0.3  # seconds between presses in amp-level tests, above the 150 ms default minimum


class Presser:
    """Feeds presses to an amp at increasing times, GAP apart."""

    def __init__(self, amp: FakeDenonAmp, t: float = 0.0) -> None:
        self.amp = amp
        self.t = t

    def __call__(self, cmd: Cmd | Code, *, after: float = GAP) -> None:
        self.t += after
        self.amp.press(CODES[cmd] if isinstance(cmd, Cmd) else cmd, self.t)

    def last_outcome(self) -> str:
        return self.amp.received[-1].outcome


def amp_with(
    main: FakeZoneState | None = None, zone2: FakeZoneState | None = None, **cfg: object
) -> FakeDenonAmp:
    zones = {MAIN: main or FakeZoneState(), ZONE2: zone2 or FakeZoneState()}
    return FakeDenonAmp(FakeAmpConfig(**cfg), zones)  # type: ignore[arg-type]


def on(level: int = -80, input: str = "cd") -> FakeZoneState:
    return FakeZoneState(on=True, input=input, level=level)


# --- FakeDenonAmp ---------------------------------------------------------------------------


def test_defaults_follow_common_toml() -> None:
    cfg = FakeAmpConfig()
    assert cfg.settle_s == 7.0
    assert cfg.floor_db == {MAIN: -80.5, ZONE2: -70.0}
    assert cfg.step == {MAIN: 1, ZONE2: 2}
    amp = FakeDenonAmp(cfg)
    assert amp.standby
    assert set(amp.zones) == {MAIN, ZONE2}


def test_from_amp_config() -> None:
    amp_cfg = validate_config(option1_config_data(), "option1").amp
    cfg = FakeAmpConfig.from_amp_config(amp_cfg, presets_work=False, min_press_gap_ms=250)
    assert cfg.settle_s == amp_cfg.settle_s
    assert cfg.floor_db == {MAIN: -80.5, ZONE2: -70.0}
    assert cfg.top_db == {MAIN: 18.0, ZONE2: 18.0}
    assert cfg.step == {MAIN: 1, ZONE2: 2}
    assert not cfg.presets_work
    assert cfg.min_press_gap_ms == 250


def test_zone_on_from_standby_wakes_with_settle() -> None:
    amp = amp_with(settle_s=5.0)
    press = Presser(amp)
    press(Cmd.MAIN_ON)
    assert amp.zones[MAIN].on
    assert not amp.zones[ZONE2].on
    assert amp.ready_at == pytest.approx(press.t + 5.0)


def test_codes_ignored_during_settle() -> None:
    amp = amp_with(main=FakeZoneState(level=-80), settle_s=5.0)
    press = Presser(amp)
    press(Cmd.MAIN_ON)
    press(Cmd.MAIN_VOL_UP)
    press(Cmd.ZONE2_ON)
    press(Cmd.MAIN_OFF)
    assert [r.outcome for r in amp.received[1:]] == ["ignored_settle"] * 3
    assert amp.zones[MAIN].on
    assert amp.zones[MAIN].level == -80
    press(Cmd.MAIN_VOL_UP, after=5.0)
    assert press.last_outcome() == "applied"
    assert amp.zones[MAIN].level == -79


def test_second_zone_on_has_no_settle() -> None:
    amp = amp_with(main=on())
    press = Presser(amp)
    press(Cmd.ZONE2_ON)
    press(Cmd.ZONE2_VOL_UP)
    assert amp.zones[ZONE2].on
    assert press.last_outcome() == "applied"


def test_zone_on_when_already_on_is_a_no_op() -> None:
    amp = amp_with(main=on())
    press = Presser(amp)
    press(Cmd.MAIN_ON)
    assert amp.ready_at == float("-inf")


def test_last_zone_off_is_standby() -> None:
    amp = amp_with(main=on(), zone2=on())
    press = Presser(amp)
    press(Cmd.MAIN_OFF)
    assert not amp.standby
    press(Cmd.ZONE2_OFF)
    assert amp.standby
    press(Cmd.ZONE2_ON)
    assert amp.ready_at == pytest.approx(press.t + 7.0)


def test_power_on_wakes_main_and_power_off_turns_everything_off() -> None:
    amp = amp_with(settle_s=2.0)
    press = Presser(amp)
    press(Cmd.POWER_ON)
    assert amp.zones[MAIN].on
    assert not amp.zones[ZONE2].on
    assert amp.ready_at == pytest.approx(press.t + 2.0)
    press(Cmd.ZONE2_ON, after=2.0)
    ready_at = amp.ready_at
    press(Cmd.POWER_ON)
    assert amp.ready_at == ready_at  # already on: no new settle
    press(Cmd.POWER_OFF)
    assert amp.standby


def test_volume_clamps_at_top() -> None:
    amp = amp_with(main=on(level=35), top_db={MAIN: 18.0, ZONE2: 18.0})
    press = Presser(amp)
    press(Cmd.MAIN_VOL_UP)
    press(Cmd.MAIN_VOL_UP)
    assert amp.zones[MAIN].level == 36


def test_stepping_below_the_bottom_lands_on_floor() -> None:
    amp = amp_with(main=on(level=-160), zone2=on(level=-138))
    press = Presser(amp)
    press(Cmd.MAIN_VOL_DOWN)
    press(Cmd.MAIN_VOL_DOWN)
    assert amp.zones[MAIN].level == -161  # -80.5 dB, "---"
    press(Cmd.MAIN_VOL_UP)
    assert amp.zones[MAIN].level == -160
    press(Cmd.ZONE2_VOL_DOWN)
    press(Cmd.ZONE2_VOL_DOWN)
    assert amp.zones[ZONE2].level == -140  # -70 dB


def test_zone_steps() -> None:
    amp = amp_with(main=on(level=-80), zone2=on(level=-80))
    press = Presser(amp)
    press(Cmd.MAIN_VOL_UP)
    press(Cmd.ZONE2_VOL_UP)
    assert amp.zones[MAIN].level == -79
    assert amp.zones[ZONE2].level == -78


def test_presets_when_they_work() -> None:
    amp = amp_with(main=on(level=-20), zone2=on(level=-100))
    press = Presser(amp)
    press(Cmd.MAIN_PRESET_M40)
    press(Cmd.ZONE2_PRESET_M20)
    assert amp.zones[MAIN].level == -80
    assert amp.zones[ZONE2].level == -40


def test_presets_ignored_when_they_dont_work() -> None:
    amp = amp_with(main=on(level=-20), presets_work=False)
    press = Presser(amp)
    press(Cmd.MAIN_PRESET_M40)
    assert press.last_outcome() == "ignored_preset"
    assert amp.zones[MAIN].level == -20


def test_inputs() -> None:
    amp = amp_with(main=on(input="cd"), zone2=on(input="tv"))
    press = Presser(amp)
    press(MAIN_INPUTS["phono"])
    press(ZONE2_INPUTS["cd"])
    assert amp.zones[MAIN].input == "phono"
    assert amp.zones[ZONE2].input == "cd"


def test_mute_toggles_main() -> None:
    amp = amp_with(main=on())
    press = Presser(amp)
    press(Cmd.MUTE_TOGGLE)
    assert amp.zones[MAIN].muted
    press(Cmd.MUTE_TOGGLE)
    assert not amp.zones[MAIN].muted


@pytest.mark.parametrize(
    ("cmd", "outcome"),
    [
        (Cmd.ZONE2_VOL_UP, "ignored_off"),
        (Cmd.ZONE2_PRESET_M40, "ignored_off"),
        (ZONE2_INPUTS["phono"], "ignored_off"),
        (Cmd.ZONE2_OFF, "applied"),
    ],
)
def test_codes_for_an_off_zone_are_ignored(cmd: Cmd | Code, outcome: str) -> None:
    amp = amp_with(main=on(), zone2=FakeZoneState(input="cd", level=-100))
    press = Presser(amp)
    press(cmd)
    assert amp.zones[ZONE2] == FakeZoneState(input="cd", level=-100)
    assert press.last_outcome() == outcome


def test_unknown_codes_recorded() -> None:
    amp = amp_with(main=on())
    press = Presser(amp)
    press(Denon15(2, 106))
    press(DenonK(4, 1, 292))
    assert [r.outcome for r in amp.received] == ["unknown", "unknown"]
    assert [r.code for r in amp.received] == [Denon15(2, 106), DenonK(4, 1, 292)]


def test_held_key() -> None:
    amp = amp_with(main=on(), min_press_gap_ms=200)
    amp.press(CODES[Cmd.MAIN_VOL_UP], 1.0, duration=0.2)
    with pytest.raises(HeldKeyError, match=r"199\.0 ms"):
        amp.press(CODES[Cmd.MAIN_VOL_UP], 1.399)


def test_gap_exactly_at_minimum_is_fine() -> None:
    amp = amp_with(main=on(level=-80), min_press_gap_ms=200)
    amp.press(CODES[Cmd.MAIN_VOL_UP], 1.0, duration=0.2)
    amp.press(CODES[Cmd.MAIN_VOL_UP], 1.4)
    assert amp.zones[MAIN].level == -78


# --- FakeIrTransport ------------------------------------------------------------------------


@pytest.fixture
def clock() -> FakeClock:
    return FakeClock()


async def started(amp: FakeDenonAmp, clock: FakeClock, **kwargs: object) -> FakeIrTransport:
    transport = FakeIrTransport(amp, clock, **kwargs)  # type: ignore[arg-type]
    await transport.start()
    return transport


def airtime(timings: list[int]) -> float:
    return sum(abs(t) for t in timings) / 1e6


async def test_send_plays_presses_at_their_times(clock: FakeClock) -> None:
    amp = amp_with(main=on(level=-80))
    transport = await started(amp, clock)
    timings = chunk(CODES[Cmd.MAIN_VOL_UP], 3, 300)
    await clock.advance(10.0)
    await clock.run(transport.send(timings, 38_000))
    assert amp.zones[MAIN].level == -77
    assert clock.monotonic() == pytest.approx(10.0 + airtime(timings))
    period = airtime(press_with_gap(CODES[Cmd.MAIN_VOL_UP], 300))
    assert [r.t for r in amp.received] == pytest.approx([10.0, 10.0 + period, 10.0 + 2 * period])
    (record,) = transport.sends
    assert record.t == 10.0
    assert record.codes == (CODES[Cmd.MAIN_VOL_UP],) * 3
    assert record.delivered == 3
    assert record.error is None
    assert record.carrier_hz == 38_000


async def test_presses_arrive_progressively(clock: FakeClock) -> None:
    amp = amp_with(main=on(level=-80))
    transport = await started(amp, clock)
    send = asyncio.ensure_future(transport.send(chunk(CODES[Cmd.MAIN_VOL_UP], 2, 300), 38_000))
    await clock.advance(0.3)
    assert amp.zones[MAIN].level == -79
    await clock.run(send)
    assert amp.zones[MAIN].level == -78


async def test_back_to_back_chunks_keep_the_gap(clock: FakeClock) -> None:
    amp = amp_with(main=on(level=-100), min_press_gap_ms=300)
    transport = await started(amp, clock)
    for _ in range(3):
        await clock.run(transport.send(chunk(CODES[Cmd.MAIN_VOL_UP], 4, 300), 38_000))
    assert amp.zones[MAIN].level == -88


async def test_too_small_gap_is_a_held_key(clock: FakeClock) -> None:
    amp = amp_with(main=on(), min_press_gap_ms=300)
    transport = await started(amp, clock)
    with pytest.raises(HeldKeyError):
        await clock.run(transport.send(chunk(CODES[Cmd.MAIN_VOL_UP], 2, 100), 38_000))


async def test_send_when_disconnected(clock: FakeClock) -> None:
    transport = FakeIrTransport(amp_with(main=on()), clock)
    with pytest.raises(IrNotConnected):
        await transport.send(encode_press(CODES[Cmd.MAIN_VOL_UP]), 38_000)
    assert transport.sends == []


async def test_fail_not_connected_sends_nothing(clock: FakeClock) -> None:
    amp = amp_with(main=on(level=-80))
    transport = await started(amp, clock)
    transport.fail_next("not_connected")
    with pytest.raises(IrNotConnected):
        await transport.send(encode_press(CODES[Cmd.MAIN_VOL_UP]), 38_000)
    assert amp.received == []
    assert transport.connected
    await clock.run(transport.send(encode_press(CODES[Cmd.MAIN_VOL_UP]), 38_000))
    assert amp.zones[MAIN].level == -79


async def test_fail_unknown_delivers_some_presses(clock: FakeClock) -> None:
    amp = amp_with(main=on(level=-80))
    transport = await started(amp, clock)
    transport.fail_next("unknown", after_presses=2)
    timings = chunk(CODES[Cmd.MAIN_VOL_UP], 4, 300)
    with pytest.raises(IrSendUnknown, match="after 2 presses"):
        await clock.run(transport.send(timings, 38_000))
    assert amp.zones[MAIN].level == -78
    assert clock.monotonic() == pytest.approx(airtime(timings))
    assert transport.sends[0].delivered == 2
    assert transport.sends[0].error == "unknown"


async def test_failures_queue_in_order(clock: FakeClock) -> None:
    amp = amp_with(main=on(level=-80))
    transport = await started(amp, clock)
    transport.fail_next("unknown")
    transport.fail_next("not_connected")
    press = encode_press(CODES[Cmd.MAIN_VOL_UP])
    with pytest.raises(IrSendUnknown):
        await clock.run(transport.send(press, 38_000))
    with pytest.raises(IrNotConnected):
        await clock.run(transport.send(press, 38_000))
    await clock.run(transport.send(press, 38_000))
    assert amp.zones[MAIN].level == -79


async def test_carrier_mismatch_raises(clock: FakeClock) -> None:
    transport = await started(amp_with(main=on()), clock)
    with pytest.raises(ValueError, match="37000 Hz"):
        await transport.send(encode_press(CODES[Cmd.MAIN_VOL_UP]), 37_000)


async def test_invalid_send_keeps_the_queued_failure(clock: FakeClock) -> None:
    transport = await started(amp_with(main=on()), clock)
    transport.fail_next("not_connected")
    with pytest.raises(ValueError, match="Hz"):
        await transport.send(encode_press(CODES[Cmd.MAIN_VOL_UP]), 37_000)
    with pytest.raises(IrNotConnected):
        await transport.send(encode_press(CODES[Cmd.MAIN_VOL_UP]), 38_000)


async def test_send_without_a_press_raises(clock: FakeClock) -> None:
    transport = await started(amp_with(main=on()), clock)
    with pytest.raises(ValueError, match="no complete press"):
        await transport.send([], 38_000)


async def test_denonk_sends(clock: FakeClock) -> None:
    amp = amp_with(main=on())
    transport = await started(amp, clock)
    await clock.run(transport.send(chunk(DenonK(4, 1, 372), 2, 300), 37_000))
    assert [r.outcome for r in amp.received] == ["unknown", "unknown"]


async def test_connection_callbacks(clock: FakeClock) -> None:
    events: list[bool] = []
    transport = FakeIrTransport(amp_with(), clock, on_connection=events.append)
    assert not transport.connected
    await transport.start()
    transport.set_connected(True)
    transport.set_connected(False)
    transport.set_connected(True)
    await transport.stop()
    assert events == [True, False, True, False]


async def test_sends_are_serialized(clock: FakeClock) -> None:
    amp = amp_with(main=on(level=-80), min_press_gap_ms=300)
    transport = await started(amp, clock)
    timings = chunk(CODES[Cmd.MAIN_VOL_UP], 2, 300)
    both = asyncio.gather(transport.send(timings, 38_000), transport.send(timings, 38_000))
    await clock.run(both)
    assert amp.zones[MAIN].level == -76
    assert transport.sends[1].t == pytest.approx(airtime(timings))
