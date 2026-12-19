"""One in-flight model request per identical input within one economy session."""
import asyncio
from contextvars import ContextVar

current=ContextVar("economy53",default=None)

class Shared:
    def __init__(self,report):
        self.live={}
        self.report=report

    async def request(self,key,call):
        entry=self.live.get(key)
        if entry is None or entry[0].done():
            entry=[asyncio.create_task(call()),0]
            self.live[key]=entry
        else:self.report()
        entry[1]+=1
        try:return await asyncio.shield(entry[0])
        finally:
            entry[1]-=1
            if not entry[1]:
                if self.live.get(key) is entry:self.live.pop(key,None)
                if not entry[0].done():entry[0].cancel()
                await asyncio.gather(entry[0],return_exceptions=True)
