import os, re, secrets, sqlite3, time, hashlib, hmac, json
from pathlib import Path
from contextlib import contextmanager
from flask import Flask, request, session, jsonify, send_from_directory
from werkzeug.security import generate_password_hash, check_password_hash

app=Flask(__name__)
app.config.update(SECRET_KEY=os.environ.get("SILVER_SECRET"), SESSION_COOKIE_SECURE=True,
    SESSION_COOKIE_HTTPONLY=True, SESSION_COOKIE_SAMESITE="Lax",
    MAX_CONTENT_LENGTH=2*1024*1024, PERMANENT_SESSION_LIFETIME=86400)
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
        """)
init()

def err(msg,status=400):return jsonify(error=msg),status
def body():return request.get_json(silent=True) or {}
def clean(v,maxlen):return str(v).strip()[:maxlen] if isinstance(v,str) else ""
def digest(t):return hashlib.sha256(t.encode()).hexdigest()
def current(c):
    token=session.get("token")
    if not isinstance(token,str):return None
    return c.execute("SELECT u.id,u.login,u.display_name,u.city FROM sessions s JOIN users u ON u.id=s.user_id WHERE s.token=? AND s.expires>?",(digest(token),int(time.time()))).fetchone()
def limit(c,key,maxcount,window):
    now=int(time.time());c.execute("DELETE FROM attempts WHERE reset<=?",(now,))
    c.execute("INSERT INTO attempts(key,count,reset) VALUES(?,1,?) ON CONFLICT(key) DO UPDATE SET count=count+1",(key,now+window))
    return c.execute("SELECT count FROM attempts WHERE key=?",(key,)).fetchone()[0]<=maxcount
def start(c,uid):
    token=secrets.token_urlsafe(32);session.clear();session["token"]=token;session.permanent=True
    c.execute("DELETE FROM sessions WHERE expires<=?",(int(time.time()),))
    c.execute("INSERT INTO sessions VALUES(?,?,?)",(digest(token),uid,int(time.time())+86400))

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
    r.headers["Content-Security-Policy"]="default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; frame-ancestors 'none'; base-uri 'none'; form-action 'self'"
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
    if not re.fullmatch(r"[a-z0-9_]{4,32}",login) or not isinstance(password,str) or not 12<=len(password)<=128 or not name:
        return err("Логин: 4–32 латинских символа, цифры или _. Пароль: 12–128 символов. Укажите имя.")
    with db() as c:
        if not limit(c,"register:"+str(request.remote_addr),12,3600):return err("Слишком много попыток. Попробуйте позже.",429)
        try:
            uid=c.execute("INSERT INTO users(login,password,display_name,created) VALUES(?,?,?,?)",(login,generate_password_hash(password,method="scrypt"),name,int(time.time()))).lastrowid
        except sqlite3.IntegrityError:return err("Этот логин уже занят.",409)
        start(c,uid)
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
        start(c,u["id"])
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
