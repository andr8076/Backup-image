#!/usr/bin/env python3
"""Experimental GPU match finder. libzstd entropy-codes ordinary Zstd frames."""
import ctypes as C
import ctypes.util
import json
import sys

KERNEL = r"""
uint hash4(__global const uchar *s, uint p) {
    uint v = ((uint)s[p]) | ((uint)s[p+1]<<8) | ((uint)s[p+2]<<16) | ((uint)s[p+3]<<24);
    return (v*2654435761U)>>22;
}
__kernel void index_matches(__global const uchar *s, uint n, __global int *table) {
    uint p=get_global_id(0);
    if(p+3<n) atomic_max((volatile __global int *)&table[(p/4096)*1024+hash4(s,p)],(int)p);
}
uint match(__global const uchar *s,uint n,uint p,uint q) {
    uint k=0, limit=min((uint)128,n-p);
    if(q>=p || limit<4 || s[p]!=s[q] || s[p+1]!=s[q+1] ||
       s[p+2]!=s[q+2] || s[p+3]!=s[q+3]) return 0;
    for(k=4;k<limit && s[p+k]==s[q+k];k++) {}
    return k;
}
__kernel void find_matches(__global const uchar *s,uint n,__global const int *table,__global uint *out) {
    uint p=get_global_id(0),best=0,off=0;
    if(p+3<n) {
        for(uint d=1;d<=16 && d<=p;d++) {
            uint m=match(s,n,p,p-d);
            if(m>best){best=m;off=d;}
            if(best==128) break;
        }
        for(uint d=32;d<=65536 && d<=p && best<128;d*=2) {
            uint m=match(s,n,p,p-d);
            if(m>best){best=m;off=d;}
        }
        uint h=hash4(s,p),seg=p/4096;
        for(uint d=1;d<=16 && d<=seg && best<128;d*=2) {
            int q=table[(seg-d)*1024+h];
            if(q>=0 && (uint)q<p) {
                uint m=match(s,n,p,(uint)q);
                if(m>best){best=m;off=p-(uint)q;}
            }
        }
    }
    out[p*2]=off;out[p*2+1]=best;
}
"""
VENDORS = {0x1002, 0x8086, 0x10DE}


def devices():
    import pyopencl as cl
    try:
        platforms = cl.get_platforms()
    except cl.Error:
        return
    for pi, platform in enumerate(platforms):
        try:
            candidates = platform.get_devices(device_type=cl.device_type.GPU)
        except cl.Error:
            continue
        for di, dev in enumerate(candidates):
            if dev.vendor_id in VENDORS and dev.available and dev.compiler_available:
                yield f"{pi}:{di}", dev


def pci_address(dev):
    if "cl_khr_pci_bus_info" in dev.extensions.split():
        try:
            lib = C.CDLL(C.util.find_library("OpenCL") or "libOpenCL.so.1")
            fn = lib.clGetDeviceInfo
            fn.argtypes = [C.c_void_p, C.c_uint, C.c_size_t, C.c_void_p, C.c_void_p]
            fn.restype = C.c_int
            val = (C.c_uint*4)()
            if fn(dev.int_ptr, 0x410F, C.sizeof(val), C.byref(val), None) == 0:
                domain,bus,slot,function = val
                return f"{domain:04x}:{bus:02x}:{slot:02x}.{function:x}"
        except (OSError, AttributeError, TypeError, ValueError):
            pass
    return ""


def inventory():
    return [dict(selector=selector,vendor=f"0x{dev.vendor_id:04x}",
                 name=dev.name.strip(),pci=pci_address(dev)) for selector,dev in devices()]


class Sequence(C.Structure):
    _fields_ = [(name,C.c_uint) for name in ("offset","litLength","matchLength","rep")]


class Zstd:
    def __init__(self):
        self.lib = lib = C.CDLL(C.util.find_library("zstd") or "libzstd.so.1")
        for name,result,args in (
            ("ZSTD_createCCtx",C.c_void_p,[]),
            ("ZSTD_freeCCtx",C.c_size_t,[C.c_void_p]),
            ("ZSTD_compressBound",C.c_size_t,[C.c_size_t]),
            ("ZSTD_isError",C.c_uint,[C.c_size_t]),
            ("ZSTD_getErrorName",C.c_char_p,[C.c_size_t]),
            ("ZSTD_compressSequences",C.c_size_t,
             [C.c_void_p,C.c_void_p,C.c_size_t,C.POINTER(Sequence),C.c_size_t,C.c_void_p,C.c_size_t]),
        ):
            f=getattr(lib,name)
            f.restype,f.argtypes=result,args
        self.ctx=lib.ZSTD_createCCtx()
        if not self.ctx:
            raise RuntimeError("Cannot create Zstandard encoder")

    def close(self):
        if self.ctx:
            self.lib.ZSTD_freeCCtx(self.ctx)
            self.ctx=None

    def encode(self,data,matches):
        import numpy as np
        seq=[]
        p=anchor=0
        for pos in np.flatnonzero(matches[:,1]>=4):
            pos=int(pos)
            if pos<p:
                continue
            offset,length=map(int,matches[pos])
            if not (0<offset<=pos and 4<=length<=len(data)-pos):
                raise RuntimeError("Invalid GPU match")
            if data[pos:pos+length]!=data[pos-offset:pos-offset+length]:
                raise RuntimeError("GPU provided incorrect match")
            seq.append(Sequence(offset,pos-anchor,length,0))
            p=anchor=pos+length
        arr=(Sequence*len(seq))(*seq)
        dest=C.create_string_buffer(self.lib.ZSTD_compressBound(len(data)))
        src=C.create_string_buffer(data)
        n=self.lib.ZSTD_compressSequences(self.ctx,dest,len(dest),arr,len(arr),src,len(data))
        if self.lib.ZSTD_isError(n):
            raise RuntimeError(self.lib.ZSTD_getErrorName(n).decode())
        return dest.raw[:n]


def encode(selector,vendor,name,pci):
    import numpy as np
    import pyopencl as cl
    dev=dict(devices()).get(selector)
    if dev is None or f"0x{dev.vendor_id:04x}"!=vendor or dev.name.strip()!=name or pci_address(dev)!=pci:
        raise RuntimeError("OpenCL device identity changed")
    ctx=cl.Context([dev])
    queue=cl.CommandQueue(ctx)
    prog=cl.Program(ctx,KERNEL).build()
    index,find=prog.index_matches,prog.find_matches
    flags=cl.mem_flags
    zstd=Zstd()
    try:
        while data:=sys.stdin.buffer.read(1024*1024):
            n=len(data)
            src=cl.Buffer(ctx,flags.READ_ONLY|flags.COPY_HOST_PTR,hostbuf=np.frombuffer(data,dtype=np.uint8))
            table=cl.Buffer(ctx,flags.READ_WRITE,((n+4095)//4096)*1024*4)
            out=cl.Buffer(ctx,flags.WRITE_ONLY,n*8)
            cl.enqueue_fill_buffer(queue,table,np.int32(-1),0,table.size)
            index(queue,(n,),None,src,np.uint32(n),table)
            find(queue,(n,),None,src,np.uint32(n),table,out)
            matches=np.empty((n,2),dtype=np.uint32)
            cl.enqueue_copy(queue,matches,out).wait()
            sys.stdout.buffer.write(zstd.encode(data,matches))
    finally:
        zstd.close()


if __name__=="__main__":
    if sys.argv[1:]==["--list"]:
        print(json.dumps(inventory()))
    elif len(sys.argv)==6 and sys.argv[1]=="--encode":
        encode(*sys.argv[2:])
    else:
        raise SystemExit("Internal OpenCL helper: --list or --encode SELECTOR VENDOR NAME PCI")
