import base64,time,unittest
from io import BytesIO
from PIL import Image
from test_account import app,db
def photo(color):
    b=BytesIO();Image.new("RGB",(32,32),color).save(b,"JPEG")
    return "data:image/jpeg;base64,"+base64.b64encode(b.getvalue()).decode()
class LiveTests(unittest.TestCase):
    def test_community(self):
        seller,buyer,other=app.test_client(),app.test_client(),app.test_client()
        def send(c,path,d):return c.post(path,json=d,headers={"Origin":"https://test.local"},base_url="https://test.local")
        for c,login in [(seller,"live_seller"),(buyer,"live_buyer"),(other,"live_other")]:
            self.assertEqual(send(c,"/api/register",{"login":login,"name":login,"password":"long-test-password"}).status_code,201)
        self.assertEqual(send(app.test_client(),"/api/live/message",{"text":"test"}).status_code,401)
        self.assertEqual(send(seller,"/api/live/message",{"text":"Коллекция","photo":photo("red")}).status_code,201)
        d={"title":"Тестовая монета","description":"Тест","price":1000,"step":100,"minutes":59,"front":photo("red"),"back":photo("blue")}
        self.assertEqual(send(seller,"/api/live/auction",d).status_code,400)
        d["minutes"]=60
        r=send(seller,"/api/live/auction",d);self.assertEqual(r.status_code,201);aid=r.json["id"]
        self.assertEqual(send(seller,"/api/live/bid",{"id":aid,"amount":1000}).status_code,403)
        self.assertEqual(send(buyer,"/api/live/bid",{"id":aid,"amount":1000}).status_code,201)
        self.assertEqual(send(other,"/api/live/bid",{"id":aid,"amount":1000}).status_code,409)
        self.assertEqual(send(buyer,"/api/live/bid",{"id":aid,"amount":1100}).status_code,409)
        with db() as c:c.execute("UPDATE live_auctions SET ends=? WHERE id=?",(int(time.time())+15,aid))
        self.assertEqual(send(other,"/api/live/bid",{"id":aid,"amount":1100}).status_code,201)
        with db() as c:
            self.assertGreaterEqual(c.execute("SELECT ends FROM live_auctions WHERE id=?",(aid,)).fetchone()[0],int(time.time())+58)
            c.execute("UPDATE live_auctions SET ends=? WHERE id=?",(int(time.time())-1,aid))
        self.assertEqual(send(buyer,"/api/live/bid",{"id":aid,"amount":1200}).status_code,409)
        feed=buyer.get("/api/live/feed",base_url="https://test.local").json
        auction=[m["auction"] for m in feed["messages"] if m["auction"] and m["auction"]["id"]==aid][0]
        self.assertTrue(auction["closed"]);self.assertEqual(auction["leader"],"live_other")
        self.assertEqual(len(buyer.get("/api/live/bids/"+str(aid),base_url="https://test.local").json["bids"]),2)
        self.assertEqual(buyer.get(auction["front"],base_url="https://test.local").status_code,200)
        self.assertEqual(buyer.get("/live",base_url="https://test.local").status_code,200)
