"""Каналы доставки с независимой обработкой ошибок."""
import json, urllib.parse, urllib.request

class Channel:
    name="channel"
    def send(self,message): raise NotImplementedError

class TelegramChannel(Channel):
    name="telegram"
    def __init__(self,token,chat): self.token,self.chat=token,chat
    def send(self,message):
        if not self.token or not self.chat: raise RuntimeError("Telegram credentials are not configured")
        endpoint="https://api.telegram.org/bot"+self.token+"/sendMessage"
        body=json.dumps({"chat_id":self.chat,"text":message}).encode("utf-8")
        request=urllib.request.Request(endpoint,data=body,headers={"Content-Type":"application/json"})
        try:
            with urllib.request.urlopen(request,timeout=5) as response: result=json.loads(response.read(16384).decode("utf-8"))
            if not result.get("ok"): raise ValueError("API rejected message")
        except Exception: raise RuntimeError("Telegram delivery failed") from None

class MaxChannel(Channel):
    name="max"
    API_URL="https://platform-api2.max.ru/messages"
    def __init__(self,token,chat,opener=None,user=False):
        # user=True: chat трактуется как user_id (личный диалог), иначе как chat_id (чат или канал)
        self.token,self.chat,self.opener,self.user=token,chat,opener or urllib.request.urlopen,user
    def send(self,message):
        if not self.token or not self.chat: raise RuntimeError("MAX credentials are not configured")
        try:
            query=urllib.parse.urlencode({("user_id" if self.user else "chat_id"):self.chat})
            body=json.dumps({"text":message},ensure_ascii=False).encode("utf-8")
            request=urllib.request.Request(self.API_URL+"?"+query,data=body,headers={"Authorization":self.token,"Content-Type":"application/json"},method="POST")
            with self.opener(request,timeout=5) as response:
                status=getattr(response,"status",200); payload=json.loads(response.read(16384).decode("utf-8"))
            if status!=200 or (isinstance(payload,dict) and payload.get("success") is False): raise ValueError("MAX API rejected message")
        except Exception: raise RuntimeError("MAX delivery failed") from None

def configured_channels(env):
    channels=[]
    if env.get("STORAZH_TG_TOKEN") and env.get("STORAZH_TG_CHAT"): channels.append(TelegramChannel(env["STORAZH_TG_TOKEN"],env["STORAZH_TG_CHAT"]))
    if env.get("STORAZH_MAX_TOKEN") and env.get("STORAZH_MAX_USER"): channels.append(MaxChannel(env["STORAZH_MAX_TOKEN"],env["STORAZH_MAX_USER"],user=True))
    elif env.get("STORAZH_MAX_TOKEN") and env.get("STORAZH_MAX_CHAT"): channels.append(MaxChannel(env["STORAZH_MAX_TOKEN"],env["STORAZH_MAX_CHAT"]))
    return channels
