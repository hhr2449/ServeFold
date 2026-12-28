"""Integer single-hop calibration. No clock, simulator or filesystem dependency."""
from fractions import Fraction


def integer(value, low=0):
    # CSV uses decimal text. Never truncate a float or accept a bool as ns.
    if isinstance(value, str) and value.isascii() and value.isdecimal():
        value = int(value)
    if type(value) is not int or value < low:
        raise ValueError(f"expected integer >= {low}, got {value!r}")
    return value


def elapsed(page_bytes, size, price):
    setup, transfer = price
    return setup + (size * transfer + page_bytes - 1) // page_bytes


def normalize(row):
    """Normalize either exact R4 prices or closed integer time intervals."""
    kind, source = row["kind"], row["source"].strip()
    if kind not in ("synthetic", "observed", "estimated") or not source:
        raise ValueError("unknown kind or missing source")
    if row.get("ns") not in ("", None):
        if any(row.get(k) not in ("", None) for k in ("lo_ns", "hi_ns")):
            raise ValueError("use ns or lo_ns/hi_ns")
        lo = hi = integer(row["ns"])
    else:
        lo, hi = integer(row["lo_ns"]), integer(row["hi_ns"])
    if lo > hi:
        raise ValueError("reversed observation bounds")
    result = dict(link=str(integer(row["link"])), bytes=integer(row["bytes"], 1),
                  lo_ns=lo, hi_ns=hi, source=source, kind=kind,
                  scope=row.get("scope", "unspecified"))
    # Only use a separately certified setup interval. In particular, an
    # arbitrary hop's start minus ready can include time in a queue.
    if row.get("setup_lo_ns") not in (None,"") or row.get("setup_hi_ns") not in (None,""):
        a,b = integer(row["setup_lo_ns"]),integer(row["setup_hi_ns"])
        if a>b:
            raise ValueError("reversed setup bounds")
        result.update(setup_lo_ns=a,setup_hi_ns=b)
    return result


def accepts(d, price):
    """Exact membership even if materializing the full domain is too costly."""
    s, b = price
    s, b = integer(s), integer(b, 1)
    return all(r.get("setup_lo_ns",0) <= s <= r.get("setup_hi_ns",s)
               and r["lo_ns"] <= elapsed(d["page_bytes"], r["bytes"], (s,b)) <= r["hi_ns"]
               for r in d["samples"])


def domain(page_bytes, samples, *, max_totals=4096):
    """For one directed link, compactly store (s+b, first s, last s).

    Non-isolated evidence is retained but cannot constrain an unloaded hop.
    The work limit only changes representation, never the admissible prices.
    """
    page = integer(page_bytes, 1)
    rows = [normalize(r) for r in samples]
    if len({r["link"] for r in rows}) > 1:
        raise ValueError("one link per domain")
    used = [r for r in rows if r["scope"] == "isolated"]
    out = dict(page_bytes=page, samples=used,
               excluded=[r for r in rows if r["scope"] != "isolated"],
               bands=[], count=None)
    if not used:
        return dict(out, state="unknown", reason="no_isolated_samples")

    # Intersect certified setup and repeated sizes even for very wide
    # readings. A contradiction must not turn into a work-limit result.
    s_min = max(r.get("setup_lo_ns",0) for r in used)
    s_max = min(min(r.get("setup_hi_ns",r["hi_ns"]),
                    (r["hi_ns"]*page-r["bytes"])//page) for r in used)
    sizes = {}
    for r in used:
        n = r["bytes"]
        low,high = sizes.get(n,(0,r["hi_ns"]))
        sizes[n] = max(low,r["lo_ns"]),min(high,r["hi_ns"])
    if s_min > s_max or any(a>b for a,b in sizes.values()):
        return dict(out,state="conflict",reason="incompatible_bounds",count=0)
    # (lo-1)P < (P-N)s + Np <= hi P with p=s+b.
    first, last = s_min+1, None
    for n,(low,high) in sizes.items():
        lower_s,upper_s = sorted(((page-n)*s_min,(page-n)*s_max))
        first = max(first, ((low-1)*page-upper_s)//n + 1)
        upper = (high*page-lower_s)//n
        last = upper if last is None else min(last,upper)
    if last-first+1 > integer(max_totals, 1):
        return dict(out, state="unexpanded", total_bounds=[first, last],
                    reason="wide_total_interval")
    count = 0
    for p in range(first, last+1):
        lo, hi = s_min, min(s_max,p-1)
        for n,(low,high) in sizes.items():
            # After eliminating b=p-s, solve closed integer bounds on s.
            a = (low-1)*page + 1 - n*p
            z = high*page - n*p
            slope = page-n
            if slope < 0:
                slope, a, z = -slope, -z, -a
            if slope:
                lo = max(lo, -(-a // slope))
                hi = min(hi, z // slope)
            elif not a <= 0 <= z:
                hi = -1
            if lo > hi:
                break
        if lo <= hi:
            out["bands"].append([p, lo, hi])
            count += hi-lo+1
    if not count:
        return dict(out, state="conflict", reason="no_integer_price", count=0)
    return dict(out, state="unique" if count == 1 else "multiple", count=count)


def candidates(d):
    """Yield all feasible [setup, transfer] pairs. Never yield a partial list."""
    if d["count"] is None:
        raise ValueError(d["reason"])
    for total, low, high in d["bands"]:
        for s in range(low, high+1):
            yield s, total-s


def probe_interval(t, probe):
    """Exact endpoints. Use decimal strings or fractions for noninteger noise."""
    a = Fraction(str(probe.get("abs_ns", 0)))
    r = Fraction(str(probe.get("relative", 0)))
    if a < 0 or not 0 <= r < 1:
        raise ValueError("need nonnegative noise and relative < 1")
    delta = a + r*t
    return max(Fraction(0), t-delta), t+delta
