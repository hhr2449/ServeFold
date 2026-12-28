"""Optional receiver for a pre-registered independent P-release stream.
No simulator state, event logs, results or policy assignments at the current cut.
"""
from dataclasses import asdict, dataclass, is_dataclass
from types import MappingProxyType

VIEW = {"dispatch_id","id","attempt","tenant","model","prompt","send_ns","sample_ns","offered"}
CUT = ("dispatch_id","id","attempt","send_ns","sample_ns")
CHANNEL = {"stream_id","source","kind","worker"}
DECLARED = CHANNEL | {"registered_ns","cost_nano","passive","moves_time","contends"}
DELIVERY = CHANNEL | {"covered_ns","received_ns","receive_seq"}
PAYLOAD = {"unlock_ack":{"released_dispatch_id"}, "complete":{"released_total","through_dispatch_id"}}


def _natural(n):
    return type(n) is int and n >= 0


def _name(s):
    return isinstance(s,str) and bool(s.strip())


def _refuse(reason):
    return dict(status="refused",reason=reason,reading=None)


def _view_key(view):
    return (*(view[k] for k in CUT),view["tenant"],view["model"],view["prompt"],
            tuple(tuple(item) for item in view["offered"]))


@dataclass(frozen=True)
class _Delivery:
    prefix_id: str
    view_key: tuple
    proposal_seq: int
    assigned_total: int
    packet: MappingProxyType


def bind(snapshot, confirmed, packet, *, proposal_seq):
    """Receiver-side join. confirmed contains only earlier accepted callbacks.
    The transmitter does not know the next dispatch, score or override.
    """
    from sf_cut06 import from_prefix
    history = tuple(confirmed)
    rebuilt = from_prefix(history,snapshot["view"],period_ns=snapshot["period_ns"],
                          delay_ns=snapshot["delay_ns"],workers=len(snapshot["tail_before_ns"]))
    if rebuilt != snapshot:
        raise ValueError("different residual history, cut or proposal frame")
    if not isinstance(packet,dict) or not isinstance(packet.get("kind"),str) or packet["kind"] not in PAYLOAD:
        raise ValueError("unknown independent P packet")
    kind = packet["kind"]
    if packet.keys()!=DELIVERY | PAYLOAD[kind]:
        raise ValueError("unexpected P packet fields")
    worker = packet["worker"]
    if kind=="unlock_ack":
        j = packet["released_dispatch_id"]
        if not _natural(j) or j>=len(history) or history[j][2]!=worker:
            raise ValueError("unlock does not belong to a prior actual assignment on this P")
        prior = history[j][0]
        at = prior.send_ns if is_dataclass(prior) else prior["send_ns"]
        if not _natural(packet["covered_ns"]) or packet["covered_ns"]<at:
            raise ValueError("P release predates actual assignment")
    return _Delivery(snapshot["prefix_id"],_view_key(snapshot["view"]),proposal_seq,
                     sum(actual==worker for _,_,actual in history),MappingProxyType(dict(packet)))


def observe(view, *, prefix_id, worker, declaration=None, report=None):
    """Check one controller-bound delivery. Missing packets never imply zero."""
    if report is None:
        return dict(status="absent",reason="no_independent_delivery",reading=None)
    if not isinstance(declaration,dict) or declaration.keys()!=DECLARED:
        return _refuse("unregistered_channel")
    if is_dataclass(view):
        view = asdict(view)
    if not isinstance(view,dict) or view.keys()!=VIEW or not _name(prefix_id):
        return _refuse("expected_public_view")
    if not isinstance(report,_Delivery):
        return _refuse("unbound_delivery")
    fields = {k:view[k] for k in CUT}
    if (report.prefix_id!=prefix_id or report.view_key!=_view_key(view) or
            not all(_natural(n) for n in fields.values())):
        return _refuse("different_prefix_or_cut")
    kind = declaration["kind"]
    msg = report.packet
    if (not _name(declaration["source"]) or not _name(declaration["stream_id"]) or
            any(msg[k]!=declaration[k] for k in CHANNEL) or
            not all(_natural(p) for p in (worker,msg["worker"],declaration["worker"])) or
            worker!=msg["worker"]):
        return _refuse("wrong_source_worker_or_packet")
    if not _natural(declaration["cost_nano"]):
        return _refuse("unknown_observation_cost")
    if (declaration["passive"] is not True or declaration["moves_time"] is not False or
            declaration["contends"] is not False):
        return _refuse("observation_changes_cut")
    registered = declaration["registered_ns"]
    covered,received = msg["covered_ns"],msg["received_ns"]
    sent,watermark = view["send_ns"],view["sample_ns"]
    before,now = msg["receive_seq"],report.proposal_seq
    if (not all(_natural(x) for x in (registered,covered,received,before,now)) or
            not registered<=covered<=received<=sent or watermark>sent or before>=now):
        return _refuse("wrong_time_or_receiver_order")

    offered = dict(view["offered"])
    if worker not in offered or len(offered)!=len(view["offered"]):
        return _refuse("worker_not_uniquely_offered")
    visible,total,j = offered[worker],report.assigned_total,view["dispatch_id"]
    if not _natural(visible) or not _natural(total) or not visible<=total<=j:
        return _refuse("inconsistent_admission_prefix")
    if kind=="unlock_ack":
        prior = msg["released_dispatch_id"]
        if not _natural(prior) or prior>=j or not watermark<covered or visible!=1:
            return _refuse("positive_ack_is_not_an_exact_count")
        value = 1
    else:
        # Count all committed assignments on this P, including earlier calls at send_ns.
        # The registered receiver serializes P-release updates, fences and proposals.
        # A later release at the same timestamp would make an older zero stale.
        released = msg["released_total"]
        if (covered!=sent or before+1!=now or not _natural(released) or
                type(msg["through_dispatch_id"]) is not int or
                msg["through_dispatch_id"]!=j-1):
            return _refuse("incomplete_current_report")
        value = released - (total-visible)
        if not 0<=value<=visible or (watermark==sent and value):
            return _refuse("conflicting_release_count")
    record = dict(**fields,prefix_id=prefix_id,worker=worker,kind=kind,source=msg["source"],
                  covered_ns=covered,received_ns=received,before_proposal=True,
                  passive=True,contends=False,moves_time=False,
                  cost_nano=declaration["cost_nano"],value=value)
    return dict(status="available",reason="independent_p_release",reading=record)
