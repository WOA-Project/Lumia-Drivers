"""Independent check: walk the patched arm64 driver the way its init code does and compare with the 32-bit 8992 driver."""
import struct,sys
B=""
o=open(sys.argv[1],'rb').read(); a=open(sys.argv[2],'rb').read(); n=open(sys.argv[3],'rb').read()
f64=lambda va:(va-0x14011a000+0x116800) if va>=0x14011a000 else (va-0x140001000+0x400)
f32=lambda va:va-0x4cb000+0xc6c00
U=lambda d,off,k:struct.unpack_from(f'<{k}I',d,off)
# pointers as the patched init code computes them
x9=0x1401290d0; x10=0x140127400
sel={'A53':dict(mux=x9+0x870,volt=x10+0x930,pvs=x9),'A57':dict(mux=0x14012a280,volt=x10+0xa80,pvs=x10+0x2c0),'CCI':dict(mux=x9+0xd10,volt=x9+0xd10-0x960,pvs=x10+0xe0)}
ok=True
def chk(c,msg):
    global ok
    if not c: ok=False; print("MISMATCH:",msg)
for nm,node in (('A53',0x4d80a8),('A57',0x4d811c),('CCI',0x4d8190)):
    w=U(a,f32(node),29); h32=U(a,f32(w[2]),15); h64=U(n,f64(sel[nm]['mux']),16)
    chk(h32[:2]==h64[:2] and h32[2:2+h32[1]+1]==h64[2:2+h32[1]+1],f"{nm} hdr")
    for k in range(h32[1]+1):
        r32=U(a,f32(w[2]+0x3c+k*0x44),17); r64=U(n,f64(sel[nm]['mux']+0x40+k*0x50),20)
        p64=struct.unpack_from('<Q',n,f64(sel[nm]['mux']+0x40+k*0x50)+0x30)[0]
        chk(r32[:3]==r64[:3],f"{nm} row{k} freq/src/div"); chk(r64[16]==k,f"{nm} idx")
        chk((max(r32[11],3),max(r32[12],3))==(r64[14],r64[15]),f"{nm} row{k} vreg")
        if r32[10]: chk(p64 and U(a,f32(r32[10]),16)==U(n,f64(p64),16) and U(n,f64(p64),18)[16:]==(0,0),f"{nm} row{k} pll")
        else: chk(p64==0,f"{nm} row{k} nopll")
    chk(U(n,f64(sel[nm]['mux']+0x40+(h32[1]+1)*0x50),20)==(0,)*20,f"{nm} mux terminator")
    k=0
    while True:
        v32=U(a,f32(w[3]+k*28),7); v64=U(n,f64(sel[nm]['volt']+k*28),7)
        exp=v32 if v32[3]!=0 else v32[:3]+(1,)+v32[4:]
        chk(exp==v64,f"{nm} volt{k} {v32} {v64}"); k+=1
        if v32[3]==4: break
    chk(k==h32[1]+2,f"{nm} volt count")
    k=0
    while True:
        p32=U(a,f32(w[28]+k*28),7) if w[28] else (0,)*7; p64=U(n,f64(sel[nm]['pvs']+k*28),7)
        chk(p32==p64,f"{nm} pvs{k}"); k+=1
        if p32[0]==0: break
    print(nm,"levels",h32[1]+1,"pvs records",k)
# A53 CPU DCVS targets: the 8994 DCVS needs both among the A53 levels on chips >= v1.0
chk(U(n,f64(0x14011a670),2)==(460,787),"A53 DCVS targets")
# A57 thermal cap released when thermal mode 1 goes off; A57 performance domain of 2
chk(U(n,f64(0x140038cec),15)==(0xf9400fa8,0xf9400108,0x394043a9,0x350000a9,0xb900b11f,0x12800009,0xb9009909,0x1400000f,
                               0xb940d109,0xb900b109,0xb94027aa,0x6b09015f,0x54000149,0xb90027a9,0x14000008)
    and U(n,f64(0x140038d28),7)==(0xd503201f,)*7,"A57 thermal cap release")
chk(U(n,f64(0x14000760c),4)==(0xb9402bea,0x52800088,0x4b0a0508,0xb9000528),"A57 domain members")
# CPR: 8992 fuse maps, adjustment rows and speed-bin fields; hooks gated per domain; interrupts kept on CPR rails
CPR=((0x14016fd40,0x294,0x4feae0),(0x14016ebc0,0x294,0x4fe348),(0x140170010,0x4c0,0x4fed78),(0x14016f880,0x4c0,0x4fe620),(0x140170548,0x50,0x4ff2b0))
for va,size,src in CPR: chk(n[f64(va):f64(va)+size]==a[f32(src):f32(src)+size],f"CPR data at {va:#x}")
chk(all(U(n,f64(va),1)==(0xf9403668,) for va in (0x14007a0ac,0x14007a0d8,0x14007a260)),"CPR hook gates")
chk(U(n,f64(0x1400d42e8),1)==(0x350000e9,),"CPR interrupt on CPR rails")
chk(n[f64(0x14011d94e)]==0 and o[f64(0x14011d94e)]==1,"BCL state starts released")
# base relocations: a changed 8-byte slot has a DIR64 entry exactly when it holds an in-image address
pe=struct.unpack_from('<I',n,0x3c)[0]; op=pe+0x18; osz=struct.unpack_from('<H',n,pe+0x14)[0]
img=struct.unpack_from('<Q',n,op+0x18)[0]; isz=struct.unpack_from('<I',n,op+0x38)[0]
sec=[struct.unpack_from('<IIII',n,op+osz+40*i+8) for i in range(struct.unpack_from('<H',n,pe+6)[0])]
ro=lambda r:next(raw+r-va for vs,va,rs,raw in sec if va<=r<va+max(vs,rs))
orva=lambda x:next((va+x-raw for vs,va,rs,raw in sec if raw<=x<raw+rs),None)
rr,rs=struct.unpack_from('<II',n,op+0x70+5*8); at=ro(rr); dir64=set()
while at<ro(rr)+rs:
    pg,bl=struct.unpack_from('<II',n,at)
    if not bl: break
    dir64|={pg+(e&0xfff) for e in (struct.unpack_from('<H',n,at+i)[0] for i in range(8,bl,2)) if e>>12==10}
    at+=bl
relsec=(ro(rr),ro(rr)+rs)
slots={orva(i)&~7 for i in range(min(len(o),len(n))) if o[i]!=n[i] and orva(i) is not None and not relsec[0]<=i<relsec[1]}
for s in sorted(slots):
    isptr=img<=struct.unpack_from('<Q',n,ro(s))[0]<img+isz
    chk(isptr==(s in dir64),f"relocation at {img+s:#x}: {'pointer without' if isptr else 'non-pointer with'} a DIR64 entry")
# everything changed must lie inside the regions we meant to touch
allowed=[(0x140127400,0x1401274a8),(0x1401274e0,0x140127588),(0x1401276c0,0x1401277a0),(0x140127d30,0x140127e80),(0x140127e80,0x140128024),
         (0x1401290d0,0x14012923c),(0x140129240,0x140129640),(0x140129940,0x140129cf0),(0x140129de0,0x14012a0a0),(0x14012a280,0x14012a720),
         (0x140075b80,0x140075d5c),(0x140075ff0,0x14007602c),(0x14011a674,0x14011a678),
         (0x140038cec,0x140038d44),(0x14000760c,0x14000761c),
         *((va,va+size) for va,size,_ in CPR),(0x14007a0ac,0x14007a0b0),(0x14007a0d8,0x14007a0dc),(0x14007a260,0x14007a264),(0x1400d42e8,0x1400d42ec),(0x14011d94e,0x14011d94f)]
ranges=[(f64(s),f64(e)) for s,e in allowed]+[relsec]
pe=struct.unpack_from('<I',o,0x3c)[0]; cs=pe+0x58
bad=[i for i in range(len(o)) if o[i]!=n[i] and not any(s<=i<e for s,e in ranges) and not cs<=i<cs+4]
chk(not bad and len(o)==len(n),f"stray changes at {[hex(x) for x in bad[:10]]}")
print("changed bytes:",sum(1 for i in range(len(o)) if o[i]!=n[i]),"of",len(o))
print("RESULT:", "all checks passed" if ok else "FAILED")
