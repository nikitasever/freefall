"""One performance profile per worker process; never changes input safety policy."""
import os
from typing import NamedTuple


class Speed(NamedTuple):
    silence:int
    frame:float
    priority_frame:float
    highlight:float
    step:float
    lanes:int
    renders:int


PROFILES={
    "economy": Speed(38,.30,.15,.095,.24,1,1),
    "balanced": Speed(23,.15,.065,.075,.14,2,2),
    "turbo": Speed(12,.024,.016,.038,.045,2,2),
}
# Scripts invoked by previous releases retain their original pacing.
LEGACY=Speed(38,.22,.075,.095,.20,2,2)


def profile():
    return PROFILES.get(os.getenv("FREEFALL_SPEED","").lower(),LEGACY)


def polls(delay,count):
    """Front-load checks, retaining the original total wait for slow programs."""
    mode=profile()
    if mode is LEGACY:
        return (delay,)*count
    total=delay*count
    if mode is PROFILES["economy"]:
        n=max(1,count-2)
        return (total/n,)*n
    first=min(delay,.025 if mode is PROFILES["turbo"] else .065)
    waits=[]
    while total>first*1.35:
        waits.append(first)
        total-=first
        first=min(delay*1.5,first*1.65)
    return (*waits,total)
