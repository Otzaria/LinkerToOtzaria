#!/usr/bin/env python3
"""Reconstruct the exact linker input view from a released, compressed DB.

Only copies required source tables into a disposable, uncompressed audit DB,
then invokes SeforimLibrary's original dumpLines implementation. That retains
its footnote rehydration, book-dependent label policy and source contexts.
The supplied release DB is opened read-only and is never modified.
"""
import argparse
from pathlib import Path
import sqlite3
import subprocess


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--database',required=True,type=Path)
    parser.add_argument('--library-project',required=True,type=Path)
    parser.add_argument('--output-dir',required=True,type=Path)
    parser.add_argument('--keep-plain-source',action='store_true')
    args=parser.parse_args()
    import zstandard as zstd

    args.output_dir.mkdir(parents=True,exist_ok=True)
    plain=args.output_dir.resolve()/'snapshot-source.db'
    snapshot=args.output_dir.resolve()/'lines_snapshot.db'
    if plain.exists() or snapshot.exists():
        parser.error('use a fresh output directory; refusing to overwrite audit databases')
    with sqlite3.connect(f'file:{args.database.resolve()}?mode=ro',uri=True) as source, \
            sqlite3.connect(plain) as target:
        target.executescript('PRAGMA journal_mode=OFF; PRAGMA synchronous=OFF; PRAGMA cache_size=-65536;')
        decoders={}
        if source.execute("SELECT 1 FROM sqlite_master WHERE name='zstd_dict'").fetchone():
            decoders={i:zstd.ZstdDecompressor(dict_data=zstd.ZstdCompressionDict(data))
                      for i,data in source.execute('SELECT id,dict FROM zstd_dict')}
        def decode(value):
            return (decoders[zstd.get_frame_parameters(value).dict_id].decompress(value).decode()
                    if isinstance(value,bytes) else value)
        tables=['source','book','line','line_content']
        if source.execute("SELECT 1 FROM sqlite_master WHERE name='line_note'").fetchone():
            tables.append('line_note')
        for name in tables:
            target.execute(source.execute('SELECT sql FROM sqlite_master WHERE name=?',(name,)).fetchone()[0])
            if name=='line_content':continue
            cursor=source.execute('SELECT * FROM '+name)
            placeholders=','.join('?' for _ in cursor.description)
            body_column=[column[0] for column in cursor.description].index('body') if name=='line_note' else None
            while batch:=cursor.fetchmany(10000):
                if body_column is not None:
                    batch=[tuple(decode(value) if i==body_column else value for i,value in enumerate(row))
                           for row in batch]
                target.executemany('INSERT INTO '+name+' VALUES('+placeholders+')',batch)
            target.commit()
        batch=[]
        for lid,content in source.execute('SELECT id,content FROM line_content'):
            content=decode(content)
            batch.append((lid,content))
            if len(batch)==5000:
                target.executemany('INSERT INTO line_content VALUES(?,?)',batch)
                target.commit();batch=[]
        if batch:target.executemany('INSERT INTO line_content VALUES(?,?)',batch)
        target.execute('CREATE INDEX audit_line_book_index ON line(bookId,lineIndex)')
        target.commit()
    with (args.output_dir/'dump-snapshot.log').open('w') as log:
        subprocess.run([str(args.library_project.resolve()/'gradlew'),':packaging:dumpLines',
                        '-PseforimDb='+str(plain),'-PlinesSnapshot='+str(snapshot),'--console=plain'],
                       cwd=args.library_project,stdout=log,stderr=subprocess.STDOUT,check=True)
    if not args.keep_plain_source:plain.unlink()
    print(snapshot)


if __name__=='__main__':main()
