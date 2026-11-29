"""The audit must decode both compressed prose and WITHOUT ROWID note bodies."""
import hashlib
import importlib.util
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest
from unittest import mock


@unittest.skipUnless(importlib.util.find_spec('zstandard'), 'audit requires zstandard')
class SnapshotPreparationTest(unittest.TestCase):
    def test_note_bodies_are_decoded_before_the_original_exporter_reads_them(self):
        import zstandard as zstd
        script=Path(__file__).resolve().parents[1]/'scripts/prepare_citation_snapshot.py'
        spec=importlib.util.spec_from_file_location('prepare_citation_snapshot_test',script)
        module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);source=root/'library.db';output=root/'audit'
            dictionary=zstd.ZstdCompressionDict('מקור הערת שוליים דף גיטין'.encode())
            compress=zstd.ZstdCompressor(dict_data=dictionary).compress
            prose='ולרב (דף ה.) ששת';note='הערה עם מקור (גיטין טז.)'
            with sqlite3.connect(source) as db:
                db.executescript('''
                    CREATE TABLE source(id INTEGER PRIMARY KEY,name TEXT);
                    CREATE TABLE book(id INTEGER PRIMARY KEY,sourceId INTEGER,title TEXT,heRef TEXT);
                    CREATE TABLE line(id INTEGER PRIMARY KEY,bookId INTEGER,lineIndex INTEGER,heRef TEXT);
                    CREATE TABLE line_content(id INTEGER PRIMARY KEY,content TEXT);
                    CREATE TABLE line_note(lineId INTEGER,noteIndex INTEGER,charPos INTEGER,
                        hasMarker INTEGER,body TEXT,PRIMARY KEY(lineId,noteIndex)) WITHOUT ROWID;
                    CREATE TABLE zstd_dict(id INTEGER PRIMARY KEY,dict BLOB);
                    INSERT INTO source VALUES(1,'Sefaria');
                    INSERT INTO book VALUES(1,1,'רי"ף גיטין','רי"ף גיטין');
                    INSERT INTO line VALUES(1,1,0,NULL);
                ''')
                db.execute('INSERT INTO zstd_dict VALUES(?,?)',(dictionary.dict_id(),dictionary.as_bytes()))
                db.execute('INSERT INTO line_content VALUES(1,?)',(compress(prose.encode()),))
                db.execute('INSERT INTO line_note VALUES(1,0,6,1,?)',(compress(note.encode()),))
            digest=hashlib.sha256(source.read_bytes()).hexdigest()
            def exporter(command,**kwargs):
                self.assertIn(':packaging:dumpLines',command)
                with sqlite3.connect(output/'snapshot-source.db') as plain:
                    self.assertEqual(plain.execute('SELECT content FROM line_content').fetchone()[0],prose)
                    self.assertEqual(plain.execute('SELECT charPos,hasMarker,body,typeof(body) FROM line_note').fetchone(),
                                     (6,1,note,'text'))
                    self.assertIsNone(plain.execute("SELECT 1 FROM sqlite_master WHERE name='zstd_dict'").fetchone())
                (output/'lines_snapshot.db').write_bytes(b'exported')
            argv=[str(script),'--database',str(source),'--library-project',str(root),'--output-dir',str(output)]
            with mock.patch.object(sys,'argv',argv),mock.patch.object(module.subprocess,'run',side_effect=exporter):
                module.main()
            self.assertEqual(hashlib.sha256(source.read_bytes()).hexdigest(),digest)
            self.assertFalse((output/'snapshot-source.db').exists())
            self.assertEqual((output/'lines_snapshot.db').read_bytes(),b'exported')


if __name__=='__main__':unittest.main()
