#!/usr/bin/env python3
"""Census ambiguous attached note letters and inspect their published anchors.

This supplements the positive-recovery census: a negative filter may also
encounter older syntax. Read the exact input snapshot and archive without
extracting or modifying either. The emitted source cases can be annotated with
record_citation_ner.py and compared using replay_citation_candidates.py.
"""
import argparse
import gzip
import hashlib
import itertools
import json
from pathlib import Path
import re
import sqlite3
import sys
import tarfile
import time


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--snapshot', required=True, type=Path)
    parser.add_argument('--published-archive', required=True, type=Path)
    parser.add_argument('--selected-candidates', type=Path,
                        help='Exclude rows already covered by the positive-recovery census')
    parser.add_argument('--output-dir', required=True, type=Path)
    args = parser.parse_args()
    import zstandard as zstd

    root = Path(__file__).resolve().parents[1]
    sys.path.insert(0, str(root / 'src'))
    import link_books as engine

    args.output_dir.mkdir(parents=True, exist_ok=True)
    paths = {name: args.output_dir / name for name in
             ('summary.json', 'cases.json.gz', 'published-anchors.json')}
    if any(path.exists() for path in paths.values()):
        parser.error('use a fresh output directory')
    selected = set()
    if args.selected_candidates:
        selected = {(row['source'], row['title'], row['index']) for row in
                    json.loads(gzip.decompress(args.selected_candidates.read_bytes()))}
    attached = re.compile(r'\([א-ת]\)[א-ת]')

    def has_chapter(text):
        return any(engine._chapter_marker(word) for word in
                   engine._plain_quotes(engine._HTML_TAG_RE.sub(' ', text)).split())

    started = time.monotonic()
    candidates = {}
    total = 0
    with sqlite3.connect(f'file:{args.snapshot.resolve()}?mode=ro', uri=True) as db:
        for source, title, index, text, context in db.execute(
                'SELECT source_name,canonical_he_title,line_index,content,context_ref '
                'FROM lines_snapshot'):
            total += 1
            key = source, title, index
            if key not in selected and attached.search(text) and has_chapter(text):
                candidates[key] = dict(source=source, title=title, index=index,
                                       content=text, context=context,
                                       kinds=['editorial_note_guard'])
    books = {key[:2] for key in candidates}
    hits = []
    checked = 0
    with args.published_archive.open('rb') as raw, \
            zstd.ZstdDecompressor().stream_reader(raw) as stream, \
            tarfile.open(fileobj=stream, mode='r|') as archive:
        for member in archive:
            if not member.isfile() or not member.name.endswith('.jsonl'):
                continue
            file = archive.extractfile(member)
            first = file.readline()
            if not first:
                continue
            record = json.loads(first)
            book_key = record['book_key']
            book = book_key['source_name'], book_key['canonical_he_title']
            if book not in books:
                continue
            for line in itertools.chain([first], file):
                record = json.loads(line)
                row = candidates.get((*book, record['line_index']))
                if row is None:
                    continue
                checked += 1
                assert record['source_hash'] == engine.content_hash(row['content'])
                encoded = row['content'].encode('utf-16-le')
                start, end = 2 * record['start'], 2 * record['end']
                anchor = encoded[start:end].decode('utf-16-le')
                tail = encoded[end:].decode('utf-16-le')
                if (re.search(r'\([א-ת]$', anchor) and re.match(r'\)[א-ת]', tail)
                        and has_chapter(anchor)):
                    hits.append(dict(row=row, record=record, anchor=anchor))
    cases = {tuple(hit['row'][key] for key in ('source', 'title', 'index')): hit['row']
             for hit in hits}
    paths['cases.json.gz'].write_bytes(gzip.compress(
        json.dumps(list(cases.values()), ensure_ascii=False).encode(), mtime=0))
    paths['published-anchors.json'].write_text(
        json.dumps(hits, ensure_ascii=False, indent=2) + '\n')
    report = dict(total_rows=total, extra_rows=len(candidates),
                  published_records_checked=checked, matched_records=len(hits),
                  cases=len(cases), candidate_sha256=hashlib.sha256(
                      (root / 'src/link_books.py').read_bytes()).hexdigest(),
                  selected_candidates_sha256=hashlib.sha256(
                      args.selected_candidates.read_bytes()).hexdigest()
                  if args.selected_candidates else None,
                  seconds=round(time.monotonic() - started, 2))
    paths['summary.json'].write_text(json.dumps(report, indent=2) + '\n')
    print(json.dumps(report), flush=True)


if __name__ == '__main__':
    main()
