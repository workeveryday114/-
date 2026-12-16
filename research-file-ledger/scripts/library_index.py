"""Portable, rebuildable SQLite index over verified migration and metadata rows."""
import csv
import os
from pathlib import Path
import sqlite3
import tempfile
import unicodedata
from contextlib import closing

def norm(value):
    return unicodedata.normalize("NFC", str(value)).casefold()

def table(root, name):
    with (Path(root) / name).open(encoding="utf-8-sig", newline="") as handle:
        yield from csv.DictReader(handle)

def build(out):
    root = Path(out)
    fd, tmp = tempfile.mkstemp(dir=root, suffix=".db")
    os.close(fd)
    try:
        with closing(sqlite3.connect(tmp)) as db, db:
            db.executescript("""
            CREATE TABLE files(source TEXT PRIMARY KEY, target TEXT UNIQUE, sha256 TEXT, bytes INTEGER);
            CREATE TABLE names(key TEXT, source TEXT, kind TEXT, PRIMARY KEY(key,source,kind));
            CREATE TABLE fields(source TEXT, field TEXT, value TEXT, locator TEXT, state TEXT, key TEXT);
            CREATE INDEX field_value ON fields(field,key);
            CREATE INDEX by_digest ON files(sha256);
            """)
            for r in table(root, "migration-table.csv"):
                source, target = r["source_relpath"], r["target_relpath"]
                digest = r["source_sha256"]
                if not digest or digest != r["target_sha256"]:
                    raise ValueError("迁移表存在未核验的文件")
                db.execute("INSERT INTO files VALUES(?,?,?,?)",
                           (source, target, digest, int(r["target_bytes"])))
                for kind, name in (("source",source),("target",target),
                                   ("basename",Path(source).name),("sha256",digest)):
                    db.execute("INSERT INTO names VALUES(?,?,?)", (norm(name),source,kind))
            for r in table(root,"metadata.csv"):
                if r["status"] in ("filled","conflict"):
                    db.execute("INSERT INTO fields SELECT source,?,?,?,?,? FROM files WHERE source=?",
                               (r["field"],r["value"],r["locator"],r["status"],norm(r["value"]),r["file"]))
            if db.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                raise ValueError("索引完整性检查失败")
        os.replace(tmp, root/"library.sqlite")
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)
    return str(root/"library.sqlite")

def verify(out, files):
    uri=(Path(out)/"library.sqlite").resolve().as_uri()+"?mode=ro"
    with closing(sqlite3.connect(uri,uri=True)) as db:
        if db.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
            return False
        rows=db.execute("""SELECT f.source,f.target,f.sha256,n.key
             FROM files f JOIN names n USING(source) WHERE n.kind='source'""")
        expected={(path,r["target_relpath"],r["source_sha256"],norm(path))
                  for path,r in files.items()}
        return set(rows)==expected

def search(out, query, field=None):
    uri=(Path(out)/"library.sqlite").resolve().as_uri()+"?mode=ro"
    with closing(sqlite3.connect(uri,uri=True)) as db:
        db.row_factory=sqlite3.Row
        if field:
            rows=db.execute("""SELECT f.source AS file,f.target,f.sha256,m.value,m.locator,m.state
                FROM files f JOIN fields m USING(source) WHERE m.field=? AND m.key=?
                ORDER BY f.source""",(field,norm(query)))
        else:
            rows=db.execute("""SELECT DISTINCT f.source AS file,f.target,f.sha256
                FROM files f JOIN names n USING(source) WHERE n.key=? ORDER BY f.source""",(norm(query),))
        return [dict(r) for r in rows]

if __name__ == "__main__":
    import argparse,json
    parser=argparse.ArgumentParser()
    parser.add_argument("out")
    parser.add_argument("query",nargs="?")
    parser.add_argument("--field")
    parser.add_argument("--rebuild",action="store_true")
    args=parser.parse_args()
    if args.rebuild:
        build(args.out)
    if args.query:
        print(json.dumps(search(args.out,args.query,args.field),ensure_ascii=False,indent=2))
