#!/usr/bin/env python3
"""Generate ESPHome `transmit_raw` timings for Denon AVR IR codes.

Denon 15-bit ("Sharp format", hifi-remote "Denon", written dev-OBC, e.g. 02-225):
  {38k,264}<1,-3|1,-7>(D:5,F:8,0:2,1,-165,D:5,~F:8,3:2,1,-165)
  One press = N, I, N frames, as the real Denon remote sends it (checked
  against the Pronto captures in esphome/stereo-ir.yaml).
Denon-K (Kaseikyo 48-bit, written D.S.F, e.g. 4.1.292):
  {37k,432}<1,-1|1,-3>(8,-4,84:8,50:8,0:4,D:4,S:4,F:12,check:8,1,-173)
  One press = one frame. check = byte2 ^ byte3 ^ byte4.

See stereo_v2/software/specs/projects/ir_poc/research/architecture-unknowns/
denon-ir-codes/protocol-encoding.md. Stdlib only.

Usage: python3 gen_denon_ir.py > buttons.yaml   (prints the bench-test
`button:` entries pasted into esphome/stereo-ir.yaml)
"""
U, K = 264, 432


def bits_lsb(v, n):
    return [(v >> i) & 1 for i in range(n)]


def denon_frame(d, f, x):
    """One 15-bit frame. x = 0 (normal) or 3 (inverted frame, pass ~F)."""
    t = []
    for b in bits_lsb(d, 5) + bits_lsb(f, 8) + bits_lsb(x, 2):
        t += [U, -(7 if b else 3) * U]
    return t + [U, -165 * U]  # stop mark + 43.56 ms lead-out


def denon_press(d, f):
    """N, I, N: one press as the OEM remote sends it (96 durations)."""
    return denon_frame(d, f, 0) + denon_frame(d, ~f & 0xFF, 3) + denon_frame(d, f, 0)


def denon_k_bytes(dev, sub, func):
    by = [0x54, 0x32, dev << 4, ((func & 0xF) << 4) | sub, (func >> 4) & 0xFF]
    return by + [by[2] ^ by[3] ^ by[4]]


def denon_k(dev, sub, func):
    """One Kaseikyo frame (100 durations, 37 kHz)."""
    t = [8 * K, -4 * K]
    for b in denon_k_bytes(dev, sub, func):
        for bit in bits_lsb(b, 8):
            t += [K, -(3 if bit else 1) * K]
    return t + [K, -173 * K]  # stop mark + 74.7 ms lead-out


# (button name, protocol, code)
BUTTONS = [
    # ("Test Master Preset 1 (0 dB) 12-131", "denon", (12, 131)),  (trimmed: S2 RAM; re-enable if needed)
    ("Test Master Preset 2 (-20 dB) 12-133", "denon", (12, 133)),
    ("Test Master Preset 3 (-40 dB) 12-134", "denon", (12, 134)),
    # ("Test Zone 2 Preset 1 (0 dB) 12-135", "denon", (12, 135)),  (trimmed: S2 RAM; re-enable if needed)
    ("Test Zone 2 Preset 2 (-20 dB) 12-136", "denon", (12, 136)),
    ("Test Zone 2 Preset 3 (-40 dB) 12-137", "denon", (12, 137)),
    ("Test Zone 2 Vol Up 12-141", "denon", (12, 141)),
    ("Test Zone 2 Vol Down 12-142", "denon", (12, 142)),
    ("Test Master Vol Up x1 02-241", "denon", (2, 241)),
    ("Test Master Vol Down x1 02-242", "denon", (2, 242)),
    ("Test Main Zone On 02-121", "denon", (2, 121)),
    ("Test Main Zone Off 02-122", "denon", (2, 122)),
    # ("Test Input CD 02-196", "denon", (2, 196)),  (trimmed: S2 RAM; re-enable if needed)
    # ("Test Zone 2 Source CD 12-144", "denon", (12, 144)),  (trimmed: S2 RAM; re-enable if needed)
    # ("Test K Master Preset 1 (0 dB) 4.1.372", "denon_k", (4, 1, 372)),  (trimmed: S2 RAM; re-enable if needed)
    # ("Test K Master Preset 2 (-20 dB) 4.1.373", "denon_k", (4, 1, 373)),  (trimmed: S2 RAM; re-enable if needed)
    # ("Test K Master Preset 3 (-40 dB) 4.1.374", "denon_k", (4, 1, 374)),  (trimmed: S2 RAM; re-enable if needed)
    # ("Test K Quick Select 1 4.1.292", "denon_k", (4, 1, 292)),  (trimmed: S2 RAM; re-enable if needed)
    # ("Test K Quick Select 2 4.1.293", "denon_k", (4, 1, 293)),  (trimmed: S2 RAM; re-enable if needed)
    # ("Test K Quick Select 3 4.1.294", "denon_k", (4, 1, 294)),  (trimmed: S2 RAM; re-enable if needed)
]


def yaml_button(name, proto, code):
    if proto == "denon":
        t, khz, chunk = denon_press(*code), 38, 32  # one frame per line
    else:
        t, khz, chunk = denon_k(*code), 37, 34
        assert denon_k_bytes(*code)[5] == (code[0] << 4) ^ code[1] ^ ((code[2] << 4) & 0xFF) ^ (code[2] >> 4)
    lines = [", ".join(str(v) for v in t[i:i + chunk]) for i in range(0, len(t), chunk)]
    out = [f'  - platform: template', f'    name: "{name}"', '    on_press:',
           '      - remote_transmitter.transmit_raw:', f'          carrier_frequency: {khz}kHz',
           '          code: [']
    out += [f"              {ln}," if i < len(lines) - 1 else f"              {ln}]"
            for i, ln in enumerate(lines)]
    return "\n".join(out)


if __name__ == "__main__":
    print("button:")
    print("\n".join(yaml_button(*b) for b in BUTTONS))
