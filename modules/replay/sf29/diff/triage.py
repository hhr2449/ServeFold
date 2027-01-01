"""Cross-check three stored receipts. No engine calls or majority verdict."""
from .report import compare, _order


def triage(native, fast, release, *, case=None, level='audit', decisions=None,
           require_identity=True):
    """Name the separating boundary only for three fully observed pairs.

    Each decision, when supplied, belongs to the corresponding positional
    receipt. For unstamped direct engine results require an explicit opt-in.
    """
    if decisions is not None and (not isinstance(decisions,(tuple,list)) or len(decisions) != 3):
        raise ValueError('expected decisions in native, fast, release order')
    records = (native, fast, release)
    names = ('native','fast','release')
    comparisons = {}
    agreeing = []
    events = []
    complete = True
    for i, j in ((0,1),(0,2),(1,2)):
        label = names[i] + '_' + names[j]
        decision_pair = None if decisions is None else (decisions[i],decisions[j])
        report = compare(records[i], records[j], level=level, decisions=decision_pair,
                         require_identity=require_identity, case=case)
        comparisons[label] = report
        if report['status'] not in ('equal','different') or report['missing']:
            complete = False
        if report['status'] == 'equal':
            agreeing.append(label)
        if report['status'] == 'different':
            events.append(dict(report['first'], pair=label))
    if not complete:
        pattern = 'insufficient'
    elif len(agreeing) == 3:
        pattern = 'all_match'
    elif len(agreeing) == 1:
        pattern = 'only_' + agreeing[0] + '_match'
    elif not agreeing:
        pattern = 'all_pairs_differ'
    else:
        # An extension may be visible only in one pair, e.g. victim sets.
        pattern = 'unequal_observation_scope'
    return dict(pattern=pattern, first=min(events, key=_order, default=None),
                pairs=comparisons)
