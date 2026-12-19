"""List locally served model IDs. No redirects, proxies, credentials or prompts."""
import asyncio
import json
import re
from urllib.parse import urlsplit
import httpx
from .config import _is_loopback, load_config

VENDORS=("ollama","lmstudio","vllm")


async def models(client,base,vendor):
    parts=urlsplit(base)
    if not _is_loopback(parts.hostname) or parts.scheme not in ("http","https") or parts.username is not None or parts.query or parts.fragment:
        return []
    async with client.stream("GET",base.rstrip("/")+"/models") as response:
        if response.status_code!=200:
            return []
        raw=bytearray()
        async for part in response.aiter_bytes():
            if len(raw)+len(part)>256000:
                return []
            raw.extend(part)
    names=[]
    for row in json.loads(raw)["data"]:
        model=row.get("id") if isinstance(row,dict) else None
        if isinstance(model,str) and re.fullmatch(r"[a-zA-Z0-9_][a-zA-Z0-9_./:+@-]{0,95}",model):
            spec=vendor+":"+model
            if spec not in names:
                names.append(spec)
        if len(names)>=9:
            break
    return names


async def discover(config,transport=None,*,include_llama=False):
    async with httpx.AsyncClient(trust_env=False,follow_redirects=False,timeout=1.6,transport=transport) as client:
        async def scan(v):
            try:
                return await asyncio.wait_for(models(client,config.base_url(v),v),2.5)
            except (httpx.HTTPError,TimeoutError,LookupError,ValueError,TypeError):
                return []
        vendors=VENDORS+("llamacpp",) if include_llama else VENDORS
        return [s for group in await asyncio.gather(*(scan(v) for v in vendors)) for s in group]


if __name__=="__main__":
    print(json.dumps(asyncio.run(discover(load_config(),include_llama=True))))
