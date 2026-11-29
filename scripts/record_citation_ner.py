#!/usr/bin/env python3
"""Annotate audit rows with the pinned production NER, with resumable shards.

Uses the original gpu-server prediction/serialization code and the production
normalizer. Supply the pinned source checkouts and extracted models-v1 packages.
CPU is supported. This does not send text to an external NER service.
"""
import argparse
import gzip
import hashlib
import json
import os
from pathlib import Path
import sys


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--rows',required=True,type=Path)
    p.add_argument('--sefaria-project',required=True,type=Path)
    p.add_argument('--gpu-server',required=True,type=Path)
    p.add_argument('--models',required=True,type=Path)
    p.add_argument('--output',required=True,type=Path)
    p.add_argument('--checkpoint-dir',required=True,type=Path)
    p.add_argument('--shard',default='0/1')
    args=p.parse_args()
    shard,shards=map(int,args.shard.split('/'))
    if not 0<=shard<shards:p.error('expected 0 <= N < M')
    os.environ.setdefault('OMP_NUM_THREADS','1')
    os.environ.setdefault('OPENBLAS_NUM_THREADS','1')
    sys.path[:0]=[str(args.sefaria_project.resolve()),str(args.gpu_server.resolve()/'app')]
    from named_entity_recognizer import SpacyNER
    from app_helper import make_bulk_recognize_entities_output
    from sefaria.helper.normalization import NormalizerComposer

    # Verify wheel bytes before loading their extracted model directories.
    wheel_hashes={}
    for name in ('he_ref_ner','he_subref_ner'):
        wheel=next(args.models.glob(name+'-*.whl'))
        wheel_hashes[wheel.name]=hashlib.sha256(wheel.read_bytes()).hexdigest()
    expected={name:digest for digest,name in
              (line.split() for line in (args.models/'EXPECTED_SHA256.txt').read_text().splitlines() if line.strip())}
    assert all(expected[name]==digest for name,digest in wheel_hashes.items()),'model wheel hash mismatch'
    models=[SpacyNER(str(next((args.models/(name+'_pkg')/name).glob(name+'-*'))))
            for name in ('he_ref_ner','he_subref_ner')]
    normalizer=NormalizerComposer(['unidecode','fn-marker','html','double-space','maqaf','cantillation'])
    rows=json.loads(gzip.decompress(args.rows.read_bytes()))[shard::shards]
    args.checkpoint_dir.mkdir(parents=True,exist_ok=True)
    result=[]
    for at in range(0,len(rows),40):
        batch=rows[at:at+40]
        identity=hashlib.sha256(json.dumps(dict(models=wheel_hashes,rows=batch),
                                ensure_ascii=False,sort_keys=True).encode()).hexdigest()
        checkpoint=args.checkpoint_dir/(identity+'.json.gz')
        texts=[normalizer.normalize(row['content']) for row in batch]
        if checkpoint.exists():
            saved=json.loads(gzip.decompress(checkpoint.read_bytes()))
            assert saved['identity']==identity
            ner=saved['ner']
        else:
            ner=make_bulk_recognize_entities_output(texts,*models)['results']
            saved=dict(identity=identity,ner=ner)
            tmp=checkpoint.with_suffix('.tmp')
            tmp.write_bytes(gzip.compress(json.dumps(saved,ensure_ascii=False).encode(),mtime=0))
            tmp.replace(checkpoint)
        assert len(ner)==len(batch)
        result.extend(dict(row,normalized=text,ner=entities) for row,text,entities in zip(batch,texts,ner))
    args.output.parent.mkdir(parents=True,exist_ok=True)
    args.output.write_bytes(gzip.compress(json.dumps(result,ensure_ascii=False).encode(),mtime=0))
    print('NER_COMPLETE',args.shard,len(result),flush=True)


if __name__=='__main__':main()
