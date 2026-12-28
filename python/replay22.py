"""Single aggregated worker, online whole-model pricing for synchronous KVT1 grids."""
import ctypes as ct
import math
import os
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
METRICS = ("done","delivered","committed_prefill_tokens","hit_tokens","initial_hits",
           "preempt","finish_ns","steps","computed","skipped","queries_total",
           "sdk_calls_total","decode_calls_total","pages_total","clipped_total",
           "recovery_total","empty_forwards_total")
FIELDS = ("id","send","admit","first","finish","hit","preempt")
I = ct.c_int
W = ct.c_int64
Quote = ct.CFUNCTYPE(W,I,I,I,I,I)
Receive = ct.CFUNCTYPE(I,I,ct.POINTER(W),ct.POINTER(W))
Parts = ct.CFUNCTYPE(I,I,I,I,I,I,ct.POINTER(ct.c_double))


def run(path,n,grid,consume,*,fees=None,algorithm="dense",library=None):
    """consume(ordinal, little-endian i64 rows, counters) is called once per cell."""
    if sys.byteorder!="little":
        raise ValueError("expected a little-endian CPU")
    native={"native-direct":1,"native-hash":2,"native-dense":3,"native-factor":4,"native-span":5,"native-p":6,"native-both":7}.get(algorithm)
    if native and fees is None:
        raise ValueError("native FPM requires the pinned H200 manifest and parquet")
    factor=algorithm=="factor"
    if factor and fees is None:
        raise ValueError("factor needs the pinned whole-model SDK")
    kind=native or {"step":0,"hash":1,"dense":2,"factor":2,"wheel":3,
          "width":4,"budget":5,"cover":6,"wheelcover":7}[algorithm]
    if not native and kind>=3 and fees is not None:
        raise ValueError("fixed grid algorithms do not accept an FPM manifest")
    grid=list(grid)
    if not 0<n<=2147483647//7 or not grid or any(
            len(row)!=3 or any(type(x)!=int or not 0<x<=2147483647 for x in row) for row in grid):
        raise ValueError("expected positive batch, token budget, pages")
    items=(I*(3*len(grid)))(*(x for row in grid for x in row))
    lib=ct.CDLL(str(library or ROOT/"bin/libsfgrid22.so"))
    api=lib.sf_native22 if native else lib.sf_factor22 if factor else lib.sf_grid22
    api.argtypes=[ct.c_char_p,I,ct.c_char_p,I,I,ct.POINTER(I),ct.c_char_p if native else Parts if factor else Quote,Receive]
    names=METRICS+("mixed_calls_total","prefix_entries_total","hash_entries_total") if factor or native else METRICS
    if native:names+=("native_calls_total",)
    if native and native>=5:names+=("p_hits_total","p_fills_total","p_replaced_total","segments","segment_rounds_total")
    if not native and kind>=3:
        names+=("source_idx","peak_live","budget_floor","cap_limit",
                "physical_steps","physical_skipped","physical_cells_total","reused_cells_total",
                "cache_peak_bytes","cache_evictions_total","failed","dropped",
                "calendar_paid","calendar_revoked","shadow_reads","shadow_updates")
    api.restype=I
    errors=[]
    quote=Quote()
    manifest=None
    if fees is not None:
        import fees18
        manifest=Path(fees).resolve()
        if manifest.read_text(encoding="ascii").strip()!=fees18.HEADER:
            raise ValueError("expected the empty pinned H200 TP2 manifest")
    if fees is not None and not native:
        model=fees18.estimator(manifest.parent)
        @Quote
        def quote(np,p,pkv,nd,dkv):
            # Exceptions may never cross a ctypes callback.
            try:
                if not np:
                    ms=model.predict_decode_latency_total(nd,dkv)
                elif not nd:
                    ms=model.predict_prefill_latency_total(np,p,pkv)
                else:
                    ms=model.estimate_forward_pass_time_ms(fees18.metrics((np,p,pkv,nd,dkv)))
                if ms is None or not math.isfinite(ms) or ms<=0:
                    raise ValueError(f"invalid FPM quote at {(np,p,pkv,nd,dkv)}")
                return fees18.duration_ns(ms)
            except BaseException as exc:
                errors.append(exc)
                return -1
    if factor:
        import json
        @Parts
        def quote(np,p,pkv,nd,dkv,parts):
            try:
                if not np:
                    parts[1]=model.predict_decode_latency_total(nd,dkv)
                elif not nd:
                    parts[0]=model.predict_prefill_latency_total(np,p,pkv)
                else:
                    raw=model.estimate_forward_pass_detailed(fees18.metrics((np,p,pkv,nd,dkv)))
                    result=json.loads(raw)
                    rank,=result["ranks"]
                    a,b,d=rank["prefill_ms"],rank["decode_ms"],rank["marginal_decode_ms"]
                    if a+d!=result["latency_ms"] or d<0 or b<=0 or a<=0:
                        raise ValueError("unexpected whole-model FPM composition")
                    parts[0],parts[1],parts[2]=a,b,d
                return 0
            except BaseException as exc:
                errors.append(exc)
                return 1
    @Receive
    def receive(ordinal,rows,stats):
        try:
            consume(ordinal,ct.string_at(rows,7*8*n),dict(zip(names,stats[:len(names)])))
            return 0
        except BaseException as exc:
            errors.append(exc)
            return 1
    args=(os.fsencode(path),n,None if manifest is None else os.fsencode(manifest),kind,len(grid),items)
    if native:
        from tempfile import TemporaryDirectory
        from price_export22 import export
        with TemporaryDirectory(prefix="sf22-price-") as tmp:
            table=Path(tmp)/"table.bin"
            export(manifest.parent,table)
            rc=api(*args,os.fsencode(table),receive)
    else:
        rc=api(*args,quote,receive)
    if errors:
        raise errors[0]
    if rc:
        raise RuntimeError("grid22 failed, see native diagnostic")
