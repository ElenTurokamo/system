import asyncio,base64,collections,json,os,re,secrets,shutil,sqlite3,time
from datetime import datetime,timedelta
from zoneinfo import ZoneInfo
import httpx
from fastapi import FastAPI,Request
from fastapi.responses import FileResponse,Response,StreamingResponse

E=os.getenv; TZ=ZoneInfo("Asia/Almaty"); USER=E("DASHBOARD_USER","admin"); PW=E("DASHBOARD_PASSWORD","")
if len(PW)<10: raise SystemExit("DASHBOARD_PASSWORD: минимум 10 символов")
BOT_DB=E("BOT_DB","/data/bot/db.sql"); HIST=E("HIST_DB","/history/metrics.db"); KEEP=float(E("RETENTION_DAYS","30")); HOST=E("HOST","/host")
docker=httpx.AsyncClient(base_url=E("DOCKER_URL","http://docker-proxy:2375"),timeout=8)
state={}; prev={}
read=lambda f:open(f"{HOST}/{f}").read()

def system():
    cpu={l.split()[0]:list(map(int,l.split()[1:9])) for l in read("stat").splitlines() if l.startswith("cpu")}
    def pct(k):
        a=prev.get("cpu",{}).get(k,[0]*8); d=[x-y for x,y in zip(cpu[k],a)]
        return round(100*(1-(d[3]+d[4])/max(sum(d),1)),1)
    m={l.split(":")[0]:int(l.split()[1])*1024 for l in read("meminfo").splitlines()}
    net=[l.split(":") for l in read("netdev").splitlines()[2:]]
    net=[v.split() for n,v in net if not n.strip().startswith(("lo","veth","br-","docker"))]
    rx,tx=sum(int(v[0]) for v in net),sum(int(v[8]) for v in net); now=time.time()
    r0,t0,at=prev.get("net",(rx,tx,now-1)); du=shutil.disk_usage(f"{HOST}/disk")
    s=dict(cpu=pct("cpu"),cores=[pct(k) for k in cpu if k!="cpu"],
      ram_total=m["MemTotal"],ram_used=m["MemTotal"]-m["MemAvailable"],ram_free=m["MemAvailable"],
      swap_total=m["SwapTotal"],swap_used=m["SwapTotal"]-m["SwapFree"],
      disk_total=du.total,disk_used=du.used,disk_free=du.free,rx=rx,tx=tx,
      rx_s=max(rx-r0,0)/(now-at),tx_s=max(tx-t0,0)/(now-at),
      load=read("loadavg").split()[:3],uptime=float(read("uptime").split()[0]))
    s["ram"]=round(100*s["ram_used"]/s["ram_total"],1); s["disk"]=round(100*du.used/du.total,1)
    prev.update(cpu=cpu,net=(rx,tx,now)); return s

async def containers():
    async def one(c):
        i=(await docker.get(f"/containers/{c['Id']}/json")).json()
        r=dict(name=c["Names"][0][1:],state=i["State"]["Status"],health=i["State"].get("Health",{}).get("Status"),
          started=i["State"]["StartedAt"],restarts=i["RestartCount"],cpu=None,ram=None)
        if r["state"]=="running":
            x=(await docker.get(f"/containers/{c['Id']}/stats?stream=false")).json()
            a,b=x["cpu_stats"],x["precpu_stats"]
            d=a["cpu_usage"]["total_usage"]-b["cpu_usage"]["total_usage"]
            sd=a.get("system_cpu_usage",0)-b.get("system_cpu_usage",0)
            r["cpu"]=round(100*d*a.get("online_cpus",1)/sd,1) if sd else 0
            ms=x["memory_stats"]; r["ram"]=ms.get("usage",0)-ms.get("stats",{}).get("inactive_file",0)
        return r
    return await asyncio.gather(*map(one,(await docker.get("/containers/json?all=1")).json()))

SECRET=re.compile(r"\d{6,}:[\w-]{30,}|gh[pousr]_\w+|github_pat_\w+|(?<=://)[^/\s]+@|(?i:(?<=token=)|(?<=password=))\S+|\b\d{7,}\b")
LINE=re.compile(r"(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d),\d+ \| (\w+) \| (\S+) \| (.*)")
async def logs(tail=1000,since=0):
    r=await docker.get("/containers/solo_leveling_bot/logs",params=dict(stdout=1,stderr=1,timestamps=1,tail=tail,since=since))
    r.raise_for_status()
    return await asyncio.to_thread(parse,r.content)

def parse(b):
    raw=bytearray(); i=0
    while i+8<=len(b):
        n=int.from_bytes(b[i+4:i+8],"big"); raw+=b[i+8:i+8+n]; i+=8+n
    out=[]
    for l in raw.decode("utf-8","replace").splitlines():
        ts,_,text=l.partition(" "); text=SECRET.sub("***",text); m=LINE.match(text)
        if m or not out or not (text.startswith((" ","Traceback")) or re.match(r"[\w.]*(Error|Exception)\b|During |The above |$",text)):
            out.append(dict(ts=ts,level=m[2] if m else "INFO",name=m[3] if m else "stderr",msg=m[4] if m else text,trace=""))
        elif len(out[-1]["trace"])<20000: out[-1]["trace"]+=text+"\n"
    return out

def day(s):
    if not s: return None
    d=datetime.fromisoformat(s); return (d.astimezone(TZ) if d.tzinfo else d).date()

def analytics():
    c=sqlite3.connect(f"file:{BOT_DB}?mode=ro",uri=True,timeout=3)
    try:
        U=c.execute("select user_id,registered_at,level,xp,gender from users").fetchall()
        C=c.execute("select user_id,status,started_at,completed_at from challenges").fetchall()
        S=c.execute("select user_id,date from daily_stats").fetchall()
    finally: c.close()
    today=datetime.now(TZ).date(); reg={u[0]:day(u[1]) for u in U}
    act={(u,day(t)) for u,_,a,b in C for t in (a,b) if t}|{(u,day(d)) for u,d in S}
    active=lambda n:len({u for u,d in act if d and 0<=(today-d).days<n})
    ok=[x for x in C if (x[1] or "").startswith("completed")]; bad=[x for x in C if x[1] in ("expired","gave_up")]
    dur=[(datetime.fromisoformat(b)-datetime.fromisoformat(a)).total_seconds()/60 for _,_,a,b in ok if a and b]
    avg=lambda v:round(sum(v)/len(v),1) if v else None
    N=collections.Counter(reg.values()); CR=collections.Counter(day(x[2]) for x in C)
    DN=collections.Counter(day(x[3]) for x in ok); FL=collections.Counter(day(x[2]) for x in bad)
    A=collections.defaultdict(set)
    for u,d in act: A[d].add(u)
    first=min([d for d in [*reg.values(),*A] if d]+[today-timedelta(29)]); days=[]
    for n in range((today-first).days,-1,-1):
        d=today-timedelta(n); a=A.get(d,set())
        days.append(dict(day=str(d),new=N[d],active=len(a),returning=sum(1 for u in a if reg.get(u) and reg[u]<d),created=CR[d],done=DN[d],failed=FL[d]))
    g=collections.Counter(u[4] or "не указан" for u in U)
    return dict(users=len(U),a24=active(1),a7=active(7),a30=active(30),today=CR[today],done=len(ok),failed=len(bad),gender=g,
      success=round(100*len(ok)/(len(ok)+len(bad)),1) if ok or bad else None,
      per_user=round(len(C)/len(U),1) if U else 0,minutes=avg(dur),level=avg([u[2] for u in U if u[2] is not None]),xp=avg([u[3] for u in U if u[3] is not None]),days=days)

def history(sql,*a):
    c=sqlite3.connect(HIST)
    with c: r=c.execute(sql,a).fetchall()
    c.close(); return r

async def collect():
    history("create table if not exists m(t real primary key,v text)")
    history("create table if not exists e(ts text,t real,name text,msg text,unique(ts,msg))")
    n=0
    while True:
        errors={}
        async def safe(k,coro):
            try: state[k]=await coro
            except Exception as e: errors[k]=type(e).__name__
        await safe("system",asyncio.to_thread(system))
        await safe("containers",containers())
        if n%6==0:
            await safe("stats",asyncio.to_thread(analytics))
            await safe("errors",count_errors())
        state.update(at=time.time(),failures=errors)
        s=state.get("system")
        if s:
            v={k:s[k] for k in("cpu","ram","disk","rx_s","tx_s")}
            v.update(users=state.get("stats",{}).get("users"),errors=state.get("errors"),
              containers={c["name"]:[c["cpu"],c["ram"]] for c in state.get("containers",[])})
            history("insert into m values(?,?)",time.time(),json.dumps(v))
        history("delete from m where t<?",time.time()-86400*KEEP)
        history("delete from e where t<?",time.time()-86400*KEEP)
        n+=1; await asyncio.sleep(5)

def save_errors(found):
    c=sqlite3.connect(HIST)
    with c:
        c.executemany("insert or ignore into e values(?,?,?,?)",[(x["ts"],datetime.fromisoformat(x["ts"][:19]+"+00:00").timestamp(),x["name"],x["msg"][:300]) for x in found if x["level"] in("ERROR","CRITICAL")])
    n=c.execute("select count(*) from e where t>?",(time.time()-86400,)).fetchone()[0]; c.close(); return n

async def count_errors():
    now=int(time.time())
    found=await logs(20000,max(prev.get("seen",0)-60,now-86400)); prev["seen"]=now
    return await asyncio.to_thread(save_errors,found)

async def life(app):
    t=asyncio.create_task(collect()); yield; t.cancel()
app=FastAPI(lifespan=life,docs_url=None,redoc_url=None,openapi_url=None)

@app.middleware("http")
async def auth(req:Request,nxt):
    if req.url.path=="/health": return await nxt(req)
    good="Basic "+base64.b64encode(f"{USER}:{PW}".encode()).decode()
    if not secrets.compare_digest(req.headers.get("authorization","").encode(),good.encode()):
        await asyncio.sleep(1); return Response(status_code=401,headers={"WWW-Authenticate":"Basic"})
    return await nxt(req)

@app.get("/health")
def health(): return {"ok":True}
@app.get("/")
def index(): return FileResponse("index.html")
@app.get("/api/stream")
async def stream():
    async def gen():
        while True:
            yield f"data: {json.dumps(state)}\n\n"; await asyncio.sleep(5)
    return StreamingResponse(gen(),media_type="text/event-stream")
@app.get("/api/logs")
async def api_logs():
    try: return await logs()
    except Exception: return Response("Логи недоступны",502)
@app.get("/api/history")
def api_history(hours:float=1):
    now=time.time(); start=now-min(hours,KEEP*24)*3600; b=max((now-start)/240,5)
    keys=dict(cpu="$.cpu",ram="$.ram",disk="$.disk",rx_s="$.rx_s",tx_s="$.tx_s",users="$.users",
      bot_cpu="$.containers.solo_leveling_bot[0]",bot_ram="$.containers.solo_leveling_bot[1]")
    cols=",".join(f"avg(json_extract(v,'{p}'))" for p in keys.values())
    rows=history(f"select min(t),{cols} from m where t>? group by cast(t/? as int) order by 1",start,b)
    bad=dict(history("select cast(t/? as int),count(*) from e where t>? group by 1",b,start))
    return [dict(zip(["t",*keys],r),errors=bad.get(int(r[0]//b),0)) for r in rows]
@app.get("/api/users")
def users():
    c=sqlite3.connect(f"file:{BOT_DB}?mode=ro",uri=True,timeout=3); c.row_factory=sqlite3.Row
    q=lambda sql:[dict(r) for r in c.execute(sql)]
    try:
        U=q("select user_id,username,first_name,gender,height_cm,weight_kg,registered_at,level,xp,streak,penalty_until from users order by registered_at desc")
        C=q("select user_id,status,started_at,completed_at from challenges order by id desc")
        T={r["user_id"]:r for r in q("select user_id,sum(pushups) pushups,sum(squats) squats,sum(abs) abs,sum(pullups) pullups,sum(running) running,sum(chess) chess,sum(reading) reading,max(date) last from daily_stats group by user_id")}
    finally: c.close()
    for u in U:
        mine=[x for x in C if x["user_id"]==u["user_id"]]; t=T.get(u["user_id"],{})
        seen=[v[:10] for x in mine for v in (x["started_at"],x["completed_at"]) if v]+([t["last"]] if t.get("last") else [])
        u.update(total=len(mine),done=sum((x["status"] or "").startswith("completed") for x in mine),failed=sum(x["status"] in("expired","gave_up") for x in mine),
          last=max(seen,default=None),sums={k:v for k,v in t.items() if k not in("user_id","last")},recent=mine[:10])
    return U
@app.get("/api/info")
def info():
    return dict(keep=KEEP,size=os.path.getsize(HIST),first=history("select min(t) from m")[0][0],
      errors=history("select t,name,msg from e order by t desc limit 20"))
