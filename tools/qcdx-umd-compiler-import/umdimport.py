"""Make the Adreno user-mode drivers (11.18.1067.0 package) load their shader compiler together
with themselves, so sandboxed processes can use it.

Each UMD loads its compiler with LoadLibrary at the first shader:
  arm64 qcdx11arm64um8994.dll -> qcdx11compiler8994.dll (System32, from qcdx11arm64compiler8994.dll)
  arm   qcdx11um8994.dll      -> qcdx11compiler8994.dll (SysArm32, or System32 on arm)
  x86   qcdx11x86um8994.dll   -> qcdx11x86compiler8994.dll (SysWow64) Edge's and Chrome's sandboxed GPU process only accepts Microsoft-signed images
by then, so that load is refused (Code Integrity event 3033): every shader is empty, clears work
but draws do nothing, and the browser window stays black with GPU acceleration on. Imported
normally, the compiler is loaded together with the UMD, before the sandbox locks down, and the
later LoadLibrary finds it already loaded.

This adds a section ".qcimp" with a copy of the import directory plus one descriptor for
the compiler's LoadQCC (imported, never called), points the import data directory at
it, and drops the embedded signature (an old test signature that no longer matches the file).
The original sections are not changed.

usage: python -I umdimport.py <in UMD> <out>

The inputs are the release binaries (arm64 sha256 FD31C2B5...D999). The output is unsigned:
sign it and rebuild the catalogs that list it (qcdx_ffu8994.arm64.cat has all three,
qcdx_ffu8994.arm.cat the arm one). To undo, copy the release binary back.
"""
import struct
import sys

COMPILER = {0xaa64: b'qcdx11compiler8994.dll', 0x1c4: b'qcdx11compiler8994.dll', 0x14c: b'qcdx11x86compiler8994.dll'}
FUNC = b'LoadQCC'

src, dst = sys.argv[1], sys.argv[2]
d = bytearray(open(src, 'rb').read())
pe = struct.unpack_from('<I', d, 0x3c)[0]
machine = struct.unpack_from('<H', d, pe + 4)[0]
if d[pe:pe + 4] != b'PE\0\0' or machine not in COMPILER:
    sys.exit('not an arm64, arm or x86 PE')
DLL = COMPILER[machine]
nsec = struct.unpack_from('<H', d, pe + 6)[0]
optsz = struct.unpack_from('<H', d, pe + 0x14)[0]
opt = pe + 0x18
pe32plus = struct.unpack_from('<H', d, opt)[0] == 0x20b
if pe32plus != (machine == 0xaa64):
    sys.exit('unexpected optional header type')
thunk = 8 if pe32plus else 4
salign, falign = struct.unpack_from('<II', d, opt + 0x20)
dirs = opt + (0x70 if pe32plus else 0x60)
sh = opt + optsz
secs = [struct.unpack_from('<8sIIII', d, sh + i * 40) for i in range(nsec)]
if any(s[0].rstrip(b'\0') == b'.qcimp' for s in secs):
    sys.exit('already patched')


def off(rva):
    for name, vs, va, rs, raw in secs:
        if va <= rva < va + max(vs, rs):
            return raw + rva - va
    sys.exit(f'rva {rva:#x} not in a section')


def align(x, a):
    return (x + a - 1) & ~(a - 1)


# existing import descriptors; none may already name the compiler
imp_rva, imp_size = struct.unpack_from('<II', d, dirs + 8)
descs, p = [], off(imp_rva)
while True:
    desc = bytes(d[p:p + 20])
    if struct.unpack_from('<I', desc, 12)[0] == 0:
        break
    n = off(struct.unpack_from('<I', desc, 12)[0])
    if d[n:d.index(b'\0', n)].lower() == DLL.lower():
        sys.exit('the compiler is already imported')
    descs.append(desc)
    p += 20
if struct.unpack_from('<II', d, dirs + 11 * 8) != (0, 0):
    sys.exit('bound imports present; not handled')

# drop the embedded signature (must be the last thing in the file)
sec_off, sec_size = struct.unpack_from('<II', d, dirs + 4 * 8)
end_of_sections = max(raw + rs for name, vs, va, rs, raw in secs)
if sec_off:
    if sec_off < end_of_sections or align(sec_off + sec_size, 8) < len(d) - 7:
        sys.exit('the signature is not at the end of the file')
    del d[sec_off:]
    struct.pack_into('<II', d, dirs + 4 * 8, 0, 0)
if len(d) != end_of_sections:
    sys.exit(f'unexpected data after the sections ({len(d):#x} vs {end_of_sections:#x})')

# room for one more section header
first_raw = min(raw for name, vs, va, rs, raw in secs if raw)
new_sh = sh + nsec * 40
if new_sh + 40 > first_raw or any(d[new_sh:new_sh + 40]):
    sys.exit('no free space for another section header')

# lay out the new section
va = align(max(va + vs for name, vs, va, rs, raw in secs), salign)
ndesc = len(descs) + 2                     # + the compiler + the terminator
o_desc = 0
o_ilt = align(ndesc * 20, 8)
o_iat = o_ilt + 2 * thunk
o_hint = o_iat + 2 * thunk
o_name = align(o_hint + 2 + len(FUNC) + 1, 2)
size = o_name + len(DLL) + 1
body = bytearray(size)
for i, desc in enumerate(descs):
    body[i * 20:i * 20 + 20] = desc
struct.pack_into('<IIIII', body, len(descs) * 20, va + o_ilt, 0, 0, va + o_name, va + o_iat)
fmt = '<QQ' if pe32plus else '<II'
struct.pack_into(fmt, body, o_ilt, va + o_hint, 0)
struct.pack_into(fmt, body, o_iat, va + o_hint, 0)
struct.pack_into('<H', body, o_hint, 0)
body[o_hint + 2:o_hint + 2 + len(FUNC)] = FUNC
body[o_name:o_name + len(DLL)] = DLL
raw = len(d)
rawsize = align(size, falign)
d += body + bytes(rawsize - size)
struct.pack_into('<8sIIIIIIHHI', d, new_sh, b'.qcimp', size, va, rawsize, raw, 0, 0, 0, 0, 0xC0000040)
struct.pack_into('<H', d, pe + 6, nsec + 1)
struct.pack_into('<I', d, opt + 0x38, align(va + size, salign))                         # SizeOfImage
struct.pack_into('<I', d, opt + 0x08, struct.unpack_from('<I', d, opt + 0x08)[0] + rawsize)  # SizeOfInitializedData
struct.pack_into('<II', d, dirs + 8, va + o_desc, ndesc * 20)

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
print(f'added .qcimp at {va:#x} ({len(descs)} imports kept, + {DLL.decode()}!{FUNC.decode()}); '
      f'signature removed ({sec_size:#x} bytes); {len(d):#x} bytes')
