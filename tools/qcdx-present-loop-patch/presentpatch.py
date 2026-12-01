"""Stop old-style (blt model) presents from freezing the Lumia 950 in the arm64 qcdxkm8994.sys.

qcdxkm8994.sys (Adreno 418 kernel driver, 11.18.1067.0) builds a 3D blit for a blt-model
present in DxgkDdiPresent (FUN_1401d4de0). It calls the blit builder (FUN_1401bb530) in a
loop: on STATUS_NO_MEMORY it halves the size in w21 and tries again, on success it leaves the
loop, and on any other error it loops back with the same inputs, forever. Windowed blt-model
presents (DXGI_SWAP_EFFECT_DISCARD or SEQUENTIAL, e.g. Edge with --disable-direct-composition)
fail on this phone: the app gets DXGI_ERROR_DEVICE_REMOVED (reason DEVICE_HUNG) at its first
Present, and repeated ones froze the phone until the watchdog reset it. This makes every
status other than STATUS_NO_MEMORY leave the loop, so it is returned the same way as the
existing exit for "still out of memory after all retries":

  VA 0x1401D5808 (file 0x13EC08)   cbz w20, 0x1401d5810   ->   b 0x1401d5810

The presents still fail, but the phone stays responsive (8 of them in 75 seconds).

usage: python -I presentpatch.py <in qcdxkm8994.sys> <out>

The input is the release binary (sha256 C086C2F5...1C9F). It has no embedded signature (the
package catalog covers it), and neither has the output: sign it (it then loads with test
signing on) and rebuild qcdx_ffu8994.arm64.cat, which lists its hash. To undo, copy the
release binary back and restart.
"""
import struct
import sys

SITE = 0x1401D5808
OLD = 0x34000054                           # cbz w20, 0x1401d5810
NEW = 0x14000002                           # b 0x1401d5810
CONTEXT = {                                # the rest of the loop, as disassembled
    0x1401D57C8: 0xF95876E0,               # ldr x0, [x23, #0x30e8]     loop head
    0x1401D57E0: 0x97FF9754,               # bl 0x1401bb530             blit builder
    0x1401D57EC: 0x97FFD9CF,               # bl 0x1401cbf28             status conversion
    0x1401D57F0: 0x11000014,               # add w20, w0, #0
    0x1401D57F4: 0x6B16029F,               # cmp w20, w22               w22 = STATUS_NO_MEMORY
    0x1401D57F8: 0x54000081,               # b.ne 0x1401d5808
    0x1401D5800: 0x53017EB5,               # lsr w21, w21, #1           halve the size
    0x1401D5804: 0x14000002,               # b 0x1401d580c
    0x1401D580C: 0x35FFFDF5,               # cbnz w21, 0x1401d57c8      back edge
    0x1401D5A00: 0x11000280,               # add w0, w20, #0            the function returns w20
    0x1401D5A3C: 0xC0000017,               # literal loaded into w22
}

src, dst = sys.argv[1], sys.argv[2]
d = bytearray(open(src, 'rb').read())
pe = struct.unpack_from('<I', d, 0x3c)[0]
nsec = struct.unpack_from('<H', d, pe + 6)[0]
opt = pe + 0x18
optsz = struct.unpack_from('<H', d, pe + 0x14)[0]
if d[pe:pe + 4] != b'PE\0\0' or struct.unpack_from('<H', d, opt)[0] != 0x20b:
    sys.exit('not a PE32+ image')
base = struct.unpack_from('<Q', d, opt + 0x18)[0]
sections = [struct.unpack_from('<IIII', d, opt + optsz + i * 40 + 8) for i in range(nsec)]


def offset(va):
    rva = va - base
    for vsize, sva, rawsize, raw in sections:
        if sva <= rva < sva + max(vsize, rawsize):
            return raw + rva - sva
    sys.exit(f'{va:#x} is not in a section')


def word(va):
    return struct.unpack_from('<I', d, offset(va))[0]


if word(SITE) != OLD:
    sys.exit(f'unexpected instruction at {SITE:#x}: {word(SITE):#010x}')
for va, expected in CONTEXT.items():
    if word(va) != expected:
        sys.exit(f'unexpected word at {va:#x}: {word(va):#010x}, expected {expected:#010x}')

# no base relocation may touch the patched word
reloc_rva, reloc_size = struct.unpack_from('<II', d, opt + 0x70 + 5 * 8)
site = SITE - base
p = offset(base + reloc_rva)
end = p + reloc_size
while p < end:
    page, size = struct.unpack_from('<II', d, p)
    for i in range((size - 8) // 2):
        e = struct.unpack_from('<H', d, p + 8 + 2 * i)[0]
        if e >> 12 and page + (e & 0xfff) < site + 4 and page + (e & 0xfff) + 8 > site:
            sys.exit(f'a relocation at {page + (e & 0xfff):#x} covers the patch site')
    p += size

struct.pack_into('<I', d, offset(SITE), NEW)

# PE checksum
cs = opt + 0x40
struct.pack_into('<I', d, cs, 0)
s = 0
for i in range(0, len(d) & ~1, 2):
    s += d[i] | d[i + 1] << 8
    s = (s & 0xffff) + (s >> 16)
if len(d) & 1:
    s += d[-1]; s = (s & 0xffff) + (s >> 16)
struct.pack_into('<I', d, cs, ((s & 0xffff) + (s >> 16)) + len(d))

open(dst, 'wb').write(d)
print(f'{offset(SITE):#x}: {struct.pack("<I", OLD).hex()} -> {struct.pack("<I", NEW).hex()} (cbz w20 -> b 0x1401d5810)')
