#!/usr/bin/env python3
"""Read-only, exhaustive candidate census on a released seforim.db.

This is a lexical census, NOT a claim that the NER/resolver produces a link.
Pass the pinned resolver's Hebrew base-Tanakh aliases for verse-list coverage.
The gzip JSON output can be annotated with recorded NER and replayed through
compare_citation_replay.py. Source rows and UTF-16 coordinates remain unchanged.
"""
import argparse
import collections
import gzip
import hashlib
import json
from pathlib import Path
import re
import sqlite3
import time
import sys


def pattern_classifier(aliases):
    names = '|'.join(re.escape(name.replace('״', '"').replace('׳', "'"))
                     for name in sorted(aliases, key=len, reverse=True))
    sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
    from link_books import _GERESH_NUMERAL, _NIQQUD_RE, _DAF_ADDRESS, _is_canonical_numeral, _numeral
    number = _GERESH_NUMERAL
    try:
        import re2
        lists = re2.compile(rf'(?:^|[^א-ת])ו?[בכלמד]?(?:{names})\s+(?P<numbers>{number}(?:\s+{number}){{2,13}})(?:$|[^א-ת])')
    except ImportError:
        lists = re.compile(rf'(?<![א-ת])ו?[בכלמד]?(?:{names})(?![א-ת])\s+(?P<numbers>{number}(?:\s+{number}){{2,13}})(?![א-ת])')
    sage_subject = r'''(?:ר"[משיע]|ר' (?:מאיר|שמעון|יהודה|יוסי|עקיבא|ישמעאל|אליעזר|אלעזר))'''
    dispute = re.compile(rf'ד(?:עד כאן לא |לא )?פליגי {sage_subject} ו{sage_subject}')
    chapter = re.compile(r"(?<![א-ת])ו?[במ]?פ'\s+[^().:]{1,160}\(\s*(?:דף\s+)?[א-ת\"']{1,7}[.:, )]")
    writer = re.compile(r'''(?<![א-ת])ו?[בכלמד]?(?:רש"י|קונטרס|קונט'|תוספות|תוס')\s+ו?[במ]?(?:פרק|פ|ר|ס|שי?להי)[^():.]{0,160}\(''')
    sage = re.compile(r'''(?:ו?[בלמשה]?כדר"[משיע]|ו?ד?ב"[שה])''')
    address = re.compile(_DAF_ADDRESS)
    def possible_address(pattern, text):
        at=0
        while match:=pattern.search(text,at):
            opening=text.index('(',match.start(),match.end())
            body=address.match(text,opening+1)
            if body and _is_canonical_numeral(re.sub(r'[^א-ת]','',body['daf'])):
                return True
            at=match.start()+1
        return False
    def possible_verse_list(text):
        at=0
        while match:=lists.search(text,at):
            first=[re.sub(r'[^א-ת]','',word) for word in match['numbers'].split()[:3]]
            if (len(first)==3 and all(_is_canonical_numeral(word) for word in first)
                    and _numeral(first[1])<_numeral(first[2])):
                return True
            at=match.start()+1
        return False
    def classify(content,title,collective):
        plain = _NIQQUD_RE.sub('', ' '.join(re.sub(r'<[^>]*>', ' ', content).replace('״', '"').replace('׳', "'").split()))
        kinds=[]
        if ('שילהי' in plain or possible_address(chapter,plain)
                or possible_address(writer,plain) or dispute.search(plain)):
            kinds.append('chapter')
        if collective=='Rif' and re.search(r'\(\s*דף\s+[א-ת"\']+\s*[.:]',plain):
            kinds.append('rif_daf')
        if title.startswith('תוספות על ') and re.search('לעיל|לקמן|להלן',plain) and sage.search(plain):
            kinds.append('relative_sage')
        if possible_verse_list(plain):kinds.append('verse_list')
        if re.search(r'תרגום\s*\(',plain):kinds.append('targum')
        return kinds
    return classify


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--database', type=Path, required=True)
    parser.add_argument('--snapshot', type=Path,
                        help='Exact dumpLines input view; required for production-output measurements')
    parser.add_argument('--tanakh-aliases', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    import zstandard as zstd

    started = time.monotonic()
    aliases = json.loads(args.tanakh_aliases.read_text())
    classify=pattern_classifier(aliases)
    db = sqlite3.connect(f'file:{args.database.resolve()}?mode=ro', uri=True)
    decompressors = {} if args.snapshot else {
        i: zstd.ZstdDecompressor(dict_data=zstd.ZstdCompressionDict(data))
        for i, data in db.execute('SELECT id,dict FROM zstd_dict')}
    books = {bid: (source, title, collective) for bid, source, title, collective in db.execute(
        'SELECT b.id,s.name,coalesce(b.heRef,b.title),b.collectiveTitleEn '
        'FROM book b JOIN source s ON s.id=b.sourceId')}
    rows, counts, total = [], collections.Counter(), 0
    if args.snapshot:
        snapshot=sqlite3.connect(f'file:{args.snapshot.resolve()}?mode=ro',uri=True)
        by_key={(source,title):bid for bid,(source,title,_) in books.items()}
        inputs=((None,by_key[source,title],li,context,text)
                for source,title,li,text,context in snapshot.execute(
                    'SELECT source_name,canonical_he_title,line_index,content,context_ref FROM lines_snapshot'))
    else:
        inputs=db.execute('SELECT l.id,l.bookId,l.lineIndex,l.heRef,c.content '
                          'FROM line l JOIN line_content c ON c.id=l.id')
    for lid, bid, li, context, blob in inputs:
        total += 1
        if total % 100_000 == 0:
            args.output.with_suffix('.progress.json').write_text(json.dumps(dict(lines=total,seconds=round(time.monotonic()-started,1))))
        content = decompressors[zstd.get_frame_parameters(blob).dict_id].decompress(blob).decode() \
            if isinstance(blob, bytes) else blob
        source,title,collective=books[bid]
        context=(context or '').strip(' ') or title
        kinds=classify(content,title,collective)
        if (bid, li) in ((664,296),(2254,5),(2453,36),(1918,158),(1918,159)):
            kinds.append('reported')
        if kinds:
            if lid is None:
                lid=db.execute('SELECT id FROM line WHERE bookId=? AND lineIndex=?',(bid,li)).fetchone()[0]
            counts.update(kinds)
            rows.append(dict(id=lid, book_id=bid, source=source, title=title, index=li,
                             context=context, content=content, kinds=kinds))
    args.output.parent.mkdir(parents=True, exist_ok=True)
    payload = gzip.compress(json.dumps(rows, ensure_ascii=False).encode(), mtime=0)
    args.output.write_bytes(payload)
    summary = dict(database=str(args.database.resolve()),
                   input_view=str(args.snapshot.resolve()) if args.snapshot else 'raw_db',
                   db_version=dict(db.execute('SELECT * FROM schema_meta')),
                   total_lines=total, candidate_lines=len(rows), patterns=dict(counts),
                   aliases_sha256=hashlib.sha256(args.tanakh_aliases.read_bytes()).hexdigest(),
                   output_sha256=hashlib.sha256(payload).hexdigest(), seconds=round(time.monotonic()-started,2))
    args.output.with_suffix('.summary.json').write_text(json.dumps(summary, ensure_ascii=False, indent=2)+'\n')
    print(json.dumps(summary, ensure_ascii=False))


if __name__ == '__main__':
    main()
