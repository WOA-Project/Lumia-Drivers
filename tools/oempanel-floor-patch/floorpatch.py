"""Lower the minimum brightness of the Lumia 950 (Talkman) panel in the arm64 oempanel.sys.

oempanel.sys (MmoPanel, 7.14.2.8061) turns the brightness slider into a target luminance and
then into the panel's DCS 0x51 value. The floor is a per-panel constant compiled into
InitDisplayProperties (FUN_140020e58): for the Lumia 950's Samsung panel (display ID 0xDD,
vendor 0xFE, 1440x2560, 65 x 115 mm) param16 is 0x0B00, so the slider's 0 to 4 % all end up
at DCS 0x51 = 0x0B, about 13 nits in the driver's model (param16 * 300 / 0xFFFF). No registry
value changes it (the Settings values, BrightnessInterface\\BrightnessPct and the ABS* values
all act above the floor). This sets the constant to 0x0500, the value the driver uses for the
950 XL's Samsung panel (DCS 0x51 = 5, about 6 nits). Other panels are not affected.

  VA 0x1400220E8 (file 0x214E8)   mov w8, #0xb00   ->   mov w8, #0x500
                                  (stored by strh w8, [sp, #0x272] into the panel properties)

usage: python -I floorpatch.py <in oempanel.sys> <out> [value, default 0x500]

The input is the release binary (sha256 77691038...8B08). The output is unsigned and its
catalog hash no longer matches: sign it (it then loads with test signing on). To undo,
copy the release binary back and restart.
"""
import struct
import sys

OFF = 0x214E8                              # file offset of VA 0x1400220E8
OLD = bytes.fromhex('08608152')            # mov w8, #0xb00
NEXT = bytes.fromhex('e8e70479')           # strh w8, [sp, #0x272]
src, dst = sys.argv[1], sys.argv[2]
value = int(sys.argv[3], 16) if len(sys.argv) > 3 else 0x500
if not 0x100 <= value <= 0xFF00 or value & 0xFF:
    sys.exit('value must be a multiple of 0x100 between 0x100 and 0xff00')
d = bytearray(open(src, 'rb').read())
if d[OFF:OFF + 4] != OLD:
    sys.exit(f'unexpected bytes at {OFF:#x}: {d[OFF:OFF + 4].hex()}')
if d[OFF + 4:OFF + 8] != NEXT:
    sys.exit(f'unexpected next instruction: {d[OFF + 4:OFF + 8].hex()}')
new = 0x52800008 | (value << 5)            # movz w8, #value
struct.pack_into('<I', d, OFF, new)

# PE checksum
pe = struct.unpack_from('<I', d, 0x3c)[0]
cs = pe + 0x18 + 0x40
struct.pack_into('<I', d, cs, 0)
s = 0
for i in range(0, len(d) & ~1, 2):
    s += d[i] | d[i + 1] << 8
    s = (s & 0xffff) + (s >> 16)
if len(d) & 1:
    s += d[-1]; s = (s & 0xffff) + (s >> 16)
struct.pack_into('<I', d, cs, ((s & 0xffff) + (s >> 16)) + len(d))

open(dst, 'wb').write(d)
print(f'{OFF:#x}: {OLD.hex()} -> {struct.pack("<I", new).hex()} (mov w8, #{value:#x}); minimum DCS 0x51 = {value >> 8:#x}')
