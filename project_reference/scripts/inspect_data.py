#!/usr/bin/env python3
"""Read-only inventory, integrity and relationship checks. No solution planner."""
import argparse
import json
import sqlite3
from pathlib import Path

def inspect(path):
    con=sqlite3.connect(Path(path).resolve().as_uri()+'?mode=ro',uri=True)
    tables=[x[0] for x in con.execute("SELECT name FROM sqlite_master WHERE type='table' ORDER BY name")]
    out={'integrity':con.execute('PRAGMA integrity_check').fetchone()[0],'foreign_key_violations':con.execute('PRAGMA foreign_key_check').fetchall(),'row_counts':{t:con.execute('SELECT count(*) FROM '+t).fetchone()[0] for t in tables},'snapshot':dict(con.execute('SELECT * FROM metadata')),'open_orders':con.execute("SELECT count(*) FROM sales_orders WHERE status='OPEN'").fetchone()[0]}
    print(json.dumps(out,indent=2));con.close()
    if out['integrity']!='ok' or out['foreign_key_violations']: raise SystemExit(1)

if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--db',type=Path,default=Path(__file__).resolve().parents[1]/'data/setuforge_operations.db');inspect(p.parse_args().db)
