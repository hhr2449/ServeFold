"""G5: two vLLM workers, a synchronous connector and private loopback data paths."""
import hashlib
import multiprocessing as mp
import os
import socket
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter_ns as now

from worker20 import resolve, save

LENGTHS = (258, 514)
GROUPS = ((0,), (1,), (0, 1))


def digest(b):
    return hashlib.sha256(b).hexdigest()


def stream():
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
        listener.bind(('127.0.0.1', 0))
        listener.listen(1)
        sender = socket.create_connection(listener.getsockname(), timeout=60)
        receiver, _ = listener.accept()
        receiver.settimeout(60)
        assert sender.getsockname() == receiver.getpeername()
        return sender, receiver


def transfer(role, sock, item, barrier, size):
    # Re-establish Python's timeout after spawn transfers a nonblocking fd.
    sock.settimeout(60)
    view = memoryview(item)
    barrier.wait(120)
    start = now()
    if role == 'P':
        sock.sendall(view)
    else:
        pos = 0
        while pos < size:
            count = sock.recv_into(view[pos:])
            if not count:
                raise EOFError('short KV payload')
            pos += count
    end = now()
    return dict(start=start, end=end, nbytes=size)


class Stage:
    def __init__(self, role, alias, root):
        t = now()
        uuid, _, _ = resolve(alias)
        os.environ['VLLM_ENABLE_V1_MULTIPROCESSING'] = '0'
        import torch
        import vllm
        from vllm.config import KVTransferConfig
        from vllm.distributed.kv_transfer.kv_connector.v1.example_connector import ExampleConnector, gpu_sync_allowed
        assert torch.cuda.device_count() == 1
        assert str(torch.cuda.get_device_properties(0).uuid).lower().removeprefix('gpu-') == uuid.lower().removeprefix('gpu-')
        self.role = role
        self.root = root
        self.visible = root / 'published'
        self.visible.mkdir()
        self.torch = torch
        self.sampling = vllm.SamplingParams
        self.loads = []
        original = ExampleConnector.start_load_kv
        def observe(connector, *args, **kwargs):
            meta = connector._get_connector_metadata()
            request_sizes = [len(r.slot_mapping) for r in meta.requests if not r.is_store]
            start = now()
            result = original(connector, *args, **kwargs)
            if request_sizes:
                with gpu_sync_allowed():
                    torch.cuda.synchronize()
                self.loads.append(dict(start=start, registered=now(), slots=request_sizes))
            return result
        ExampleConnector.start_load_kv = observe
        transfer_config = KVTransferConfig(kv_connector='ExampleConnector', kv_role='kv_both',
            kv_connector_extra_config={'shared_storage_path':str(self.visible)})
        args = dict(model=os.environ['SF20_MODEL'], dtype='bfloat16', skip_tokenizer_init=True,
            enforce_eager=True, max_model_len=1024, max_num_seqs=1, max_num_batched_tokens=768,
            enable_chunked_prefill=True, enable_prefix_caching=True, block_size=16,
            num_gpu_blocks_override=289, async_scheduling=False, scheduler_reserve_full_isl=True,
            watermark=0.0, disable_log_stats=True, seed=510, tensor_parallel_size=1)
        self.llm = vllm.LLM(**args, kv_transfer_config=transfer_config)
        self.engine = self.llm.llm_engine
        sched = self.engine.engine_core.engine_core.scheduler
        self.cache = sched.kv_cache_manager
        self.free = self.cache.block_pool.get_num_free_blocks
        assert self.free() == 288
        self.meta = dict(alias=alias, role=role, cfg=args, init_ns=now()-t, torch=torch.__version__,
                         vllm=vllm.__version__, pid=os.getpid(), uuid_verified=True)
        schedule = sched.schedule
        def trace(*args, **kwargs):
            x = schedule(*args, **kwargs)
            self.steps.append(dict(at=now(), grants=[[rid, count, sched.requests[rid].num_computed_tokens-count]
                for rid, count in x.num_scheduled_tokens.items()], free=self.free()))
            return x
        sched.schedule = trace

    def run(self, stage, i):
        assert self.cache.reset_prefix_cache() and self.free() == 288
        count = 1 if self.role == 'P' else 4
        self.steps = []
        self.loads = []
        n = LENGTHS[i]
        tokens = [9000 + 2048*i + j for j in range(n)]
        params = self.sampling(ignore_eos=True, max_tokens=count, temperature=0.0, detokenize=False)
        begin = now()
        self.engine.add_request(f'{stage}-{i}', dict(prompt_token_ids=tokens), params)
        replies = []
        while self.engine.has_unfinished_requests():
            for out in self.engine.step():
                replies.append(dict(at=now(), ids=list(out.outputs[0].token_ids)))
        self.torch.cuda.synchronize()
        assert self.free() == 288 and len(replies[-1]['ids']) == count
        assert self.steps[0]['grants'][0][1:] == ([n, 0] if count == 1 else [2, n-2])
        if count > 1:
            assert len(self.loads) == 1 and self.loads[0]['slots'] == [n-2]
            assert self.loads[0]['registered'] <= replies[0]['at']
        return dict(id=i, stage=stage, route='P->D', start=begin, steps=self.steps, loads=self.loads,
                    replies=replies, free_end=self.free(), end=now(), prompt=n)

    def pack(self, i):
        response = self.run('prefill', i)
        folder, = self.visible.iterdir()
        t = now()
        files = sorted(folder.glob('*.safetensors'))
        assert len(files) == 36
        buf = b''.join(p.read_bytes() for p in files)
        index = [(p.name, p.stat().st_size) for p in files]
        meta = dict(inference=response, key=folder.name, layers=index, nbytes=len(buf), digest=digest(buf))
        meta.update(pack_ns=now()-t)
        folder.rename(self.root/f'prefill-{i}')
        return buf, meta

    def inject(self, arm, i, buf, meta):
        start = now()
        assert digest(buf) == meta['digest']
        verified = now()
        staging = self.root/f'staged-{arm}-{i}'
        staging.mkdir()
        pos = 0
        for name, size in meta['layers']:
            with (staging/name).open('xb') as f:
                f.write(memoryview(buf)[pos:pos+size])
            pos += size
        assert pos == len(buf)
        ready = self.visible/meta['key']
        staging.rename(ready)
        published = now()
        result = self.run(arm, i)
        assert result['replies'][0]['ids'] == meta['inference']['replies'][0]['ids']
        ready.rename(self.root/f'consumed-{arm}-{i}')
        return dict(inference=result, start=start, verified=verified, published=published,
                    payload_digest=meta['digest'])


def worker(role, alias, pipes, link, barriers, out):
    with TemporaryDirectory(prefix='link-'+role+'-') as root:
        engine = Stage(role, alias, Path(root))
        save(out/f'{role}-meta.json', engine.meta)
        if role == 'P':
            pairs = [engine.pack(i) for i in range(2)]
            buf, header = zip(*pairs)
            save(out/'packets.json', header)
            link.send(header)
        else:
            header = link.recv()
        transfers = []
        for ids, barrier in zip(GROUPS, barriers):
            arm = 'pair' if len(ids) == 2 else 'solo'
            if role == 'D':
                buf = {i:bytearray(header[i]['nbytes']) for i in ids}
            with ThreadPoolExecutor(max_workers=len(ids)) as pool:
                futures = {i:pool.submit(transfer, role, pipes[i], buf[i], barrier, header[i]['nbytes']) for i in ids}
                for i, f in futures.items():
                    transfers.append(dict(arm=arm, id=i, **f.result()))
            if role == 'D':
                for i in ids:
                    result = engine.inject(arm, i, buf[i], header[i])
                    save(out/f'{arm}-{i}.json', result)
        save(out/f'{role}-links.json', transfers)
        for pipe in pipes:
            pipe.close()
        link.close()


def main(aliases, out):
    assert len(set(aliases)) == 2
    context = mp.get_context('spawn')
    senders, receivers = zip(stream(), stream())
    rx, tx = context.Pipe(duplex=False)
    barriers = [context.Barrier(2*len(ids)) for ids in GROUPS]
    jobs = [context.Process(target=worker, args=(role, alias, sockets, link, barriers, out))
            for role, alias, sockets, link in zip(('P','D'), aliases, (senders, receivers), (tx, rx))]
    from multiprocessing.connection import wait
    try:
        for p in jobs:
            p.start()
        for pipe in (*senders, *receivers, rx, tx):
            pipe.close()
        remaining = {p.sentinel:p for p in jobs}
        while remaining:
            for handle in wait(list(remaining)):
                p = remaining.pop(handle)
                p.join()
                if p.exitcode:
                    raise RuntimeError(f'worker exit {p.exitcode}')
    finally:
        for p in jobs:
            if p.is_alive():
                p.terminate()
            if p.pid:
                p.join()
    save(out/'done.json', dict(aliases=aliases, end=now(), source=digest(Path(__file__).read_bytes())))
    print('G5', aliases, GROUPS, flush=True)


if __name__ == '__main__':
    main(sys.argv[1:3], Path(sys.argv[3]))
