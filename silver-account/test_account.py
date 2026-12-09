import os,tempfile,unittest
from pathlib import Path
tmp=tempfile.TemporaryDirectory()
os.environ["SILVER_DB"]=str(Path(tmp.name)/"test.sqlite")
os.environ["SILVER_SECRET"]="test-only-secret-not-for-production-12345"
os.environ["SILVER_ORIGIN"]="https://test.local"
from app import app, db
class AccountTests(unittest.TestCase):
    def setUp(self):self.c=app.test_client()
    def send(self,path,data,method="POST",client=None,origin="https://test.local"):
        return (client or self.c).open(path,method=method,json=data,headers={"Origin":origin},base_url="https://test.local")
    def test_account(self):
        d={"login":"tester_123","name":"Тест","password":"long-test-password"}
        self.assertEqual(self.send("/api/register",d).status_code,201)
        self.assertEqual(self.c.get("/api/me",base_url="https://test.local").json["user"]["login"],d["login"])
        other=app.test_client()
        self.assertEqual(self.send("/api/profile",{"name":"Чужой"},method="PUT",client=other).status_code,401)
        self.assertEqual(self.send("/api/profile",{"name":"Новое имя","city":"Астана"},method="PUT").status_code,200)
        self.assertEqual(self.send("/api/profile",{"name":"Подмена"},method="PUT",origin="https://other.test").status_code,403)
        self.assertEqual(self.send("/api/logout",{}).status_code,200)
        self.assertIsNone(self.c.get("/api/me",base_url="https://test.local").json["user"])
        self.assertEqual(self.send("/api/login",{"login":d["login"],"password":"wrong"}).status_code,401)
        self.assertEqual(self.send("/api/login",d).status_code,200)
        self.assertEqual(self.c.get("/api/me",base_url="https://test.local").json["user"]["city"],"Астана")
        self.assertEqual(self.send("/api/register",d,client=other).status_code,409)
        with db() as c:self.assertNotEqual(c.execute("SELECT password FROM users").fetchone()[0],d["password"])
    def test_health(self):self.assertEqual(self.c.get("/health").status_code,200)
if __name__=="__main__":unittest.main()
