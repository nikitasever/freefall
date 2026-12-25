"""Numerical system identification fixture. Never opens a device or writes audio."""
import ctypes as c,random,math,sys
lib=c.CDLL(sys.argv[1])
lib.new_filter.restype=c.c_void_p
lib.clean_frame.argtypes=[c.c_void_p]*4
lib.free_filter.argtypes=[c.c_void_p]
s=lib.new_filter()
assert s
rng=random.Random(651)
A=c.c_int16*160
ref=[0]*3000
error=original=0
cross=power=0
for frame in range(1000):
    x=[rng.randint(-10500,10500) for _ in range(160)]
    ref.extend(x)
    near=[rng.randint(-3600,3600) if frame>=800 else 0 for _ in x]
    y=[int(.51*ref[-160+i-512]+.19*ref[-160+i-1201]+.08*ref[-160+i-2250])+v for i,v in enumerate(near)]
    out=A()
    lib.clean_frame(s,A(*y),A(*x),out)
    if 600<=frame<800:
        error+=sum(n*n for n in out)
        original+=sum(n*n for n in y)
    if frame>=800:
        power+=sum(n*n for n in near)
        cross+=sum(n*m for n,m in zip(near,out))
lib.free_filter(s)
erle=10*math.log10(original/max(1,error))
print("ERLE %.2f dB; independent component gain %.3f"%(erle,cross/power))
assert erle>12 and cross/power>.55
