#!/usr/bin/env python3
"""Validate packaged INPUTS only. Does not grade a student's application."""
import csv
import hashlib
import json
import sqlite3
from pathlib import Path

def validate(root):
    root=Path(root)
    con=sqlite3.connect((root/'data/setuforge_operations.db').resolve().as_uri()+'?mode=ro',uri=True)
    assert con.execute('PRAGMA integrity_check').fetchone()[0]=='ok'
    assert not con.execute('PRAGMA foreign_key_check').fetchall()
    manifest=json.loads((root/'data/dataset_manifest.json').read_text())
    tables=[r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table' ORDER BY name")]
    assert set(tables)==set(manifest['tables'])
    for table in tables:
        rows=con.execute('SELECT * FROM '+table).fetchall()
        assert len(rows)==manifest['tables'][table]
        with (root/'data/csv'/f'{table}.csv').open(newline='') as f: csv_rows=list(csv.reader(f))
        cols=[r[1] for r in con.execute('PRAGMA table_info('+table+')')]
        assert csv_rows[0]==cols
        normalized=[[str(v) if v is not None else '' for v in row] for row in rows]
        assert csv_rows[1:]==normalized,table
    docs={r[0] for r in con.execute('SELECT doc_id FROM documents')}
    for relative,digest in con.execute('SELECT relative_path,sha256 FROM documents'):
        path=(root/relative).resolve();assert path.is_relative_to(root.resolve())
        assert path.is_file() and hashlib.sha256(path.read_bytes()).hexdigest()==digest,relative
    for table in ['qualifications','fx_rates','tariff_policies','disruptions','supplier_messages','operational_events']:
        assert {r[0] for r in con.execute('SELECT source_doc_id FROM '+table)}<=docs,table
    dictionary=list(csv.DictReader((root/'data/data_dictionary.csv').open()))
    expected={(table,c[1]) for table in tables for c in con.execute('PRAGMA table_info('+table+')')}
    actual={(r['table'],r['column']) for r in dictionary}
    assert expected==actual and len(expected)==len(dictionary)
    assert all(r['notes'] and 'See data guide and operating rules for business semantics' not in r['notes'] for r in dictionary)
    for offer in con.execute('SELECT supplier_id,component_id,plant_id FROM supplier_offers'):
        assert con.execute('SELECT 1 FROM qualifications WHERE supplier_id=? AND component_id=? AND plant_id=?',offer).fetchone()
    assert not con.execute("SELECT o.order_id FROM sales_orders o JOIN sales_order_lines l USING(order_id) JOIN products p USING(product_id) WHERE o.plant_id<>p.plant_id").fetchall()
    assert not con.execute('SELECT receipt_id FROM historical_receipts WHERE rejected_pieces>received_pieces').fetchall()
    restored=sqlite3.connect(':memory:');restored.executescript((root/'data/schema_and_seed.sql').read_text())
    for table in tables:assert restored.execute('SELECT * FROM '+table).fetchall()==con.execute('SELECT * FROM '+table).fetchall(),table
    restored.close();con.close()
    result={'status':'PASS','scope':'Input integrity, CSV/SQL parity, source references, document hashes, dictionary coverage and core entity consistency. Not student application validation.','tables':len(tables),'rows':manifest['total_table_rows'],'documents':len(docs),'columns':len(expected)}
    print(json.dumps(result,indent=2));return result

if __name__=='__main__':validate(Path(__file__).resolve().parents[1])
