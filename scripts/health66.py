"""No inference requests. An optional TCP/TLS handshake does not send an API key."""
import sys,os,argparse,socket,ssl,time
from pathlib import Path
from urllib.parse import urlsplit
from freefall import limits66
from freefall.config import load_config
from freefall.providers import split_spec,VENDORS

def network(url):
    u=urlsplit(url)
    if not u.hostname or u.scheme not in ("http","https"):raise ValueError("Endpoint")
    start=time.monotonic()
    with socket.create_connection((u.hostname,u.port or (443 if u.scheme=="https" else 80)),timeout=4) as sock:
        if u.scheme=="https":
            with ssl.create_default_context().wrap_socket(sock,server_hostname=u.hostname):pass
    return f"{u.hostname} · {int(1000*(time.monotonic()-start))} ms"

def audio():
    import sounddevice as sd
    mic,out=sd.query_devices(kind="input"),sd.query_devices(kind="output")
    sd.check_input_settings(channels=1,samplerate=mic["default_samplerate"],dtype="int16")
    return f'{mic["name"]} → {out["name"]}'

def model():
    c=load_config()
    vendor,model=split_spec(c.provider)
    if vendor not in VENDORS or not model:raise ValueError("Model configuration")
    return vendor+" · "+model+" · "+("key present / ключ задан" if c.api_key(vendor) else "check credentials / проверьте доступ")

def endpoint():
    c=load_config()
    vendor,_=split_spec(c.provider)
    url=c.base_url(vendor) or {"openrouter":"https://openrouter.ai","google":"https://generativelanguage.googleapis.com","gemini":"https://generativelanguage.googleapis.com","openai":"https://api.openai.com","anthropic":"https://api.anthropic.com"}.get(vendor,"")
    return network(url)

DEFAULT_ENDPOINTS = (
    ("Gemini API", "https://generativelanguage.googleapis.com"),
    ("OpenRouter", "https://openrouter.ai"),
    ("OpenAI API", "https://api.openai.com"),
)

def all_endpoints(probe=None):
    fn = probe or network
    proxy_set = any(os.environ.get(k) for k in ("HTTPS_PROXY", "HTTP_PROXY", "ALL_PROXY", "https_proxy", "http_proxy", "all_proxy"))
    lines = [f"Proxy · {'configured / задан' if proxy_set else 'direct / напрямую'}"]
    any_ok = False
    for label, url in DEFAULT_ENDPOINTS:
        try:
            lines.append(f"{label} · {fn(url)}")
            any_ok = True
        except Exception as exc:
            lines.append(f"{label} · Ошибка / Failed · {type(exc).__name__}")
    return any_ok, "\n".join(lines)

def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("--network",action="store_true")
    parser.add_argument("--all-endpoints",action="store_true")
    parser.add_argument("--limit",type=int)
    args=parser.parse_args()
    summary=limits66.usage(cap=args.limit)
    print("API · UTC",summary["day"],"· Запросы / Requests",summary["calls"],"· Лимит / Limit",summary["limit"],"· Сумма максимумов токенов / Output ceilings",summary["output_ceiling"])
    print("Live · Вызовы / Calls",summary["live_calls"],"· Токены вход/выход / Tokens in/out",f"{summary['live_input_tokens']}/{summary['live_output_tokens']}")
    if args.limit is not None:return 0
    checks=[("Микрофон / Microphone",audio),("Модель / Model",model)]
    if args.network:checks.append(("Соединение / Connection",endpoint))
    failed=False
    for name,check in checks:
        try:print(name,"·",check())
        except Exception as exc:
            failed=True
            print(name,"· Ошибка / Failed ·",type(exc).__name__)
    if args.all_endpoints:
        ok,report=all_endpoints()
        print(report)
        if not ok:failed=True
    return int(failed)
if __name__=="__main__":sys.exit(main())
