#!/usr/bin/env python3
"""Paired, real-resolver replay of lexically selected rows, using fixed recorded NER.

Rows are resolved independently with their exact source context. This is NOT a
complete-book ibid replay. Reports distinguish that scope from a full relink.
Use compare_citation_replay.py separately for complete affected books.
"""
import argparse
import collections
import gzip
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
import sys
import time

from compare_citation_replay import get_citation_linker, load_engine, validate_resolver_data


def main():
    # Both engines build the same large family of chapter/title regexes. Keep
    # their compiled patterns together during this paired audit; eviction only
    # changes runtime, never matching semantics.
    re._MAXCACHE=8192
    if hasattr(re,'_MAXCACHE2'):re._MAXCACHE2=4096
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--recorded-ner',required=True,type=Path)
    p.add_argument('--baseline-code',required=True,type=Path)
    p.add_argument('--candidate-code',required=True,type=Path)
    p.add_argument('--output',required=True,type=Path)
    p.add_argument('--snapshot',type=Path,help='Exact input snapshot, including source daf headings')
    p.add_argument('--no-feature-breakdown',action='store_true',
                   help='Compare the two supplied revisions without isolated feature variants')
    args=p.parse_args()
    source_manifest=args.recorded_ner.with_suffix('.source.json')
    if args.snapshot is None and source_manifest.exists():
        args.snapshot=Path(json.loads(source_manifest.read_text())['snapshot'])
    # Counterfactual link_books.py copies can live in an audit directory; both
    # revisions still use this checkout's unchanged supporting modules.
    sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
    sys.path.insert(0,str(args.candidate_code.resolve().parent))
    os.environ.setdefault('DJANGO_SETTINGS_MODULE','sefaria.settings')
    import django;django.setup()
    from sefaria.model import Ref,library

    resolver_data=validate_resolver_data()
    before=load_engine('paired_before',args.baseline_code)
    after=load_engine('paired_after',args.candidate_code)
    features={}
    for name in (() if args.no_feature_breakdown else ('chapters','rif','sages','verse_lists')):
        variant=load_engine('only_'+name,args.candidate_code)
        if name!='chapters':
            for function in ('explicit_chapter_dapim','_chapter_marker','chapter_quotation_clause'):
                setattr(variant,function,getattr(before,function))
            variant._CHAPTER_EDGE_RE=before._CHAPTER_EDGE_RE
        if name!='rif':variant.parenthesized_rif_daf=lambda *_a,**_k:None
        if name!='sages':variant._sage_argument_abbreviation=lambda *_a,**_k:False
        if name!='verse_lists':variant.split_shared_chapter_verses=lambda *_a,**_k:()
        features[name]=variant
    feature_counts={name:collections.Counter() for name in features}
    linker=get_citation_linker();ner=linker.get_ner()
    rows=json.loads(gzip.decompress(args.recorded_ner.read_bytes()))
    snapshot=sqlite3.connect(f'file:{args.snapshot.resolve()}?mode=ro',uri=True) if args.snapshot else None
    selected=collections.defaultdict(set)
    for row in rows:selected[row['source'],row['title']].add(row['index'])
    positions_cache={}
    position_inputs={}
    def source_positions(row):
        book=after.BookKey(row['source'],row['title'])
        if not after.placed_by_daf_headings(book):return None
        if snapshot is None:raise RuntimeError('pass --snapshot to retain the source book daf headings')
        key=row['source'],row['title']
        if key not in positions_cache:
            evidence=[]
            for li,text,ctx in snapshot.execute(
                    'SELECT line_index,content,context_ref FROM lines_snapshot '
                    'WHERE source_name=? AND canonical_he_title=? ORDER BY line_index',key):
                if after._HEADING_LINE_RE.fullmatch(text or ''):
                    evidence.append((li,text,ctx))
                elif li in selected[key]:evidence.append((li,'',ctx))
            positions_cache[key]=after.talmud_positions(book,evidence,Ref)
            position_inputs['/'.join(key)]=hashlib.sha256(
                json.dumps(evidence,ensure_ascii=False).encode()).hexdigest()
        return positions_cache[key]
    identity=dict(input_sha256=hashlib.sha256(args.recorded_ner.read_bytes()).hexdigest(),
                  baseline_sha256=before._audit_source_sha256,candidate_sha256=after._audit_source_sha256,
                  mode='independent_source_rows_with_fixed_ner_and_real_resolver',resolver_data=resolver_data,
                  feature_breakdown=not args.no_feature_breakdown)
    identity['source_heading_inputs']=position_inputs
    counts=collections.Counter();patterns=collections.defaultdict(collections.Counter)
    started=time.monotonic();bulk=linker.bulk_link
    args.output.parent.mkdir(parents=True,exist_ok=True)
    with gzip.open(args.output,'wt',encoding='utf-8') as out:
        for row in rows:
            text=row['content'];index=row['index'];context=row['context']
            if not before.is_ner_eligible_line(text):
                counts['excluded_rows']+=1
                continue
            if snapshot is not None:
                actual=snapshot.execute('SELECT content,context_ref FROM lines_snapshot '
                    'WHERE source_name=? AND canonical_he_title=? AND line_index=?',
                    (row['source'],row['title'],index)).fetchone()
                assert actual==(text,context),(row['title'],index,'snapshot mismatch')
            positions=source_positions(row)
            normalized=ner._normalize_input([text])[0]
            assert normalized==row['normalized'],(row['title'],index,'normalizer drift')
            ner._bulk_recognize_entities_api_request=lambda texts:{'results':[row['ner'] for t in texts if t==normalized]}
            try:ctx=Ref(context) if context else None
            except Exception:ctx=None
            docs=bulk([text],book_context_refs=[ctx],type_filter='citation',with_failures=True)
            linker.bulk_link=lambda *_a,**_k:docs
            def fail(message):raise AssertionError(message)
            outputs=[]
            try:
                for engine in (before,after,*features.values()):
                    records,_=engine.process_batch(linker,engine.BookKey(row['source'],row['title']),
                        [(index,text,context)],fail,context_ref_factory=Ref,talmud_positions=positions)
                    keys={}
                    encoded=text.encode('utf-16-le')
                    for record in records:
                        key=(record.start,record.end)
                        assert key not in keys,(row['title'],index,'duplicate anchor',key)
                        assert 0<=record.start<record.end<=len(encoded)//2
                        assert record.source_hash==engine.content_hash(text)
                        target=Ref(record.target_ref)
                        assert target.normal()==record.target_ref and engine.target_has_text(target)
                        keys[key]=record.to_dict()
                    outputs.append(keys)
            finally:linker.bulk_link=bulk
            old,new,*individual=outputs
            row_features={}
            for (name,counter),variant in zip(feature_counts.items(),individual):
                row_counter=collections.Counter(rows=1,before=len(old),after=len(variant))
                counter.update(rows=1,before=len(old),after=len(variant))
                for key in old.keys()|variant.keys():
                    kind=('unchanged' if old.get(key)==variant.get(key) else
                          'added' if key not in old else 'removed' if key not in variant else 'changed')
                    counter[kind]+=1
                    row_counter[kind]+=1
                row_features[name]=dict(row_counter)
            counts.update(rows=1,before=len(old),after=len(new))
            diffs=[]
            for key in sorted(old.keys()|new.keys()):
                if old.get(key)==new.get(key):counts['unchanged']+=1;continue
                kind='added' if key not in old else 'removed' if key not in new else 'changed'
                counts[kind]+=1
                for pattern in row.get('kinds',[]):patterns[pattern][kind]+=1
                diffs.append(dict(kind=kind,features=[name for name,variant in zip(features,individual) if variant.get(key)==new.get(key) and old.get(key)!=new.get(key)],anchor=encoded[key[0]*2:key[1]*2].decode('utf-16-le'),
                                  before=old.get(key),after=new.get(key)))
            out.write(json.dumps(dict(source=row['source'],title=row['title'],index=index,
                id=row.get('id'),book_id=row.get('book_id'),content=text if diffs else None,
                kinds=row.get('kinds',[]),before=list(old.values()),after=list(new.values()),
                features=row_features,differences=diffs),ensure_ascii=False)+'\n')
    report=dict(identity=identity,counts=dict(counts),features={k:dict(v) for k,v in feature_counts.items()},patterns={k:dict(v) for k,v in patterns.items()},
                seconds=round(time.monotonic()-started,2))
    args.output.with_suffix('.summary.json').write_text(json.dumps(report,ensure_ascii=False,indent=2)+'\n')
    print(json.dumps(report,ensure_ascii=False),flush=True)


if __name__=='__main__':main()
