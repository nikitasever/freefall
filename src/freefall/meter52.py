"""Local amplitude envelope for the panel. Never forwards PCM."""
from array import array
import math

class Meter:
    def __init__(self):
        self.n=0
        self.peak=0

    def feed(self,pcm):
        samples=array("h",pcm[:len(pcm)//2*2])
        if samples:
            rms=math.sqrt(sum(v*v for v in samples)/len(samples))/32768
            self.peak=max(self.peak,min(100,round(100*math.log1p(30*rms)/math.log(10))))
        self.n+=1
        if self.n==3:
            level=self.peak
            self.n=self.peak=0
            return level
