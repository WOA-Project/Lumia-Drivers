"""Re-patch the ARM64 QCpep8992.sys (an 8994 build) with genuine MSM8992 CPU clock data.

Inputs : arm64 QCpep8992.sys (current repo binary), arm32 QCpep8992.sys (genuine 8992 build)
Output : patched arm64 binary

What it changes (all in the "chip version >= 1.0" path the 2021 patches already force):
  1. A53 / A57 / CCI frequency (mux) tables, voltage tables, PVS adjust tables and the
     PLL configs they point to are replaced by the ones from the 32-bit 8992 driver.
  2. Fuse reads in the clock init routine are moved from the 8994 rows/bit positions to
     the 8992 ones (PVS, and the three per-corner open-loop voltage fuses per cluster).
  3. The 8994 "A57 speed-bin" table switch is replaced by the 8992 rule: A53 top perf
     level is 7 (1248 MHz) when the A53 speed-bin fuse is 0, else 8 (1440 MHz).
  4. The 8994 CPU DCVS target 768 MHz for the A53 becomes 787 MHz (see below).
  5. Base relocations are brought in line with the patched tables (see below).
  6. The A57 thermal cap (960 MHz while the A57 sensors are above 90 C) is released again
     when they cool below 80 C (see below).
  7. The A57 performance domain reports its 2 members instead of the 8994's 4 (see below).
  8. The CPR fuse maps, adjustment rows and speed-bin fuse fields are replaced by the
     ones from the 32-bit 8992 driver (see below).
  9. The CPR voltage-change hooks are called only for voltage domains whose rail runs
     CPR (see below).
 10. A rail that runs CPR keeps its CPR interrupt, so the closed loop works (see below).
 11. The battery current limit (BCL) no longer idles the A57s from boot (see below).

CPR runs only on rails enabled in HKLM\\SYSTEM\\CurrentControlSet\\Services\\qcpep\\
Parameters\\CprFlags (bit 0 of nibble 0 = A53/APC0, of nibble 1 = A57/APC1). QCPEP8992.inf
sets 0x11 for arm64, so both clusters run CPR; the 32-bit driver keeps 0, which it reads
as CPR on.

The input is the release binary (git history before the clock patch), not an already
patched one. The output keeps the old signature bytes, which no longer match: sign it
afterwards.
"""
import hashlib, struct, sys

A64_IN, A32_IN, OUT = sys.argv[1:4]
a64 = bytearray(open(A64_IN, 'rb').read())
orig = bytes(a64)
a32 = open(A32_IN, 'rb').read()

# ---- address helpers -------------------------------------------------------
def o64(va):                      # arm64 VA -> file offset
    r = va - 0x140000000
    for v, sz, raw in ((0x1000, 0xf6002, 0x400), (0xfa000, 0x1fdbc, 0xf6a00), (0x11a000, 0x57000, 0x116800)):
        if v <= r < v + sz: return raw + r - v
    raise ValueError(hex(va))
def o32(va):
    r = va - 0x400000
    for v, sz, raw in ((0x1000, 0xac05a, 0x400), (0xb0000, 0x1a120, 0xaca00), (0xcb000, 0x3f590, 0xc6c00)):
        if v <= r < v + sz: return raw + r - v
    raise ValueError(hex(va))
def r32(va, n): return struct.unpack_from(f'<{n}I', a32, o32(va))
def w64(va, data):
    o = o64(va); a64[o:o + len(data)] = data
def words(*w): return struct.pack(f'<{len(w)}I', *[x & 0xffffffff for x in w])

# ---- read the genuine 8992 tables from the 32-bit driver ---------------------
NODES32 = {'A53': 0x4d80a8, 'A57': 0x4d811c, 'CCI': 0x4d8190}
def read32(node):
    n = r32(node, 29)
    mux_va, volt_va, pvs_va = n[2], n[3], n[28]
    hdr = r32(mux_va, 15)
    assert hdr[0] == 0
    rows = []
    for k in range(hdr[1] + 1):
        w = r32(mux_va + 0x3c + k * 0x44, 17)
        assert w[3:10] == (0, 0, 0, 3, 0xffff0000, 0, 0) and w[14:17] == (0, 0, 0) and w[13] == k, w
        pll = r32(w[10], 16) if w[10] else None
        if pll: assert pll[12:16] == (0xffff0000, 0, 0, 0)
        rows.append(dict(freq=w[0], src=w[1], div=w[2], pll=pll, v1=w[11], v2=w[12], idx=w[13]))
    volt = []
    va = volt_va
    while True:
        w = r32(va, 7); volt.append(w); va += 28
        if w[3] == 4: break
    assert len(volt) == len(rows) + 1
    pvs = []
    if pvs_va:
        va = pvs_va
        while True:
            w = r32(va, 7); pvs.append(w); va += 28
            if w[0] == 0: break
    return dict(maxidx=hdr[1], rows=rows, volt=volt, pvs=pvs)
T = {k: read32(v) for k, v in NODES32.items()}

# ---- arm64 locations (tables the >=1.0 path selects) -------------------------
MUX   = {'A53': (0x140129940, 11), 'A57': (0x14012a280, 14), 'CCI': (0x140129de0, 8)}   # (va, row slots we may use)
VOLT  = {'A53': (0x140127d30, 12), 'A57': (0x140127e80, 15)}                              # (va, record slots)
PVS   = {'A57': (0x1401276c0, 8)}
DEAD_A57_ALT_MUX  = (0x140129240, 0x400)     # 8994 slow-bin A57 mux table: unused after patch
DEAD_A57_ALT_VOLT = (0x1401290d0, 13 * 28)   # 8994 slow-bin A57 voltage table: unused after patch
CCI_PVS_INPLACE   = 0x1401274e0

# existing arm64 PLL configs we can reuse verbatim (identical first 16 words)
POOL = {}
for va in range(0x140128590 - 0x48 * 4, 0x140128c30, 8):
    try:
        w = struct.unpack_from('<18I', a64, o64(va))
    except Exception: continue
    if w[11] == 3 and w[12] == 0xffff0000 and w[1] == 1 and w[3] == 1 and w[16:18] == (0, 0) and 100_000_000 < w[0] < 2_100_000_000:
        POOL.setdefault(w[:16], va)

# ---- 1. data: PLL configs, mux, voltage, PVS ---------------------------------
alloc_va, alloc_end = DEAD_A57_ALT_MUX[0], DEAD_A57_ALT_MUX[0] + DEAD_A57_ALT_MUX[1]
w64(DEAD_A57_ALT_MUX[0], bytes(DEAD_A57_ALT_MUX[1]))
w64(DEAD_A57_ALT_VOLT[0], bytes(DEAD_A57_ALT_VOLT[1]))
new_pll = {}
def pll_va(cfg):
    global alloc_va
    if cfg in POOL: return POOL[cfg]
    if cfg not in new_pll:
        assert alloc_va + 0x48 <= alloc_end
        w64(alloc_va, words(*cfg, 0, 0)); new_pll[cfg] = alloc_va; alloc_va += 0x48
    return new_pll[cfg]

report = []
for name in ('A53', 'A57', 'CCI'):
    t = T[name]; va, slots = MUX[name]
    n = len(t['rows']); assert n + 1 <= slots or name == 'A57' and n < slots, (name, n, slots)
    # header: min, max, perf level list (16 dwords total)
    lst = list(range(n)) + [0] * (14 - n)
    w64(va, words(0, t['maxidx'], *lst))
    for k in range(slots):
        rv = va + 0x40 + k * 0x50
        if k < n:
            r = t['rows'][k]
            p = pll_va(r['pll']) if r['pll'] else 0
            v1, v2 = max(r['v1'], 3), max(r['v2'], 3)      # level 2 is never used by the arm64 build; round up to 3
            row = words(r['freq'], r['src'], r['div'], 0, 0, 0, 3, 0, 0xffff0000, 0, 0, 0) + struct.pack('<Q', p) + words(v1, v2, k, 0, 0, 0)
            report.append(f"{name} L{k}: {r['freq']/1e6:7.1f} MHz src={r['src']:#x} div={r['div']} pll={'-' if not r['pll'] else '%.1f/%d L=%d' % (r['pll'][0]/1e6, r['pll'][4], r['pll'][5])} @{p:#x} vreg=({v1},{v2})")
        else:
            row = bytes(0x50)
        assert len(row) == 0x50
        w64(rv, row)

# voltage tables
cci_volt_va = alloc_va; alloc_va += len(T['CCI']['volt']) * 28
assert alloc_va <= alloc_end
for name, va, slots in (('A53', *VOLT['A53']), ('A57', *VOLT['A57']), ('CCI', cci_volt_va, len(T['CCI']['volt']))):
    v = T[name]['volt']; assert len(v) <= slots, (name, len(v), slots)
    # The 32-bit driver treats corner 0 like corner 1 when applying the fused voltage; the 8994
    # code skips corner 0 entirely (leaving the entry at its ceiling). Mark those entries corner 1
    # so they get the same fused corner-1 voltage as the next perf levels.
    v = [(r[0], r[1], r[2], 1, r[4], r[5], r[6]) if r[3] == 0 else r for r in v]
    w64(va, b''.join(words(*r) for r in v) + bytes((slots - len(v)) * 28))

# PVS adjust tables
a53_pvs_va = DEAD_A57_ALT_VOLT[0]
assert len(T['A53']['pvs']) * 28 <= DEAD_A57_ALT_VOLT[1]
w64(a53_pvs_va, b''.join(words(*r) for r in T['A53']['pvs']))
assert len(T['A57']['pvs']) <= PVS['A57'][1]
w64(PVS['A57'][0], b''.join(words(*r) for r in T['A57']['pvs']) + bytes((PVS['A57'][1] - len(T['A57']['pvs'])) * 28))
assert not T['CCI']['pvs']
w64(CCI_PVS_INPLACE, bytes(6 * 28))          # 8992 has no CCI PVS table -> terminator only
w64(0x140127400, bytes(6 * 28))              # old 8994 A53 PVS table, no longer referenced

# ---- 2/3. code ---------------------------------------------------------------
def movz_x(rd, imm): return 0xD2800000 | imm << 5 | rd
def ubfx_w(rd, rn, lsb, width): return 0x53000000 | lsb << 16 | (lsb + width - 1) << 10 | rn << 5 | rd
def add_x(rd, rn, imm): return 0x91000000 | imm << 10 | rn << 5 | rd
def sub_x(rd, rn, imm): return 0xD1000000 | imm << 10 | rn << 5 | rd
def str_x(rt, rn, off): return 0xF9000000 | (off // 8) << 10 | rn << 5 | rt
def str_w(rt, rn, off): return 0xB9000000 | (off // 4) << 10 | rn << 5 | rt
def ldr_w(rt, rn, off): return 0xB9400000 | (off // 4) << 10 | rn << 5 | rt
NOP = 0xD503201F
CMP_W8_0 = 0x7100011F
MOV_W8_7 = 0x52800000 | 7 << 5 | 8
CINC_W8_NE = 0x1A880508                     # csinc w8, w8, w8, eq

code = []                                   # (va, expected_old, new)
def P(va, old, new): code.append((va, old, new))

def table_select(base, B, CTX):
    """base = VA of 'str x10,[xB,#0x660]' ; B = table base reg (x26 / x25) ; CTX = context reg"""
    P(base + 0x00, str_x(10, B, 0x660), str_x(9, B, 0x660))          # A53 PVS table -> relocated copy (x9 = 0x1401290d0)
    P(base + 0x04, ldr_w(8, CTX, 0xa4), add_x(8, 10, 0xa80))          # x8 = A57 voltage table
    P(base + 0x08, None,                str_x(B, B, 0x678))           # A57 mux = the (single) 8992 table
    P(base + 0x0c, add_x(8, 10, 0xa80), str_x(8, B, 0x680))
    P(base + 0x10, str_x(B, B, 0x678),  ldr_w(8, CTX, 0xa8))          # A53 speed bin
    P(base + 0x14, str_x(8, B, 0x680),  CMP_W8_0)
    P(base + 0x18, None,                MOV_W8_7)
    P(base + 0x1c, add_x(8, 9, 0x170),  CINC_W8_NE)                   # bin 0 -> 7, else 8
    P(base + 0x20, str_x(8, B, 0x678),  str_w(8, 9, 0x874))           # A53 mux header.max (0x140129944)
    P(base + 0x24, str_x(9, B, 0x680),  NOP)
    # CCI voltage table -> relocated copy; x9 == 0x140129de0 here
    P(base + 0x38, add_x(8, 10, 0x840), sub_x(8, 9, 0x140129de0 - cci_volt_va))
assert a53_pvs_va == 0x1401290d0
table_select(0x140075c14, 26, 20)           # real init path (reads fuses)
table_select(0x140075ff0, 25, 26)           # test/IOCTL path (fuse values supplied by caller)

# fuse rows / bit fields in the real init path
P(0x140075b80, movz_x(10, 0x41f4), movz_x(10, 0x444c))               # PVS: 0x41f4[18:16] -> 0x444c[4:2]
P(0x140075b9c, ubfx_w(24, 0, 16, 3), ubfx_w(24, 0, 2, 3))
P(0x140075c60, movz_x(9, 0x4450),  movz_x(9, 0x445c))                # A53 corner 1: 0x4450[5:0] -> 0x445c[19:14]
P(0x140075c6c, movz_x(10, 0x4450), movz_x(10, 0x445c))
P(0x140075c70, 0x12001409,         ubfx_w(9, 0, 14, 6))              # was: and w9, w0, #0x3f
P(0x140075c90, movz_x(10, 0x4450), movz_x(10, 0x445c))
P(0x140075c94, ubfx_w(9, 0, 6, 6),  ubfx_w(9, 0, 8, 6))              # A53 corner 2: [11:6] -> [13:8]
P(0x140075cb4, ubfx_w(10, 0, 12, 6), ubfx_w(10, 0, 20, 6))           # A53 corner 3: [17:12] -> [25:20]
P(0x140075ce8, movz_x(9, 0x4454),  movz_x(9, 0x4464))                # A57 corner 1: 0x4454[27:22] -> 0x4464[21:16]
P(0x140075cf4, movz_x(10, 0x4454), movz_x(10, 0x4464))
P(0x140075cf8, ubfx_w(9, 0, 22, 6), ubfx_w(9, 0, 16, 6))
P(0x140075d1c, movz_x(9, 0x4458),  movz_x(9, 0x4464))                # A57 corner 2: split field -> 0x4464[15:10]
P(0x140075d2c, 0x531C7E68,         ubfx_w(10, 0, 10, 6))             # was: lsr w8, w19, #28
P(0x140075d30, 0x12000409,         NOP)                              # was: and w9, w0, #3
P(0x140075d34, 0x2A09110A,         NOP)                              # was: orr w10, w8, w9, lsl #4
P(0x140075d48, movz_x(10, 0x4458), movz_x(10, 0x4464))               # A57 corner 3: 0x4458[7:2] -> 0x4464[27:22]
P(0x140075d58, ubfx_w(10, 0, 2, 6), ubfx_w(10, 0, 22, 6))

for va, old, new in code:
    o = o64(va); cur = struct.unpack_from('<I', a64, o)[0]
    if old is not None: assert cur == old, f"{va:x}: have {cur:08x}, expected {old:08x}"
    struct.pack_into('<I', a64, o, new)

# ---- 4. CPU DCVS target ----------------------------------------------------------
# The 8994 CPU DCVS (PEP_DCVS_8994.c) looks up two target frequencies per cluster among
# the cluster's perf levels (within 5 MHz) and stops the machine with
# SOC_CRITICAL_DEVICE_REMOVED (parameters 0x716c7030 'qlp0', 0x2b) when one is missing.
# On chips >= v1.0 the A53 targets are 460 and 768 MHz and the A57 ones 633 and 960 MHz.
# The 8992 plan has 787.2 MHz where the 8994 one has 768 (both level 4, corner 2), so
# the A53 target becomes 787: DCVS gets the same level index as before.
A53_DCVS_TARGETS_V1, A57_DCVS_TARGETS_V1 = 0x14011a670, 0x14011a640
assert struct.unpack_from('<2I', a64, o64(A53_DCVS_TARGETS_V1)) == (460, 768)
w64(A53_DCVS_TARGETS_V1 + 4, words(787))
a53_mhz = {r['freq'] // 1_000_000 for r in T['A53']['rows']}
a57_mhz = {r['freq'] // 1_000_000 for r in T['A57']['rows']}
assert set(struct.unpack_from('<2I', a64, o64(A53_DCVS_TARGETS_V1))) <= a53_mhz, a53_mhz
assert set(struct.unpack_from('<2I', a64, o64(A57_DCVS_TARGETS_V1))) <= a57_mhz, a57_mhz

def patch_code(va, old, new):
    o = o64(va)
    have = struct.unpack_from(f'<{len(old)}I', a64, o)
    assert have == tuple(old), f"{va:x}: have {' '.join('%08x' % w for w in have)}"
    a64[o:o + 4 * len(new)] = words(*new)

# ---- 6. A57 thermal cap ------------------------------------------------------------
# Thermal mode 1 (TSENS sensors 13, 14, 15 and 6 above 3630 dK = 90 C, off below 80 C)
# wakes the A57 DCVS worker (FUN_140038ad8), which then copies the mode's level
# (cluster context + 0x150, level 5 = 960 MHz) into the cap at context + 0x130 when the
# mode is on, but never clears it when the mode goes off. The level resolver
# (FUN_14003b228) keeps clamping to that cap, so after one hot moment (easy at boot,
# with CPR off) the A57s stay at 960 MHz until the next restart. The 22 instructions
# from the branch on the mode state up to the clamp are rewritten so that the mode
# going off sets the cap to 0 and the "last level sent to the worker" (context + 0x118)
# to -1, so the next DCVS pass sends the uncapped level. The cluster context + 0x80 is
# at [[x29, #0x18]], the mode state byte at [x29, #0x10], the level at [x29, #0x24].
patch_code(0x140038cec,
           (0x540002c0, 0xf9400fa8, 0xf9400108, 0x91034108, 0x9100010a, 0xf9400fa8, 0xf9400108,
            0x9102c109, 0xb9400148, 0xb9000128, 0xf9400fa8, 0xf9400108, 0x9102c108, 0xb9400109,
            0xb94027a8, 0x6b09011f, 0x540000c9, 0xf9400fa8, 0xf9400108, 0x9102c108, 0xb9400108,
            0xb90027a8),
           (0xf9400fa8,                    # ldr  x8, [x29, #0x18]
            0xf9400108,                    # ldr  x8, [x8]            ; context + 0x80
            0x394043a9,                    # ldrb w9, [x29, #0x10]    ; thermal mode 1 on?
            0x350000a9,                    # cbnz w9, on
            0xb900b11f,                    # str  wzr, [x8, #0xb0]    ; off: cap = 0
            0x12800009,                    # mov  w9, #-1
            0xb9009909,                    # str  w9, [x8, #0x98]     ; resend the level next pass
            0x1400000f,                    # b    apply
            0xb940d109,                    # on: ldr w9, [x8, #0xd0]  ; the mode's level
            0xb900b109,                    # str  w9, [x8, #0xb0]     ; cap = that level
            0xb94027aa,                    # ldr  w10, [x29, #0x24]
            0x6b09015f,                    # cmp  w10, w9
            0x54000149,                    # b.ls apply
            0xb90027a9,                    # str  w9, [x29, #0x24]    ; level = min(level, cap)
            0x14000008)                    # b    apply
           + (NOP,) * 7)

# ---- 7. A57 performance domain ---------------------------------------------------------
# FUN_1400074c8 answers PEP_NOTIFY_PPM_QUERY_PERF_CAPABILITIES with DomainId 0 for CPUs
# 0-3 and 1 for the others, and DomainMembers hard-coded to 4 (the 8994 has four A57s).
# With two A57s on the 8992, Windows did not coordinate the A57 domain and asked each
# A57 for its own level; the PEP keeps one level per cluster (the last request wins), so
# the A57 clock flipped between 960 and 1824 MHz every perf check (~15 ms).
# DomainMembers becomes 4 - 2 * DomainId (x9 = capabilities + 0x10 from the DomainId store).
patch_code(0x14000760c,
           (0xf9400fe8, 0x91005109, 0x52800088, 0xb9000128),
           (0xb9402bea,                    # ldr  w10, [sp, #0x28]    ; DomainId
            0x52800088,                    # mov  w8, #4
            0x4b0a0508,                    # sub  w8, w8, w10, lsl #1
            0xb9000528))                   # str  w8, [x9, #4]        ; DomainMembers

# ---- 8. CPR data ------------------------------------------------------------------------
# The CPR (core power reduction) module is the same Qualcomm code in both builds. It decodes
# each rail's target quotients and ring oscillator selects from the fuses through a per-rail
# fuse map, and applies adjustment rows keyed by speed bin, CPR revision and RO select. Here
# those tables are the 8994 ones, which read the wrong fuse positions on an 8992. They hold
# no pointers and no base relocations, so the 8992 tables are copied byte for byte.
CPR_DATA = [  # (arm64 va, size, arm32 va, sha256 prefix of the 8994 bytes, of the 8992 bytes, what)
    (0x14016fd40, 0x294, 0x4feae0, '37bbdec02cb7239e', 'c0d4cbd4de6b20ed', 'A53 (APC0) fuse map'),
    (0x14016ebc0, 0x294, 0x4fe348, '38ff7862db5efec2', 'f2484dc78db1d4f4', 'A57 (APC1) fuse map'),
    (0x140170010, 0x4c0, 0x4fed78, 'a268208db3e5cc07', 'af6f5a88d98353c9', 'A53 chip-v1 adjustment rows'),
    (0x14016f880, 0x4c0, 0x4fe620, '4703a0b6e0432cf7', '46936fef16a5f8b0', 'A57 chip-v1 adjustment rows'),
    (0x140170548, 0x050, 0x4ff2b0, '8f62f8e1f465f415', '0655ac940f88fe32', 'speedBin0/speedBin1 fuse fields'),
]
for va, size, src, h64, h32, what in CPR_DATA:
    old, new = bytes(a64[o64(va):o64(va) + size]), a32[o32(src):o32(src) + size]
    assert hashlib.sha256(old).hexdigest().startswith(h64), f'{what}: unexpected arm64 bytes at {va:#x}'
    assert hashlib.sha256(new).hexdigest().startswith(h32), f'{what}: unexpected arm32 bytes at {src:#x}'
    w64(va, new)

# ---- 9. CPR hooks only for domains with CPR -----------------------------------------------
# The APC rail code (FUN_140079fe0) calls the CPR hooks (pre-change, corner change,
# post-change) that a rail's CPR init installs once in the shared clock context, and passes
# the voltage domain's own CPR context and client. Its gates test the address of the
# domain's client array (add x8, x19, #0x70: never NULL) instead of the context, so with CPR
# on the A57 only, the first A53/CCI voltage change calls the pre-change hook with a NULL
# context: CORE_VERIFY, bug check 0x14B at boot. Each gate now loads the domain's context
# (ldr x8, [x19, #0x68], the value the call passes in x0); x8 is rewritten right after.
for va in (0x14007a0ac, 0x14007a0d8, 0x14007a260):
    patch_code(va, (0x9101c268,), (0xf9403668,))

# ---- 10. CPR interrupt kept on rails with CPR ---------------------------------------------
# FUN_1400d41f8 creates one KMDF interrupt per rail for the RBCPR controller (its DPC queues
# the closed-loop work item) and, when CprFlags is not 0, calls WdfFunctions + 0x498 on the
# interrupts of the rails whose CPR bit is set. The 2020 binary had cbnz w10 there (never
# taken); the 2021-08-23 patch made it cbz w10, so enabling CPR on a rail left that rail's
# interrupt unconnected and the voltages stayed at their open-loop values. Inverting the
# per-rail bit test moves the call to the rails without CPR (whose DPC would assert on the
# missing work item) and keeps the interrupts of the CPR rails. CprFlags = 0 is unchanged.
patch_code(0x1400d42e8, (0x340000e9,), (0x350000e9,))     # cbz w9 -> cbnz w9

# ---- 11. BCL core idling starts released ----------------------------------------------------
# DAT_14011d94e is the PEP's battery current limit (BCL) state, 1 in the image. When the BCL
# device (ACPI\VEN_QCOM&DEV_2486) is created, FUN_14006b9f0 is called with it. With 1 it
# evaluates the ACPI method NPUR, which writes \_SB.AGR0._PUR (the Processor Aggregator), and
# acpipagr asks the kernel to idle as many cores as cluster 1 has (2). The kernel turns that
# into its logical processor idling cap, so at most 4 cores are ever unparked and the A53s
# take them all: the A57s never ran. The state is re-evaluated only in the BCL interrupt
# handler, so with no battery event the limit lasted the whole boot. Starting at 0 releases it
# at device creation; real BCL threshold events still set it.
assert a64[o64(0x14011d94e)] == 1, 'BCL state byte'
w64(0x14011d94e, b'\0')

# ---- 5. base relocations (runs last, so it also covers 6 to 11) ---------------------------
# The tables hold absolute pointers to PLL configs, and the kernel always relocates
# drivers. Every 8-byte slot changed above must have a DIR64 relocation entry exactly
# when it now holds an in-image address: entries for slots that no longer hold a pointer
# become IMAGE_REL_BASED_ABSOLUTE no-ops (otherwise the load delta is added to config
# words), and are reused, page by page, for new pointers (otherwise those stay
# unrelocated). .reloc keeps its size.
pe = struct.unpack_from('<I', a64, 0x3c)[0]; opt = pe + 0x18
nsec, optsz = struct.unpack_from('<H', a64, pe + 6)[0], struct.unpack_from('<H', a64, pe + 0x14)[0]
base, image_size = struct.unpack_from('<Q', a64, opt + 0x18)[0], struct.unpack_from('<I', a64, opt + 0x38)[0]
secs = [struct.unpack_from('<IIII', a64, opt + optsz + 40 * i + 8) for i in range(nsec)]   # vsize, va, rsize, raw
def rva_off(rva):
    for vs, va, rs, raw in secs:
        if va <= rva < va + max(vs, rs): return raw + rva - va
def off_rva(o):
    for vs, va, rs, raw in secs:
        if raw <= o < raw + rs: return va + o - raw
reloc_rva, reloc_size = struct.unpack_from('<II', a64, opt + 0x70 + 5 * 8)
listed, at = {}, rva_off(reloc_rva)
while at < rva_off(reloc_rva) + reloc_size:
    page, block = struct.unpack_from('<II', a64, at)
    if not block: break
    for i in range(8, block, 2):
        e = struct.unpack_from('<H', a64, at + i)[0]
        if e >> 12 == 10: listed[page + (e & 0xfff)] = at + i
    at += block
pointer = lambda rva: base <= struct.unpack_from('<Q', a64, rva_off(rva))[0] < base + image_size
slots = sorted({off_rva(i) & ~7 for i in range(len(orig)) if orig[i] != a64[i] and off_rva(i) is not None})
stale = [r for r in slots if r in listed and not pointer(r)]
missing = [r for r in slots if r not in listed and pointer(r)]
free = {}
for r in stale:
    struct.pack_into('<H', a64, listed[r], r & 0xfff)
    free.setdefault(r & ~0xfff, []).append(listed[r])
for r in missing:
    assert free.get(r & ~0xfff), f'no spare relocation entry in the block of page {r & ~0xfff:#x} for {r:#x}'
    struct.pack_into('<H', a64, free[r & ~0xfff].pop(), 10 << 12 | (r & 0xfff))

# ---- PE checksum ---------------------------------------------------------------
pe = struct.unpack_from('<I', a64, 0x3c)[0]; cs_off = pe + 0x18 + 0x40
struct.pack_into('<I', a64, cs_off, 0)
s = 0
for i in range(0, len(a64) & ~1, 2):
    s += a64[i] | a64[i + 1] << 8; s = (s & 0xffff) + (s >> 16)
if len(a64) & 1: s += a64[-1]; s = (s & 0xffff) + (s >> 16)
struct.pack_into('<I', a64, cs_off, ((s & 0xffff) + (s >> 16)) + len(a64))

open(OUT, 'wb').write(a64)
print('\n'.join(report))
print(f"new PLL configs: {len(new_pll)} at", ', '.join(f"{v:#x}" for v in new_pll.values()))
print(f"CCI voltage table @ {cci_volt_va:#x}, A53 PVS table @ {a53_pvs_va:#x}")
print(f"code patches: {len(code)} instructions")
print(f"A53 DCVS targets: {struct.unpack_from('<2I', a64, o64(A53_DCVS_TARGETS_V1))} MHz")
print(f"relocations: {len(stale)} entries made no-ops, {len(missing)} new pointer entries")
print(f"CPR: {len(CPR_DATA)} data ranges from the 32-bit driver, hooks gated per domain, interrupts kept on CPR rails")
