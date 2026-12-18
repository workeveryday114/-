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

def build(out, content_rows=None):
    root = Path(out)
    fd, tmp = tempfile.mkstemp(dir=root, suffix=".db")
    os.close(fd)
    try:
        with closing(sqlite3.connect(tmp)) as db, db:
            db.executescript("""
            CREATE TABLE files(source TEXT PRIMARY KEY, target TEXT UNIQUE, sha256 TEXT, bytes INTEGER);
            CREATE TABLE names(key TEXT, source TEXT, kind TEXT, PRIMARY KEY(key,source,kind));
            CREATE TABLE fields(source TEXT, field TEXT, value TEXT, locator TEXT, state TEXT, key TEXT);
            CREATE TABLE content(source TEXT PRIMARY KEY, sha256 TEXT, method TEXT, status TEXT,
                                 error TEXT, chars INTEGER, truncated INTEGER, text TEXT);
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
            for r in content_rows or []:
                db.execute("INSERT OR REPLACE INTO content VALUES(?,?,?,?,?,?,?,?)",
                           (r.get("source"), r.get("sha256"), r.get("method"),
                            r.get("status"), r.get("error"), int(r.get("chars") or 0),
                            int(bool(r.get("truncated"))), r.get("text") or ""))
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

def search_content(out, query, limit=50):
    """Substring/full-text search over extracted content; returns line + snippet."""
    query = unicodedata.normalize("NFC", str(query or "")).strip()
    if not query:
        return []
    terms = []
    for term in query.split():
        folded = unicodedata.normalize("NFC", term).casefold()
        if folded and folded not in terms:
            terms.append(folded)
    uri=(Path(out)/"library.sqlite").resolve().as_uri()+"?mode=ro"
    with closing(sqlite3.connect(uri,uri=True)) as db:
        db.row_factory=sqlite3.Row
        rows=db.execute("""SELECT c.source,c.sha256,c.method,c.chars,c.text,f.target
            FROM content c JOIN files f USING(source)
            WHERE c.status='extracted' ORDER BY c.source""").fetchall()
        hits=[]
        for row in rows:
            text=row["text"] or ""
            folded=text.casefold()
            occurrences = {term: folded.count(term) for term in terms}
            if not all(count > 0 for count in occurrences.values()):
                continue
            positions=[folded.find(term) for term in terms if folded.find(term)>=0]
            position=min(positions) if positions else 0
            line=text.count("\n",0,position)+1
            start=max(0,position-120)
            end=min(len(text),position+240)
            snippet=text[start:end].replace("\n"," ")
            hits.append({
                "source":row["source"], "target":row["target"],
                "sha256":row["sha256"], "method":row["method"],
                "line":line, "snippet":snippet,
                "matched_terms": terms,
                "occurrences": occurrences,
                "score": sum(occurrences.values()),
            })
        hits.sort(key=lambda item: (-item["score"], item["source"]))
        return hits[:limit]


def verify_content(out, files):
    """Check that content rows belong to verified files and carry matching digests."""
    path=Path(out)/"library.sqlite"
    if not path.is_file():
        return False
    uri=path.resolve().as_uri()+"?mode=ro"
    with closing(sqlite3.connect(uri,uri=True)) as db:
        rows=db.execute("SELECT source,sha256,status FROM content").fetchall()
        for source,digest,status in rows:
            row=files.get(source)
            if row is None:
                return False
            if status=="extracted" and digest != row.get("source_sha256"):
                return False
    return True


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
    parser.add_argument("--content", action="store_true", help="全文检索正文")
    parser.add_argument("--limit", type=int, default=50)
    args=parser.parse_args()
    if args.rebuild:
        build(args.out)
    if args.query:
        hits = (search_content(args.out, args.query, args.limit) if args.content
                else search(args.out, args.query, args.field))
        print(json.dumps(hits,ensure_ascii=False,indent=2))
