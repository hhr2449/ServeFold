"""Check end-to-end connector observations and distinguish stream from injection time."""
from pathlib import Path
import sys
from estimate20 import unpack, stamp, store, digest


def inspect(src, dst):
    d = unpack(src)
    ids = d['done']['aliases']
    assert len(set(ids)) == 2
    for dev, role in zip(ids, 'PD'):
        assert d[role+'-meta']['alias'] == dev and d[role+'-meta']['uuid_verified']
    payload = d['packets']
    records = {}
    for key in ('solo', 'pair'):
        rows = []
        for i, packet in enumerate(payload):
            tx, rx = ([x for x in d[role+'-links'] if x['arm']==key and x['id']==i][0] for role in 'PD')
            data = d[f'{key}-{i}']
            p, r = packet['inference'], data['inference']
            assert data['payload_digest'] == packet['digest']
            size = sum(z for _, z in packet['layers'])
            assert size == tx['nbytes'] == rx['nbytes'] == packet['nbytes'] and len(packet['layers']) == 36
            assert p['end'] <= tx['start'] <= rx['end'] <= data['start'] <= data['verified'] <= data['published'] <= r['start']
            n = p['prompt'] - 2
            assert p['steps'][0]['grants'][0][1:] == [n+2, 0] and r['steps'][0]['grants'][0][1:] == [2, n]
            load, = r['loads']
            assert load['slots'] == [n] and r['start'] <= load['start'] <= load['registered'] <= r['replies'][0]['at']
            assert p['free_end'] == r['free_end'] == 288
            assert p['replies'][0]['ids'] == r['replies'][0]['ids']
            assert r['replies'][-1]['ids'] == d[f'solo-{i}']['inference']['replies'][-1]['ids']
            span = rx['end'] - tx['start']
            dst_row = dict(id=i, tokens=n, nbytes=size, send=tx['start'], received=rx['end'],
                           sendall_ns=tx['end']-tx['start'], recv_wait_ns=rx['end']-rx['start'],
                           transfer_ns=span, payload_GB_s=size/span, p_step_ns=p['end']-p['start'],
                           post_receive_wait_ns=data['start']-rx['end'], verify_ns=data['verified']-data['start'],
                           stage_ns=data['published']-data['verified'], injection_ns=load['registered']-load['start'],
                           recv_to_registered_ns=load['registered']-rx['end'], d_ttft_ns=r['replies'][0]['at']-r['start'],
                           send_to_last_ns=r['replies'][-1]['at']-tx['start'])
            rows.append(dst_row)
            print(key, i, n, size, *(round(dst_row[k]/1e6,3) for k in
                  ('sendall_ns','transfer_ns','post_receive_wait_ns','injection_ns','d_ttft_ns','send_to_last_ns')))
        overlap = max(0, min(x['received'] for x in rows)-max(x['send'] for x in rows))
        assert (overlap>0) == (key=='pair')
        elapsed = sum(x['transfer_ns'] for x in rows) - overlap
        records[key] = dict(transfers=rows, overlap_ns=overlap, elapsed_ns=elapsed,
                            payload_GB_s=sum(x['nbytes'] for x in rows)/elapsed)
        print(key, overlap, elapsed, records[key]['payload_GB_s'])
    store(dst, dict(archive=digest(src), generated=stamp(), aliases=ids, results=records))


if __name__ == '__main__':
    inspect(*map(Path, sys.argv[1:]))
