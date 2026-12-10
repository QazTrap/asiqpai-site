import os, re, secrets, sqlite3, time, hashlib, hmac, json, base64
from io import BytesIO
from PIL import Image, ImageOps
from pathlib import Path
from contextlib import contextmanager
from flask import Flask, request, session, jsonify, send_from_directory
from werkzeug.security import generate_password_hash, check_password_hash

app=Flask(__name__)
app.config.update(SECRET_KEY=os.environ.get("SILVER_SECRET"), SESSION_COOKIE_SECURE=True,
    SESSION_COOKIE_HTTPONLY=True, SESSION_COOKIE_SAMESITE="Lax",
    MAX_CONTENT_LENGTH=2*1024*1024, PERMANENT_SESSION_LIFETIME=90*86400, SESSION_REFRESH_EACH_REQUEST=False)
DB=Path(os.environ.get("SILVER_DB","/data/silver.sqlite3"))
SITE=Path(__file__).parent
ORIGIN=os.environ.get("SILVER_ORIGIN","").rstrip("/")
if not app.config["SECRET_KEY"] or len(app.config["SECRET_KEY"])<32:
    raise RuntimeError("SILVER_SECRET must contain at least 32 characters")
@contextmanager
def db():
    c=sqlite3.connect(DB,timeout=10)
    c.row_factory=sqlite3.Row
    c.execute("PRAGMA foreign_keys=ON")
    try:
        yield c
        c.commit()
    except:
        c.rollback()
        raise
    finally:c.close()

def init():
    DB.parent.mkdir(parents=True,exist_ok=True)
    with db() as c:
        c.executescript("""PRAGMA journal_mode=WAL;
        CREATE TABLE IF NOT EXISTS users(id INTEGER PRIMARY KEY, login TEXT UNIQUE NOT NULL,
          password TEXT NOT NULL, display_name TEXT NOT NULL, city TEXT NOT NULL DEFAULT '',
          created INTEGER NOT NULL);
        CREATE TABLE IF NOT EXISTS attempts(key TEXT PRIMARY KEY, count INTEGER NOT NULL, reset INTEGER NOT NULL);
        CREATE TABLE IF NOT EXISTS sessions(token TEXT PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id), expires INTEGER NOT NULL);
        CREATE TABLE IF NOT EXISTS user_avatars(user_id INTEGER PRIMARY KEY REFERENCES users(id), key TEXT UNIQUE NOT NULL, data BLOB NOT NULL);
        """)
init()

def err(msg,status=400):return jsonify(error=msg),status
def body():
    d=request.get_json(silent=True)
    return d if isinstance(d,dict) else {}
def clean(v,maxlen):return str(v).strip()[:maxlen] if isinstance(v,str) else ""
def digest(t):return hashlib.sha256(t.encode()).hexdigest()
def current(c):
    token=session.get("token")
    if not isinstance(token,str):return None
    return c.execute("SELECT u.id,u.login,u.display_name,u.city,'/avatar/'||v.key AS avatar FROM sessions s JOIN users u ON u.id=s.user_id LEFT JOIN user_avatars v ON v.user_id=u.id WHERE s.token=? AND s.expires>?",(digest(token),int(time.time()))).fetchone()
def founder(uid):
    return str(uid)==os.environ.get("SILVER_FOUNDER_ID","")
def public_user(c,uid):
    u=c.execute("SELECT u.id,u.display_name,'/avatar/'||v.key AS avatar FROM users u LEFT JOIN user_avatars v ON v.user_id=u.id WHERE u.id=?",(uid,)).fetchone()
    return {**dict(u),"founder":founder(uid)} if u else None
def limit(c,key,maxcount,window):
    now=int(time.time());c.execute("DELETE FROM attempts WHERE reset<=?",(now,))
    c.execute("INSERT INTO attempts(key,count,reset) VALUES(?,1,?) ON CONFLICT(key) DO UPDATE SET count=count+1",(key,now+window))
    return c.execute("SELECT count FROM attempts WHERE key=?",(key,)).fetchone()[0]<=maxcount
def start(c,uid,remember=False):
    old=session.get("token")
    if isinstance(old,str):c.execute("DELETE FROM sessions WHERE token=?",(digest(old),))
    token=secrets.token_urlsafe(32);session.clear();session["token"]=token;session.permanent=remember is True
    lifetime=90*86400 if remember is True else 86400
    c.execute("DELETE FROM sessions WHERE expires<=?",(int(time.time()),))
    c.execute("INSERT INTO sessions VALUES(?,?,?)",(digest(token),uid,int(time.time())+lifetime))

@app.before_request
def protect():
    if request.method in ("POST","PUT","DELETE"):
        origin=request.headers.get("Origin","")
        if not ORIGIN or origin!=ORIGIN or not request.is_json:return err("Запрос отклонён.",403)
@app.after_request
def headers(r):
    r.headers["X-Content-Type-Options"]="nosniff"
    r.headers["X-Frame-Options"]="DENY"
    r.headers["Referrer-Policy"]="no-referrer"
    r.headers["Cache-Control"]="no-store"
    r.headers["Content-Security-Policy"]="default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data: blob:; frame-ancestors 'none'; base-uri 'none'; form-action 'self'"
    return r
@app.get("/health")
def health():
    with db() as c:c.execute("SELECT 1")
    return jsonify(ok=True)
@app.get("/")
def home():return send_from_directory(SITE,"account.html")
@app.get("/account.js")
def js():return send_from_directory(SITE,"account.js")
@app.get("/account.css")
def css():return send_from_directory(SITE,"account.css")
@app.get("/api/me")
def me():
    with db() as c:u=current(c)
    return jsonify(user=dict(u) if u else None)
@app.post("/api/register")
def register():
    d=body();login=clean(d.get("login"),40).lower();password=d.get("password");name=clean(d.get("name"),60)
    if not re.fullmatch(r"[a-z0-9_]{4,32}",login) or not isinstance(password,str) or not 8<=len(password)<=128 or not name:
        return err("Логин: 4–32 латинских символа, цифры или _. Пароль: 8–128 символов. Укажите имя.")
    if "password_confirm" in d and d["password_confirm"]!=password:return err("Пароли не совпадают.")
    with db() as c:
        if not limit(c,"register:"+str(request.remote_addr),12,3600):return err("Слишком много попыток. Попробуйте позже.",429)
        try:
            uid=c.execute("INSERT INTO users(login,password,display_name,created) VALUES(?,?,?,?)",(login,generate_password_hash(password,method="scrypt"),name,int(time.time()))).lastrowid
        except sqlite3.IntegrityError:return err("Этот логин уже занят.",409)
        start(c,uid,d.get("remember") is True)
    return jsonify(ok=True),201
@app.post("/api/login")
def login():
    d=body();name=clean(d.get("login"),40).lower();password=d.get("password")
    if not isinstance(password,str) or len(password)>128:return err("Неверный логин или пароль.",401)
    with db() as c:
        if not limit(c,"login:"+str(request.remote_addr),40,900) or not limit(c,"account:"+name,8,900):return err("Слишком много попыток. Попробуйте позже.",429)
        u=c.execute("SELECT id,password FROM users WHERE login=?",(name,)).fetchone()
        if not u or not check_password_hash(u["password"],password):return err("Неверный логин или пароль.",401)
        c.execute("DELETE FROM attempts WHERE key=?",("account:"+name,))
        start(c,u["id"],d.get("remember") is True)
    return jsonify(ok=True)
@app.post("/api/logout")
def logout():
    with db() as c:
        if isinstance(session.get("token"),str):c.execute("DELETE FROM sessions WHERE token=?",(digest(session["token"]),))
    session.clear();return jsonify(ok=True)
@app.put("/api/profile")
def profile():
    d=body();name=clean(d.get("name"),60);city=clean(d.get("city"),60)
    if not name:return err("Укажите имя.")
    with db() as c:
        u=current(c)
        if not u:return err("Войдите в аккаунт.",401)
        c.execute("UPDATE users SET display_name=?,city=? WHERE id=?",(name,city,u["id"]))
    return jsonify(ok=True)

@app.get("/avatar/<key>")
def avatar_photo(key):
    from flask import Response
    if not re.fullmatch(r"[a-f0-9]{40}",key):return err("Фото не найдено.",404)
    with db() as c:p=c.execute("SELECT data FROM user_avatars WHERE key=?",(key,)).fetchone()
    return Response(p[0],mimetype="image/jpeg") if p else err("Фото не найдено.",404)
@app.get("/api/public-profile/<int:uid>")
def public_profile(uid):
    with db() as c:u=public_user(c,uid)
    return jsonify(user=u) if u else err("Профиль не найден.",404)
@app.put("/api/avatar")
def update_avatar():
    d=body()
    with db() as c:
        u=current(c)
        if not u:return err("Войдите в аккаунт.",401)
        if not limit(c,"avatar:"+str(u["id"]),20,3600):return err("Слишком много изменений. Попробуйте позже.",429)
        if d.get("remove") is True:
            c.execute("DELETE FROM user_avatars WHERE user_id=?",(u["id"],))
        else:
            try:
                raw=photo_bytes(d.get("photo"))
                with Image.open(BytesIO(raw)) as im:
                    out=BytesIO()
                    ImageOps.fit(im,(320,320),method=Image.Resampling.LANCZOS).save(out,"JPEG",quality=85)
                    data=out.getvalue()
            except (ValueError,OSError):return err("Не удалось прочитать фотографию.")
            c.execute("INSERT INTO user_avatars(user_id,key,data) VALUES(?,?,?) ON CONFLICT(user_id) DO UPDATE SET key=excluded.key,data=excluded.data",(u["id"],secrets.token_hex(20),data))
        return jsonify(ok=True,user=public_user(c,u["id"]))

# SILVER LIVE: persistent chat and atomic bidding, no commission or payments.
with db() as c:
    c.executescript("""
    CREATE TABLE IF NOT EXISTS live_photos(id TEXT PRIMARY KEY, data BLOB NOT NULL);
    CREATE TABLE IF NOT EXISTS live_auctions(id INTEGER PRIMARY KEY, owner INTEGER NOT NULL REFERENCES users(id),
      title TEXT NOT NULL, description TEXT NOT NULL, front TEXT NOT NULL REFERENCES live_photos(id),
      back TEXT NOT NULL REFERENCES live_photos(id), start_price INTEGER NOT NULL, step INTEGER NOT NULL,
      ends INTEGER NOT NULL, created INTEGER NOT NULL);
    CREATE TABLE IF NOT EXISTS live_bids(id INTEGER PRIMARY KEY, auction INTEGER NOT NULL REFERENCES live_auctions(id),
      bidder INTEGER NOT NULL REFERENCES users(id), amount INTEGER NOT NULL, created INTEGER NOT NULL);
    CREATE INDEX IF NOT EXISTS live_bids_auction ON live_bids(auction,id DESC);
    CREATE TABLE IF NOT EXISTS live_messages(id INTEGER PRIMARY KEY, author INTEGER NOT NULL REFERENCES users(id),
      text TEXT NOT NULL, photo TEXT REFERENCES live_photos(id), auction INTEGER REFERENCES live_auctions(id),
      created INTEGER NOT NULL);
    CREATE TABLE IF NOT EXISTS live_reports(message INTEGER NOT NULL REFERENCES live_messages(id),
      reporter INTEGER NOT NULL REFERENCES users(id), reason TEXT NOT NULL, created INTEGER NOT NULL,
      PRIMARY KEY(message,reporter));
    """)

def number(v,lo,hi):
    if type(v) is not int or not lo<=v<=hi:raise ValueError("Недопустимое число.")
    return v
def photo_bytes(v):
    if not isinstance(v,str) or not v.startswith("data:image/jpeg;base64,") or len(v)>650000:
        raise ValueError("Выберите фотографию JPEG.")
    try:
        raw=base64.b64decode(v.split(",",1)[1],validate=True)
        with Image.open(BytesIO(raw)) as im:
            if im.format!="JPEG" or im.width*im.height>8000000:raise ValueError()
            im=ImageOps.exif_transpose(im).convert("RGB")
            im.thumbnail((1000,1000))
            out=BytesIO();im.save(out,"JPEG",quality=85)
            return out.getvalue()
    except Exception:raise ValueError("Не удалось прочитать фотографию.")
def store_photo(c,b):
    key=secrets.token_hex(20);c.execute("INSERT INTO live_photos VALUES(?,?)",(key,b));return key
def auction_view(c,a,now):
    b=c.execute("SELECT b.amount,b.bidder,u.display_name FROM live_bids b JOIN users u ON u.id=b.bidder WHERE auction=? ORDER BY b.id DESC LIMIT 1",(a["id"],)).fetchone()
    count=c.execute("SELECT count(*) FROM live_bids WHERE auction=?",(a["id"],)).fetchone()[0]
    return {"id":a["id"],"owner":a["owner"],"seller":public_user(c,a["owner"]),"title":a["title"],"description":a["description"],
        "front":"/live/photo/"+a["front"],"back":"/live/photo/"+a["back"],"price":b["amount"] if b else a["start_price"],
        "next":b["amount"]+a["step"] if b else a["start_price"],"step":a["step"],"ends":a["ends"],
        "closed":now>=a["ends"],"count":count,"leader":b["display_name"] if b else None}
@app.get("/live")
def live():return send_from_directory(SITE,"live.html")
@app.get("/live.js")
def live_js():return send_from_directory(SITE,"live.js")
@app.get("/live.css")
def live_css():return send_from_directory(SITE,"live.css")
@app.get("/live/photo/<key>")
def live_photo(key):
    from flask import Response
    if not re.fullmatch(r"[a-f0-9]{40}",key):return err("Фото не найдено.",404)
    with db() as c:p=c.execute("SELECT data FROM live_photos WHERE id=?",(key,)).fetchone()
    return Response(p[0],mimetype="image/jpeg") if p else err("Фото не найдено.",404)
@app.get("/api/live/feed")
def live_feed():
    now=int(time.time())
    with db() as c:
        u=current(c)
        rows=c.execute("SELECT m.*,u.display_name,'/avatar/'||v.key AS avatar FROM live_messages m JOIN users u ON u.id=m.author LEFT JOIN user_avatars v ON v.user_id=u.id ORDER BY m.id DESC LIMIT 60").fetchall()
        items=[]
        for m in reversed(rows):
            a=c.execute("SELECT * FROM live_auctions WHERE id=?",(m["auction"],)).fetchone() if m["auction"] else None
            items.append({"id":m["id"],"author":m["display_name"],"author_id":m["author"],"avatar":m["avatar"],"founder":founder(m["author"]),"text":m["text"],"created":m["created"],
                "photo":"/live/photo/"+m["photo"] if m["photo"] else None,"auction":auction_view(c,a,now) if a else None})
        active=[auction_view(c,a,now) for a in c.execute("SELECT * FROM live_auctions WHERE ends>? ORDER BY ends LIMIT 30",(now,))]
    return jsonify(messages=items,active=active,now=now,user=dict(u) if u else None)
@app.post("/api/live/message")
def live_message():
    d=body();txt=clean(d.get("text"),1500)
    try:pic=photo_bytes(d["photo"]) if d.get("photo") else None
    except ValueError as e:return err(str(e))
    if not txt and not pic:return err("Напишите сообщение или добавьте фото.")
    with db() as c:
        u=current(c)
        if not u:return err("Войдите в аккаунт.",401)
        if not limit(c,"chat:"+str(u["id"]),15,60):return err("Слишком много сообщений.",429)
        key=store_photo(c,pic) if pic else None
        c.execute("INSERT INTO live_messages(author,text,photo,created) VALUES(?,?,?,?)",(u["id"],txt,key,int(time.time())))
    return jsonify(ok=True),201
@app.post("/api/live/auction")
def live_auction():
    d=body();title=clean(d.get("title"),100);description=clean(d.get("description"),1500)
    if not title:return err("Укажите название монеты.")
    try:
        price=number(d.get("price"),1,1000000000);step=number(d.get("step"),1,1000000000)
        duration=number(d.get("minutes"),60,10080)
        front=photo_bytes(d.get("front"));back=photo_bytes(d.get("back"))
        if front==back:return err("Добавьте разные фотографии обеих сторон.")
    except ValueError as e:return err(str(e))
    now=int(time.time())
    with db() as c:
        u=current(c)
        if not u:return err("Войдите в аккаунт.",401)
        if not limit(c,"auctions:"+str(u["id"]),5,86400):return err("Лимит новых аукционов на сегодня.",429)
        a=c.execute("INSERT INTO live_auctions(owner,title,description,front,back,start_price,step,ends,created) VALUES(?,?,?,?,?,?,?,?,?)",
            (u["id"],title,description,store_photo(c,front),store_photo(c,back),price,step,now+duration*60,now)).lastrowid
        c.execute("INSERT INTO live_messages(author,text,auction,created) VALUES(?,?,?,?)",(u["id"],"",a,now))
    return jsonify(id=a),201
@app.post("/api/live/bid")
def live_bid():
    d=body()
    try:aid=number(d.get("id"),1,2**53-1);amount=number(d.get("amount"),1,1000000000)
    except ValueError as e:return err(str(e))
    with db() as c:
        c.execute("BEGIN IMMEDIATE")
        u=current(c)
        if not u:return err("Войдите в аккаунт.",401)
        if not limit(c,"bid:"+str(u["id"]),25,60):return err("Слишком много ставок.",429)
        a=c.execute("SELECT * FROM live_auctions WHERE id=?",(aid,)).fetchone()
        now=int(time.time())
        if not a:return err("Аукцион не найден.",404)
        if now>=a["ends"]:return err("Торги завершены.",409)
        if a["owner"]==u["id"]:return err("Нельзя ставить на свой лот.",403)
        b=c.execute("SELECT amount,bidder FROM live_bids WHERE auction=? ORDER BY id DESC LIMIT 1",(aid,)).fetchone()
        if b and b["bidder"]==u["id"]:return err("Ваша ставка уже лидирует.",409)
        minimum=b["amount"]+a["step"] if b else a["start_price"]
        if amount<minimum:return err("Ставка устарела. Обновите торги.",409)
        c.execute("INSERT INTO live_bids(auction,bidder,amount,created) VALUES(?,?,?,?)",(aid,u["id"],amount,now))
        if a["ends"]-now<60:c.execute("UPDATE live_auctions SET ends=? WHERE id=?",(now+60,aid))
    return jsonify(ok=True),201
@app.get("/api/live/bids/<int:aid>")
def live_bids(aid):
    with db() as c:
        rows=c.execute("SELECT b.amount,b.created,u.display_name FROM live_bids b JOIN users u ON u.id=b.bidder WHERE b.auction=? ORDER BY b.id DESC LIMIT 100",(aid,)).fetchall()
    return jsonify(bids=[dict(b) for b in rows])
@app.post("/api/live/report")
def live_report():
    d=body()
    try:mid=number(d.get("id"),1,2**53-1)
    except ValueError as e:return err(str(e))
    reason=clean(d.get("reason"),300)
    if not reason:return err("Укажите причину жалобы.")
    with db() as c:
        u=current(c)
        if not u:return err("Войдите в аккаунт.",401)
        if not c.execute("SELECT 1 FROM live_messages WHERE id=?",(mid,)).fetchone():return err("Сообщение не найдено.",404)
        c.execute("INSERT OR REPLACE INTO live_reports VALUES(?,?,?,?)",(mid,u["id"],reason,int(time.time())))
    return jsonify(ok=True)
