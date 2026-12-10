"""Состояние, блокировка, атомарная запись и переходы инцидентов."""
import fcntl, json, os, tempfile, time
from pathlib import Path

def empty_state():
    return {"version":1,"checks":{},"queue":[],"last_daily":None,"last_checked":{}}

def valid_state(data):
    if not isinstance(data,dict) or data.get("version") != 1: return False
    if not isinstance(data.get("checks"),dict) or not isinstance(data.get("queue"),list): return False
    if not isinstance(data.get("last_checked",{}),dict): return False
    if data.get("last_daily") is not None and not isinstance(data["last_daily"],str): return False
    for name,item in data["checks"].items():
        if not isinstance(name,str) or not isinstance(item,dict) or item.get("status") not in ("OK","BAD"): return False
        if not isinstance(item.get("failures",0),int): return False
    for item in data["queue"]:
        if not isinstance(item,dict) or not isinstance(item.get("channel"),str) or not isinstance(item.get("event"),dict): return False
        if not isinstance(item.get("attempts",0),int) or not isinstance(item.get("next_attempt",0),(int,float)): return False
        if "created_at" in item and not isinstance(item["created_at"],(int,float)): return False
    return True

class StateStore:
    def __init__(self,path):
        self.path=Path(path); self.lock_path=self.path.with_suffix(".lock"); self.recovered_corrupt=False
    def locked(self):
        self.path.parent.mkdir(parents=True,exist_ok=True)
        return _Lock(self.lock_path)
    def load(self):
        self.recovered_corrupt=False
        if not self.path.exists(): return empty_state()
        try:
            data=json.loads(self.path.read_text(encoding="utf-8"))
            if not valid_state(data): raise ValueError("invalid state structure")
            data.setdefault("last_checked",{})
            return data
        except (OSError,UnicodeError,json.JSONDecodeError,ValueError,TypeError):
            target=self.path.with_name(self.path.name+".corrupt-"+str(time.time_ns()))
            try: os.replace(self.path,target)
            except OSError: pass
            self.recovered_corrupt=True
            return empty_state()
    def save(self,data):
        self.path.parent.mkdir(parents=True,exist_ok=True)
        fd,tmp=tempfile.mkstemp(prefix=".state-",dir=str(self.path.parent))
        try:
            with os.fdopen(fd,"w",encoding="utf-8") as stream:
                json.dump(data,stream,ensure_ascii=False,separators=(",",":")); stream.flush(); os.fsync(stream.fileno())
            os.chmod(tmp,0o600); os.replace(tmp,self.path)
        finally:
            if os.path.exists(tmp): os.unlink(tmp)

class _Lock:
    def __init__(self,path): self.path=path; self.stream=None
    def __enter__(self):
        self.stream=open(self.path,"a+",encoding="ascii")
        try: fcntl.flock(self.stream,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except Exception: self.stream.close(); raise
        return self
    def __exit__(self,*_):
        fcntl.flock(self.stream,fcntl.LOCK_UN); self.stream.close()

def transition(data,name,ok,now):
    item=data.setdefault("checks",{}).setdefault(name,{"status":"OK","failures":0,"since":None,"reminded":None})
    events=[]
    if ok:
        if item["status"]=="BAD": events.append({"kind":"recovered","check":name,"since":item.get("since")})
        item.update(status="OK",failures=0,since=None,reminded=None); return events
    item["failures"]+=1
    if item["failures"]>=3 and item["status"]!="BAD":
        item.update(status="BAD",since=now,reminded=now); events.append({"kind":"bad","check":name})
    elif item["status"]=="BAD" and now-(item.get("reminded") if item.get("reminded") is not None else now)>=21600:
        item["reminded"]=now; events.append({"kind":"reminder","check":name})
    return events

def enqueue(data,event,channels=None,now=None):
    selected=("telegram","max") if channels is None else sorted(channels)
    created=time.time() if now is None else now
    for channel in selected:
        data["queue"].append({"channel":channel,"event":event,"attempts":0,"next_attempt":0,"created_at":created})
