import unittest, tempfile, sys, os, json, zipfile
from pathlib import Path
sys.path.insert(0,os.environ.get('LEDGER_SCRIPTS',str(Path(__file__).resolve().parents[1]/'scripts')))
import metadata, inventory, policy, contract, audit, archive, ingest
class TestRevision(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path=Path(tmp.name)
        self.policy=policy.load_policy({})[0]
    def put(self,name,txt):
        p=self.path/name
        p.parent.mkdir(exist_ok=True,parents=True)
        p.write_text(txt,encoding='utf8')
        return p
    def read(self):
        records=inventory.scan(str(self.path),self.policy)['records']
        return metadata.extract(records,self.policy,str(self.path))
    def test_ambiguous(self):
        self.put('甲/a.txt','x');self.put('乙/a.txt','y')
        self.put('metadata.csv','file,作者\na.txt,张三\n')
        r=self.read()
        self.assertEqual(r['by_file']['甲/a.txt']['authors']['status'],'missing')
        self.assertTrue(any(x['kind']=='ambiguous_companion' for x in r['warnings']))
    def test_path_column(self):
        self.put('甲/a.txt','x');self.put('乙/a.txt','y')
        self.put('metadata.csv','file,path,作者\na.txt,甲/a.txt,张三\na.txt,乙/a.txt,王五\n')
        r=self.read()
        self.assertEqual(r['by_file']['乙/a.txt']['authors']['value'],'王五')
    def test_conflict(self):
        self.put('a.txt','x')
        self.put('metadata.csv','file,作者\na.txt,张三\na.txt,王五\n')
        self.assertEqual(self.read()['by_file']['a.txt']['authors']['status'],'conflict')
    def test_local(self):
        self.put('甲/a.txt','x');self.put('乙/a.txt','y')
        self.put('甲/metadata.csv','file,作者\na.txt,张三\n')
        self.assertEqual(self.read()['by_file']['甲/a.txt']['authors']['value'],'张三')
    def test_office(self):
        p=self.path/'a.docx'
        with zipfile.ZipFile(p,'w') as z:
            z.writestr('docProps/core.xml',f'<root xmlns:cp="{metadata.NS_CP[1:-1]}" xmlns:t="{metadata.NS_DCTERMS[1:-1]}"><cp:lastModifiedBy>李</cp:lastModifiedBy><t:created>2024-02-01</t:created></root>')
        self.policy['metadata']['fields']['last_modified_by']={'sources':['embedded'],'type':'string'}
        self.assertEqual(self.read()['by_file']['a.docx']['last_modified_by']['value'],'李')
    def test_audit(self):
        self.assertFalse(audit.check_unprocessed_coverage([dict(relpath='f',anomalies=['a','b'])],[dict(path='f',kind='b')])['ok'])
    def test_archive(self):
        self.assertFalse(audit.check_archive(dict(error='fail'),[])['ok'])
        self.assertFalse(audit.check_archive({},[{}])['ok'])
    def test_drive(self):
        self.assertTrue(archive._bad_member('C:/file.txt'))
    def test_hash(self):
        self.put('a.txt','a')
        self.assertFalse(inventory.scan(str(self.path),self.policy,skip_hashes=True)['records'][0]['accepted'])
    def test_suffix(self):
        p,_=policy.load_policy({'policy':{'naming':{'suffix_format':'fixed'}}})
        self.assertIn('{index}',p['naming']['suffix_format'])
    def test_collision(self):
        self.put('a/test.txt','a');self.put('b/test.txt','b')
        self.policy['naming']['collision']='error'
        r=inventory.scan(str(self.path),self.policy)
        plans=ingest.plan(r['records'],self.policy,{},str(self.path/'target'))
        self.assertIn('reject_collision',[x['action'] for x in plans])
    def test_alias(self):
        got,_=contract.project({'directory_tree':'X','migration_table':[{'x':'Y'}]}, {'Tree ': {'from':'moves','items':'x'}})
        self.assertEqual(got['Tree '],['Y'])
    def test_project_not_year(self):
        self.put("甲/P2026_2014_地质_v2.txt","x")
        self.put("乙/P1998_地质.txt","y")
        f=self.read()["by_file"]
        self.assertEqual(f["甲/P2026_2014_地质_v2.txt"]["year"]["value"],2014)
        self.assertEqual(f["乙/P1998_地质.txt"]["year"]["status"],"missing")
    def test_staging_preserves_named_file(self):
        import journal
        self.put("report.txt","new")
        inv=inventory.scan(str(self.path),self.policy)
        lib=self.path/"library"
        plans=ingest.plan(inv["records"],self.policy,{},str(lib))
        dest=Path(plans[0]["target_abspath"])
        dest.parent.mkdir(parents=True)
        sentinel=dest.with_name(".partial-"+dest.name)
        sentinel.write_text("user")
        log=journal.Journal(str(self.path/"log.jsonl"),"test")
        try:
            ingest.execute(plans,self.policy,log,str(lib))
        finally:
            log.close()
        self.assertEqual(dest.read_text(),"new")
        self.assertTrue(sentinel.exists())
        self.assertEqual(sentinel.read_text(),"user")
    def test_missing_duplicate_group(self):
        self.put("a.txt","x")
        self.put("b.txt","x")
        records=inventory.scan(str(self.path),self.policy)["records"]
        self.assertFalse(audit.check_dedup_by_content(records,[],[],[])["ok"])
    def test_unconfirmed_identity(self):
        import versions
        self.put("a_v1.txt","first")
        self.put("a_v2.txt","second")
        records=inventory.scan(str(self.path),self.policy)["records"]
        metadata_by_file={"a_v1.txt":{"project_id":{"value":"P8123"}}}
        chains=versions.analyse(records,[],metadata_by_file,self.policy)["versions"]
        self.assertEqual(len(chains),1)
        self.assertFalse(chains[0]["relations"][0]["confirmed"])
        self.assertTrue(audit.check_dedup_by_content(records,[],chains,[])["ok"])
        chains[0]["relations"][0]["confirmed"]=True
        self.assertFalse(audit.check_dedup_by_content(records,[],chains,[])["ok"])
    def test_status_enum(self):
        self.assertFalse(audit.check_status_honesty("complet",[],[],[])["ok"])
    def test_duplicate_archive_entries(self):
        import io, tarfile, hashlib
        path=self.path/"archive.tar.gz"
        with tarfile.open(path,"w:gz") as tf:
            for _ in range(2):
                m=tarfile.TarInfo("sample.txt")
                m.size=1
                tf.addfile(m,io.BytesIO(b'a'))
        results=archive.verify_archive(path,[dict(path="sample.txt",sha256=hashlib.sha256(b'a').hexdigest())])
        self.assertFalse(results["ok"])
        events=[]
        extracted=archive.expand_archive(str(path),str(self.path/"expanded"),self.policy,"abcdef",events)
        self.assertEqual(len(extracted),1)
        self.assertTrue(any(e["kind"]=="archive_member_rejected" for e in events))
    def test_gzip_limit(self):
        import gzip
        p=self.path/"file.txt.gz"
        p.write_bytes(gzip.compress(b'abcd'*500))
        self.policy["archives"]["expand_max_bytes"]=50
        events=[]
        out=self.path/"out"
        self.assertFalse(archive.expand_archive(str(p),str(out),self.policy,"abc",events))
        self.assertFalse(any(f.is_file() for f in out.rglob("*")))
        self.assertEqual(events[0]["kind"],"archive_too_large")
    def test_doi_is_not_path(self):
        self.put("a.txt","a")
        self.put("metadata.csv","file,doi,作者\na.txt,10.1000/abc,王五\n")
        self.policy["metadata"]["companion_tables"][0]["key_columns"]=["file","doi"]
        self.assertEqual(self.read()['by_file']['a.txt']['authors']['value'],'王五')
    def test_strict_local(self):
        self.put("甲/a.txt","a")
        self.put("metadata.csv","file,作者\na.txt,王五\n")
        self.policy["metadata"]["companion_tables"][0]["allow_fallback"]=False
        self.assertEqual(self.read()['by_file']['甲/a.txt']['authors']['status'],'missing')
    def test_parent_scope(self):
        self.put("甲/底稿/a.txt","a")
        self.put("甲/metadata.csv","file,作者\na.txt,王五\n")
        self.put("甲/底稿/metadata.csv","file,作者\na.txt,张三\n")
        self.policy["metadata"]["companion_tables"][0]["scope"]="ancestors:1"
        self.assertEqual(self.read()['by_file']['甲/底稿/a.txt']['authors']['value'],'王五')
    def test_current_evidence(self):
        from task_plan import current_reference
        self.assertIsNone(current_reference("RETRACTED: a.pdf","a.pdf","a.pdf"))
        self.assertIsNone(current_reference("不得使用 a.pdf","a.pdf","使用 a.pdf"))
        self.assertIsNone(current_reference("用 a.pdf\n用 a.pdf","a.pdf","用 a.pdf"))
        self.assertEqual(current_reference("撤回 a.pdf，采用 b.pdf","b.pdf","采用 b.pdf"),1)
        self.assertEqual(current_reference("旧版作废。\n采用 乙/图,1.pdf","乙/图,1.pdf","采用 乙/图,1.pdf"),2)
    def test_physical_csv_lines(self):
        self.put("a.txt","a")
        self.put("metadata.csv",'file,作者,备注\n\nother.txt,陈,"上行\n下行"\na.txt,李,记录\n')
        f=self.read()["by_file"]["a.txt"]["authors"]
        self.assertIn("row=5,",f["locator"])
