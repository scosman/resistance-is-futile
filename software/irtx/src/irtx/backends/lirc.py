"""LIRC backend: writes pulse/space buffers straight to /dev/lircN (no lircd)."""

from __future__ import annotations

import os
import re
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Self

from irtx.backends.lirc_device import (
    LIRC_CAN_SEND_PULSE,
    LIRC_CAN_SET_SEND_CARRIER,
    LIRC_CAN_SET_SEND_DUTY_CYCLE,
    LIRC_CAN_SET_TRANSMITTER_MASK,
    LIRC_MODE_PULSE,
    LircDevice,
    SysIO,
)
from irtx.model import (
    Capabilities,
    CheckStatus,
    Emitters,
    Health,
    HealthCheck,
    IrSequence,
    SendResult,
    TransmitterError,
    UnsupportedSequenceError,
)
from irtx.shaping import Chunk, transmit

STABLE_DEVICE_NAME = "lirc-mce"
EXPECTED_DRIVER = "mceusb"

# Kernel limits for one write (drivers/media/rc/lirc_dev.c): at most LIRCBUF_SIZE (1024) values,
# odd count, and at most IR_MAX_DURATION (500 ms) in total. Measured on the OVU4003 (mceusb,
# kernel 6.17, 2026-11-29): mceusb adds no limit of its own: 1023 timings and 499 ms accepted,
# 1025 and 501 ms EINVAL, a single 498 ms space accepted (so no max_space_us), and the write
# blocks for the air time plus 1-7 ms.
KERNEL_MAX_TIMINGS = 1023
KERNEL_MAX_SEND_DURATION_US = 500_000


@dataclass(frozen=True)
class LircSettings:
    device: str | None = None
    """Explicit device path; None = /dev/lirc-mce, else the first /dev/lircN that can send."""
    emitters: Emitters = Emitters.BOTH
    max_timings: int = KERNEL_MAX_TIMINGS
    max_send_duration_us: int | None = KERNEL_MAX_SEND_DURATION_US
    max_space_us: int | None = None
    carrier_range_hz: tuple[int, int] = (20_000, 100_000)


def _lirc_index(path: Path) -> int:
    return int(path.name.removeprefix("lirc"))


def resolve_device_path(configured: str | None, io: SysIO | None, dev_root: Path) -> str:
    if configured is not None:
        return configured
    stable = dev_root / STABLE_DEVICE_NAME
    if stable.exists():
        return str(stable)
    candidates = sorted(
        (p for p in dev_root.glob("lirc*") if re.fullmatch(r"lirc\d+", p.name)), key=_lirc_index
    )
    unopenable: list[Path] = []
    for candidate in candidates:
        try:
            with LircDevice(str(candidate), io) as device:
                if device.get_features() & LIRC_CAN_SEND_PULSE:
                    return str(candidate)
        except TransmitterError:
            unopenable.append(candidate)
    if unopenable:
        # Surface the real problem (usually permissions) instead of "no transmitter found".
        return str(unopenable[0])
    raise TransmitterError(
        f"no LIRC transmitter found: {stable} is missing and no {dev_root}/lircN can send"
    )


class LircTransmitter:
    def __init__(
        self,
        settings: LircSettings | None = None,
        io: SysIO | None = None,
        *,
        dev_root: Path = Path("/dev"),
        sysfs_root: Path = Path("/sys"),
        sleep: Callable[[float], None] = time.sleep,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.settings = settings if settings is not None else LircSettings()
        self._io = io
        self._dev_root = dev_root
        self._sysfs_root = sysfs_root
        self._sleep = sleep
        self._clock = clock
        self._device: LircDevice | None = None
        self._features = 0
        self._capabilities: Capabilities | None = None

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.close()

    def close(self) -> None:
        device, self._device, self._capabilities = self._device, None, None
        if device is not None:
            device.close()

    def capabilities(self) -> Capabilities:
        if self._capabilities is None:
            device = self._open()
            self._features = device.get_features()
            mask_settable = bool(self._features & LIRC_CAN_SET_TRANSMITTER_MASK)
            carrier_settable = bool(self._features & LIRC_CAN_SET_SEND_CARRIER)
            emitter_count = device.count_emitters() if mask_settable else 1
            if emitter_count < 1:
                # The driver accepted the all-bits probe instead of answering with its count:
                # assume one emitter and leave the mask alone.
                emitter_count, mask_settable = 1, False
            self._capabilities = Capabilities(
                max_timings=self.settings.max_timings,
                max_send_duration_us=self.settings.max_send_duration_us,
                max_space_us=self.settings.max_space_us,
                carrier_range_hz=self.settings.carrier_range_hz,
                supports_unmodulated=carrier_settable,
                supports_duty_cycle=bool(self._features & LIRC_CAN_SET_SEND_DUTY_CYCLE),
                emitter_count=emitter_count,
                emitter_selection=mask_settable,
                blocking_send=True,
            )
        return self._capabilities

    def send(self, sequence: IrSequence) -> SendResult:
        try:
            return self._send(sequence)
        except UnsupportedSequenceError:
            raise  # the caller's sequence, not the device: keep the handle
        except TransmitterError:
            # Drop the handle so the next send reopens (e.g. after the USB device re-enumerates).
            self.close()
            raise

    def _send(self, sequence: IrSequence) -> SendResult:
        caps = self.capabilities()
        device = self._open()
        if not self._features & LIRC_CAN_SEND_PULSE:
            raise TransmitterError(f"{device.path} cannot send pulse/space data")
        mask = self.emitter_mask(caps)
        device.set_send_mode(LIRC_MODE_PULSE)
        if caps.emitter_selection and device.set_transmitter_mask(mask) != 0:
            raise TransmitterError(f"{device.path} rejected transmitter mask {mask:#x}")

        modulation: tuple[int, int | None] | None = None

        def emit(chunk: Chunk) -> None:
            nonlocal modulation
            if (chunk.carrier_hz, chunk.duty_cycle) != modulation:
                if self._features & LIRC_CAN_SET_SEND_CARRIER:
                    device.set_send_carrier(chunk.carrier_hz)
                # No duty cycle = keep the driver's current setting; LIRC has no "reset" ioctl.
                if chunk.duty_cycle is not None:
                    device.set_send_duty_cycle(chunk.duty_cycle)
                modulation = (chunk.carrier_hz, chunk.duty_cycle)
            device.write_pulses(chunk.timings)

        return transmit(sequence, caps, emit, sleep=self._sleep, clock=self._clock)

    def emitter_mask(self, caps: Capabilities) -> int:
        available = (1 << caps.emitter_count) - 1
        if self.settings.emitters is Emitters.BOTH:
            return available
        if self.settings.emitters.value & ~available:
            raise TransmitterError(
                f"emitter {self.settings.emitters.label} selected but the device has "
                f"{caps.emitter_count} emitter(s)"
            )
        return int(self.settings.emitters.value)

    def health(self) -> Health:
        checks: list[HealthCheck] = []
        try:
            path = resolve_device_path(self.settings.device, self._io, self._dev_root)
        except TransmitterError as error:
            return Health((HealthCheck("device", CheckStatus.FAIL, str(error)),))
        if not os.path.exists(path):
            return Health((HealthCheck("device", CheckStatus.FAIL, f"{path} does not exist"),))
        real = os.path.realpath(path)
        shown = f"{path} -> {real}" if real != os.path.abspath(path) else path
        checks.append(HealthCheck("device", CheckStatus.OK, shown))
        checks.append(self._driver_check(Path(real).name))
        if not os.access(path, os.R_OK | os.W_OK):
            checks.append(
                HealthCheck(
                    "permissions",
                    CheckStatus.FAIL,
                    f"no read/write access to {real} (see deploy/host udev rule MODE)",
                )
            )
            return Health(tuple(checks))
        checks.append(HealthCheck("permissions", CheckStatus.OK, "read/write"))
        try:
            caps = self.capabilities()
        except TransmitterError as error:
            checks.append(HealthCheck("open", CheckStatus.FAIL, str(error)))
            return Health(tuple(checks))
        checks.extend(self._feature_checks(caps))
        return Health(tuple(checks))

    def _driver_check(self, lirc_name: str) -> HealthCheck:
        driver_link = (
            self._sysfs_root / "class" / "lirc" / lirc_name / "device" / "device" / "driver"
        )
        bound = Path(os.path.realpath(driver_link)).name if driver_link.exists() else None
        loaded = (self._sysfs_root / "module" / EXPECTED_DRIVER).exists()
        if bound == EXPECTED_DRIVER or (bound is None and loaded):
            detail = (
                f"{EXPECTED_DRIVER} bound to {lirc_name}" if bound else f"{EXPECTED_DRIVER} loaded"
            )
            return HealthCheck("driver", CheckStatus.OK, detail)
        if bound is not None:
            return HealthCheck("driver", CheckStatus.WARN, f"{lirc_name} uses driver {bound}")
        return HealthCheck("driver", CheckStatus.WARN, f"{EXPECTED_DRIVER} module not loaded")

    def _feature_checks(self, caps: Capabilities) -> list[HealthCheck]:
        def settable(flag: int) -> bool:
            return bool(self._features & flag)

        send_ok = settable(LIRC_CAN_SEND_PULSE)
        checks = [
            HealthCheck(
                "send mode",
                CheckStatus.OK if send_ok else CheckStatus.FAIL,
                "pulse" if send_ok else "device cannot send pulse/space data",
            ),
            HealthCheck(
                "carrier",
                CheckStatus.OK if settable(LIRC_CAN_SET_SEND_CARRIER) else CheckStatus.WARN,
                "settable (0 = unmodulated)"
                if settable(LIRC_CAN_SET_SEND_CARRIER)
                else "fixed by the driver",
            ),
            HealthCheck(
                "duty cycle",
                CheckStatus.OK,
                "settable" if settable(LIRC_CAN_SET_SEND_DUTY_CYCLE) else "driver default",
            ),
        ]
        try:
            mask = self.emitter_mask(caps)
        except TransmitterError as error:
            checks.append(HealthCheck("emitters", CheckStatus.FAIL, str(error)))
        else:
            selection = "selectable" if caps.emitter_selection else "fixed"
            checks.append(
                HealthCheck(
                    "emitters",
                    CheckStatus.OK,
                    f"{caps.emitter_count} ({selection}); using "
                    f"{self.settings.emitters.label} (mask {mask:#x})",
                )
            )
        return checks

    def _open(self) -> LircDevice:
        if self._device is None:
            path = resolve_device_path(self.settings.device, self._io, self._dev_root)
            device = LircDevice(path, self._io)
            device.open()
            self._device = device
        return self._device
