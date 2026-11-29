import errno
import os
from dataclasses import dataclass
from pathlib import Path

import pytest

from irtx.backends import lirc_device as ld
from irtx.backends.lirc import LircSettings, LircTransmitter, resolve_device_path
from irtx.model import (
    CheckStatus,
    Emitters,
    IrSequence,
    TransmitterError,
    UnsupportedSequenceError,
)
from tests.fakes import FakeLircKernel, FakeLircNode, Write, frame, make_dev_tree, make_sysfs

UP = frame(500, 400, 500)


@dataclass
class Rig:
    kernel: FakeLircKernel
    node: FakeLircNode
    dev: Path
    sysfs: Path
    sleeps: list[float]

    def transmitter(self, **settings: object) -> LircTransmitter:
        return LircTransmitter(
            LircSettings(**settings),  # type: ignore[arg-type]
            self.kernel,
            dev_root=self.dev,
            sysfs_root=self.sysfs,
            sleep=self.sleeps.append,
        )


@pytest.fixture
def rig(tmp_path: Path) -> Rig:
    dev = make_dev_tree(tmp_path / "dev", "lirc0", stable="lirc0")
    sysfs = make_sysfs(tmp_path / "sys", module_loaded=True, bound={"lirc0": "mceusb"})
    kernel = FakeLircKernel()
    node = kernel.add(dev / "lirc0")
    return Rig(kernel, node, dev, sysfs, [])


class TestSend:
    def test_sets_mode_mask_carrier_then_writes(self, rig: Rig) -> None:
        with rig.transmitter() as tx:
            result = tx.send(IrSequence.single(UP, repeat=2, gap_ms=1))
        assert rig.node.writes == [
            Write(38_000, None, 0b11, ld.LIRC_MODE_PULSE, (500, 400, 500, 1000, 500, 400, 500))
        ]
        assert [name for name, _ in rig.node.calls] == [
            "get_features",
            "set_transmitter_mask",  # emitter count probe
            "set_send_mode",
            "set_transmitter_mask",
            "set_send_carrier",
        ]
        assert result.chunks == 1
        assert rig.kernel.closed

    def test_carrier_is_set_only_when_it_changes(self, rig: Rig) -> None:
        other = frame(500, carrier_hz=0)
        tx = rig.transmitter(max_space_us=500)
        tx.send(IrSequence((UP, UP, other, UP), gap_ms=1))
        carriers = [value for name, value in rig.node.calls if name == "set_send_carrier"]
        assert carriers == [38_000, 0, 38_000]
        assert len(rig.node.writes) == 4
        assert rig.sleeps == [0.001, 0.001, 0.001]

    def test_duty_cycle_is_set_when_given(self, rig: Rig) -> None:
        rig.node.features |= ld.LIRC_CAN_SET_SEND_DUTY_CYCLE
        rig.transmitter().send(IrSequence.single(frame(500, duty_cycle=40)))
        assert rig.node.writes[0].duty_cycle == 40

    def test_splits_long_sequences_within_kernel_limits(self, rig: Rig) -> None:
        press = frame(*([500] * 95))  # 47.5 ms, like a Denon frame
        rig.transmitter().send(IrSequence.single(press, repeat=20, gap_ms=60))
        assert len(rig.node.writes) > 1
        assert all(sum(w.timings) <= 500_000 for w in rig.node.writes)
        assert sum(len(w.timings) + 1 for w in rig.node.writes) == 20 * 96

    @pytest.mark.parametrize(
        ("emitters", "mask"), [(Emitters.ONE, 1), (Emitters.TWO, 2), (Emitters.BOTH, 3)]
    )
    def test_emitter_selection(self, rig: Rig, emitters: Emitters, mask: int) -> None:
        rig.transmitter(emitters=emitters).send(IrSequence.single(UP))
        assert rig.node.writes[0].mask == mask

    def test_both_means_all_available_emitters(self, rig: Rig) -> None:
        rig.node.emitters = 1
        rig.transmitter().send(IrSequence.single(UP))
        assert rig.node.writes[0].mask == 1

    def test_emitter_beyond_device_count_raises(self, rig: Rig) -> None:
        rig.node.emitters = 1
        with pytest.raises(TransmitterError, match="emitter 2 selected"):
            rig.transmitter(emitters=Emitters.TWO).send(IrSequence.single(UP))
        assert rig.node.writes == []

    def test_device_without_mask_support_skips_the_mask(self, rig: Rig) -> None:
        rig.node.features &= ~ld.LIRC_CAN_SET_TRANSMITTER_MASK
        tx = rig.transmitter(emitters=Emitters.ONE)
        tx.send(IrSequence.single(UP))
        assert rig.node.writes[0].mask is None
        assert tx.capabilities().emitter_count == 1

    def test_rejected_mask_raises(self, rig: Rig) -> None:
        tx = rig.transmitter()
        tx.capabilities()
        rig.node.emitters = 1  # device changed under us: mask 0b11 now rejected
        with pytest.raises(TransmitterError, match="rejected transmitter mask"):
            tx.send(IrSequence.single(UP))

    def test_driver_accepting_the_probe_mask_means_one_fixed_emitter(self, rig: Rig) -> None:
        rig.node.emitters = 40  # all-bits probe is accepted (returns 0) instead of rejected
        tx = rig.transmitter()
        caps = tx.capabilities()
        assert (caps.emitter_count, caps.emitter_selection) == (1, False)
        tx.send(IrSequence.single(UP))
        assert rig.node.writes[0].mask == 0xFFFFFFFF  # left as the probe set it, never 0

    def test_unsupported_sequence_keeps_the_device_open(self, rig: Rig) -> None:
        tx = rig.transmitter()
        with pytest.raises(UnsupportedSequenceError):
            tx.send(IrSequence.single(frame(500, carrier_hz=1)))
        assert rig.kernel.closed == []
        tx.send(IrSequence.single(UP))
        assert [name for name, _ in rig.node.calls].count("get_features") == 1

    def test_fixed_carrier_device_does_not_set_carrier(self, rig: Rig) -> None:
        rig.node.features &= ~ld.LIRC_CAN_SET_SEND_CARRIER
        tx = rig.transmitter()
        tx.send(IrSequence.single(UP))
        assert rig.node.writes[0].carrier_hz is None
        assert not tx.capabilities().supports_unmodulated

    def test_device_that_cannot_send_raises(self, rig: Rig) -> None:
        rig.node.features = 0
        with pytest.raises(TransmitterError, match="cannot send"):
            rig.transmitter().send(IrSequence.single(UP))

    def test_write_error_closes_and_next_send_reopens(self, rig: Rig) -> None:
        tx = rig.transmitter()
        rig.node.fail["write"] = OSError(errno.ENODEV, "No such device")
        with pytest.raises(TransmitterError, match="ENODEV"):
            tx.send(IrSequence.single(UP))
        assert rig.kernel.closed == [10]
        del rig.node.fail["write"]
        tx.send(IrSequence.single(UP))
        assert len(rig.node.writes) == 1


class TestCapabilities:
    def test_from_features_and_settings(self, rig: Rig) -> None:
        tx = rig.transmitter(
            max_timings=511, max_space_us=60_000, carrier_range_hz=(30_000, 40_000)
        )
        caps = tx.capabilities()
        assert caps.max_timings == 511
        assert caps.max_send_duration_us == 500_000
        assert caps.max_space_us == 60_000
        assert caps.carrier_range_hz == (30_000, 40_000)
        assert caps.supports_unmodulated
        assert not caps.supports_duty_cycle
        assert (caps.emitter_count, caps.emitter_selection, caps.blocking_send) == (2, True, True)
        assert tx.capabilities() is caps  # cached

    def test_default_settings(self) -> None:
        settings = LircSettings()
        assert (settings.device, settings.emitters) == (None, Emitters.BOTH)
        assert (settings.max_timings, settings.max_send_duration_us) == (1023, 500_000)


class TestResolveDevice:
    def test_explicit_path_is_used_as_is(self, rig: Rig) -> None:
        assert resolve_device_path("/dev/custom", rig.kernel, rig.dev) == "/dev/custom"

    def test_prefers_the_stable_symlink(self, rig: Rig) -> None:
        assert resolve_device_path(None, rig.kernel, rig.dev) == str(rig.dev / "lirc-mce")

    def test_falls_back_to_first_lirc_that_can_send(self, tmp_path: Path) -> None:
        dev = make_dev_tree(tmp_path, "lirc0", "lirc2", "lirc10", "lircd", "lirc1")
        kernel = FakeLircKernel()
        kernel.add(dev / "lirc0", FakeLircNode(features=0))  # receive-only
        kernel.add(dev / "lirc2")
        kernel.add(dev / "lirc10")
        # lirc1 has no node: opening it fails and it is skipped
        assert resolve_device_path(None, kernel, dev) == str(dev / "lirc2")

    def test_unopenable_device_is_returned_so_its_error_surfaces(self, tmp_path: Path) -> None:
        dev = make_dev_tree(tmp_path, "lirc0", "lirc1")
        kernel = FakeLircKernel()
        kernel.add(dev / "lirc0", FakeLircNode(features=0))  # receive-only
        denied = kernel.add(dev / "lirc1")
        denied.fail["open"] = PermissionError(errno.EACCES, "Permission denied")
        assert resolve_device_path(None, kernel, dev) == str(dev / "lirc1")
        with pytest.raises(TransmitterError, match="EACCES"):
            LircTransmitter(LircSettings(), kernel, dev_root=dev).send(IrSequence.single(UP))

    def test_no_device_raises(self, tmp_path: Path) -> None:
        with pytest.raises(TransmitterError, match="no LIRC transmitter found"):
            resolve_device_path(None, FakeLircKernel(), tmp_path)


def statuses(tx: LircTransmitter) -> dict[str, tuple[CheckStatus, str]]:
    return {c.name: (c.status, c.detail) for c in tx.health().checks}


class TestHealth:
    def test_all_ok_on_mceusb(self, rig: Rig) -> None:
        tx = rig.transmitter()
        result = statuses(tx)
        assert tx.health().ok
        assert result["device"] == (
            CheckStatus.OK,
            f"{rig.dev / 'lirc-mce'} -> {os.path.realpath(rig.dev / 'lirc0')}",
        )
        assert result["driver"] == (CheckStatus.OK, "mceusb bound to lirc0")
        assert result["permissions"][0] is CheckStatus.OK
        assert result["send mode"] == (CheckStatus.OK, "pulse")
        assert result["carrier"][0] is CheckStatus.OK
        assert result["duty cycle"] == (CheckStatus.OK, "driver default")
        assert result["emitters"] == (CheckStatus.OK, "2 (selectable); using both (mask 0x3)")

    def test_plain_path_and_module_only(self, tmp_path: Path) -> None:
        dev = make_dev_tree(tmp_path / "dev", "lirc0")
        kernel = FakeLircKernel()
        kernel.add(dev / "lirc0")
        sysfs = make_sysfs(tmp_path / "sys", module_loaded=True)
        tx = LircTransmitter(LircSettings(), kernel, dev_root=dev, sysfs_root=sysfs)
        result = statuses(tx)
        assert result["device"] == (CheckStatus.OK, str(dev / "lirc0"))
        assert result["driver"] == (CheckStatus.OK, "mceusb loaded")

    def test_other_driver_warns(self, tmp_path: Path, rig: Rig) -> None:
        rig.sysfs = make_sysfs(tmp_path / "sys2", module_loaded=False, bound={"lirc0": "other"})
        assert statuses(rig.transmitter())["driver"] == (
            CheckStatus.WARN,
            "lirc0 uses driver other",
        )

    def test_module_missing_warns(self, tmp_path: Path, rig: Rig) -> None:
        rig.sysfs = make_sysfs(tmp_path / "sys2", module_loaded=False)
        tx = rig.transmitter()
        assert statuses(tx)["driver"] == (CheckStatus.WARN, "mceusb module not loaded")
        assert tx.health().ok

    def test_missing_device_fails(self, rig: Rig) -> None:
        checks = rig.transmitter(device=str(rig.dev / "lirc7")).health().checks
        assert [(c.name, c.status) for c in checks] == [("device", CheckStatus.FAIL)]
        assert "does not exist" in checks[0].detail

    def test_no_device_found_fails(self, tmp_path: Path) -> None:
        tx = LircTransmitter(LircSettings(), FakeLircKernel(), dev_root=tmp_path)
        health = tx.health()
        assert not health.ok
        assert "no LIRC transmitter found" in health.checks[0].detail

    def test_permission_denied_fails(self, rig: Rig, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(os, "access", lambda path, mode: False)
        result = statuses(rig.transmitter())
        assert result["permissions"][0] is CheckStatus.FAIL
        assert "udev rule MODE" in result["permissions"][1]
        assert "send mode" not in result

    def test_scanned_device_without_permission_fails_permissions(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        dev = make_dev_tree(tmp_path / "dev", "lirc0")
        kernel = FakeLircKernel()
        kernel.add(dev / "lirc0").fail["open"] = PermissionError(errno.EACCES, "Permission denied")
        monkeypatch.setattr(os, "access", lambda path, mode: False)
        tx = LircTransmitter(LircSettings(), kernel, dev_root=dev, sysfs_root=tmp_path / "sys")
        result = statuses(tx)
        assert result["device"] == (CheckStatus.OK, str(dev / "lirc0"))
        assert result["permissions"][0] is CheckStatus.FAIL

    def test_open_failure_fails(self, rig: Rig) -> None:
        rig.node.fail["open"] = OSError(errno.EBUSY, "Device or resource busy")
        result = statuses(rig.transmitter())
        assert result["open"][0] is CheckStatus.FAIL
        assert "EBUSY" in result["open"][1]

    def test_limited_device(self, rig: Rig) -> None:
        rig.node.features = ld.LIRC_CAN_SET_SEND_DUTY_CYCLE
        tx = rig.transmitter()
        result = statuses(tx)
        assert result["send mode"][0] is CheckStatus.FAIL
        assert result["carrier"] == (CheckStatus.WARN, "fixed by the driver")
        assert result["duty cycle"] == (CheckStatus.OK, "settable")
        assert result["emitters"] == (CheckStatus.OK, "1 (fixed); using both (mask 0x1)")
        assert not tx.health().ok

    def test_configured_emitter_missing_fails(self, rig: Rig) -> None:
        rig.node.emitters = 1
        result = statuses(rig.transmitter(emitters=Emitters.TWO))
        assert result["emitters"][0] is CheckStatus.FAIL
