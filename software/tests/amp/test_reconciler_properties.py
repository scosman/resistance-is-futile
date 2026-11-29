"""Random sequences through the whole amp stack never break the volume invariants."""

import asyncio
from typing import Any

from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from stereo.amp.model import AmpState, LevelRange, ZoneDesired, ZoneId, ZoneState, db_to_level
from stereo.amp.reconciler import FixJob, NightlyJob, RepairJob
from stereo.config import SOFTWARE_ROOT, Config, load_config, read_config_data, validate_config
from stereo.ir.codes import DENON_TOP_DB
from stereo.ir.fake import FakeDenonAmp, FakeZoneState

from .rig import MAIN, ZONE2, Rig

CONFIG: Config = load_config(SOFTWARE_ROOT / "config" / "option1.toml")
_low_cap = read_config_data(SOFTWARE_ROOT / "config" / "option1.toml")
_low_cap["amp"]["zones"]["zone2"]["cap_db"] = -45.0
LOW_CAP_CONFIG: Config = validate_config(_low_cap, source="low cap")
"""Zone 2 capped below -40 dB: an anchor may then jump up to the cap at most, not to -40 dB."""
INPUT_NAMES = ["cd", "phono", "tv"]  # valid in both zones
TOP = db_to_level(DENON_TOP_DB)


def zone_level(cfg: Config, zone: ZoneId) -> st.SearchStrategy[int]:
    z = cfg.amp.zones[zone]
    step = z.step
    return st.integers(z.floor_level // step, z.cap_level // step).map(lambda n: n * step)


@st.composite
def zone_start(draw: st.DrawFn, cfg: Config, zone: ZoneId) -> tuple[FakeZoneState, ZoneState]:
    """The real zone, and a believed state consistent with it (possibly vaguer)."""
    step = cfg.amp.zones[zone].step
    floor = cfg.amp.zones[zone].floor_level
    real = FakeZoneState(
        on=draw(st.booleans()),
        input=draw(st.sampled_from(INPUT_NAMES)),
        level=draw(zone_level(cfg, zone)),
    )
    match draw(st.sampled_from(["exact", "narrow", "unknown"])):
        case "exact":
            level = LevelRange.at(real.level)
        case "narrow":
            below, above = draw(st.integers(0, 3)), draw(st.integers(0, 3))
            lo, hi = real.level - below * step, real.level + above * step
            level = LevelRange(max(floor, lo), min(TOP, hi))
        case _:
            level = LevelRange(floor, TOP)
    believed = ZoneState(
        on=real.on if draw(st.booleans()) else None,
        input=real.input if draw(st.booleans()) else None,
        level=level,
    )
    return real, believed


zones = st.sampled_from([MAIN, ZONE2])
ops = st.one_of(
    st.tuples(
        st.just("want"),
        zones,
        st.booleans(),
        st.sampled_from(INPUT_NAMES),
        st.integers(-200, 60),
        st.booleans(),
    ),
    st.tuples(st.just("job"), st.sampled_from(["fix", "repair", "nightly"]), zones),
    st.tuples(st.just("fail"), st.sampled_from(["unknown", "not_connected"]), st.integers(0, 4)),
    st.tuples(st.just("link"), st.booleans()),
    st.tuples(st.just("wait"), st.floats(0, 20)),
)


async def scenario(
    cfg: Config, starts: dict[ZoneId, tuple[FakeZoneState, ZoneState]], steps: list[Any]
) -> None:
    def believed(amp: FakeDenonAmp) -> AmpState:
        return AmpState({zone: b for zone, (_, b) in starts.items()})

    rig = Rig(cfg, zones={zone: r for zone, (r, _) in starts.items()}, believed=believed)
    await rig.start()
    playing: dict[ZoneId, bool] = dict.fromkeys(ZoneId, False)
    for zone, (real, _) in starts.items():
        rig.rec.set_desired(
            zone, ZoneDesired(real.on, real.input or "cd", real.level), playing=False
        )
    requested = 0
    try:
        for op in steps:
            match op:
                case ("want", zone, on, input, level, play):
                    playing[zone] = play and on
                    rig.rec.set_desired(zone, ZoneDesired(on, input, level), playing=playing[zone])
                case ("job", kind, zone):
                    job = {"fix": FixJob((zone,)), "repair": RepairJob(zone)}.get(
                        kind, NightlyJob((MAIN, ZONE2))
                    )
                    rig.rec.request(job)
                    requested += 1
                case ("fail", kind, after):
                    rig.transport.fail_next(kind, after)
                case ("link", up):
                    rig.transport.set_connected(up)
                case ("wait", seconds):
                    await rig.advance(seconds)
            await rig.advance(0.3)
        rig.transport.set_connected(True)
        await rig.settle(limit_s=86_400)
        assert len(rig.jobs) == requested
        # Playing zones only take a preset for a Fix (and then only as a drop) or when the
        # believed range was fully unknown (state lost: the normal anchor rule).
        fixes = any(op[:2] == ("job", "fix") for op in steps)
        known = [
            (before, after) for _, before, after, unknown in rig.playing_presets if not unknown
        ]
        assert fixes or known == []
        assert all(after <= before for before, after in known)
        for zone in ZoneId:
            check_quiescent(rig, zone, playing[zone])
    finally:
        await rig.stop()


def check_quiescent(rig: Rig, zone: ZoneId, playing: bool) -> None:
    d = rig.rec.desired(zone)
    assert d is not None
    believed, real = rig.believed(zone), rig.amp.zones[zone]
    caps = rig.driver.caps(zone)
    assert believed.on is d.on
    assert real.on is d.on
    if not d.on:
        return
    assert believed.input == real.input == d.input
    target = max(caps.floor, min(d.level, caps.cap))
    if believed.level.exact:
        assert 0 <= target - real.level < caps.step
    else:  # an inexact range is left alone (stepped from its top) only while playing
        assert playing
        assert 0 <= target - believed.level.hi < caps.step


type Start = tuple[FakeZoneState, ZoneState]
SETTINGS = settings(max_examples=300, deadline=None, suppress_health_check=[HealthCheck.too_slow])


@SETTINGS
@given(zone_start(CONFIG, MAIN), zone_start(CONFIG, ZONE2), st.lists(ops, max_size=20))
def test_random_sequences_keep_the_invariants(main: Start, zone2: Start, steps: list) -> None:
    asyncio.run(scenario(CONFIG, {MAIN: main, ZONE2: zone2}, steps))


@SETTINGS
@given(
    zone_start(LOW_CAP_CONFIG, MAIN), zone_start(LOW_CAP_CONFIG, ZONE2), st.lists(ops, max_size=20)
)
def test_random_sequences_keep_the_invariants_below_a_low_cap(
    main: Start, zone2: Start, steps: list
) -> None:
    asyncio.run(scenario(LOW_CAP_CONFIG, {MAIN: main, ZONE2: zone2}, steps))
