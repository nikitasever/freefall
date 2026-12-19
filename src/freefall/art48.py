"""Reproducible, offline editorial artwork and topic palettes."""
import hashlib,io,math,random,re
from PIL import Image,ImageDraw

# Ink, primary, paper, highlight, second accent
PALETTES={
    "природа":("103F38","137060","F7F5E9","D7EF88","FFB55F"),
    "технологии":("122143","2858B1","F0F6FF","7FE3F0","FE9774"),
    "финансы":("172F4C","12635E","F5F6F1","AAE8D2","FBAD63"),
    "культура":("411F3E","983758","FFF2E6","FEC79A","FF8C77"),
    "образование":("262F58","4C4F9B","F7F4EF","A4D9FB","FFBF53"),
}
PATTERNS={
    "природа":r"эколог|энерг|ветр|лес|климат|природ|растен|вод[аы]|воздух|solar|energy|climate",
    "технологии":r"робот|данн|нейросет|разработ|технолог|цифров|программ|код\b|\bии\b|software|tech",
    "финансы":r"бюджет|выручк|затрат|продаж|банк|прибыл|инвест|финанс|доход|экономик|finance|sales",
    "культура":r"культур|музе|искусств|фестивал|театр|дизайн|выставк|архитектур|culture|music",
    "образование":r"обучен|образован|курс|школ|книг|библиотек|учеб|студент|education|school"
}

def choose(text):
    scores={name:len(re.findall(pattern,text,re.I)) for name,pattern in PATTERNS.items()}
    return max(scores,key=scores.get) if any(scores.values()) else "образование"

def mix(a,b,t):
    return tuple(round(int(a[i:i+2],16)*(1-t)+int(b[i:i+2],16)*t) for i in (0,2,4))

def art(topic,theme,variant=0):
    ink,main,paper,light,sun=PALETTES[theme]
    rnd=random.Random(hashlib.sha256((topic+str(variant)).encode()).digest())
    w,h=1800,1500
    im=Image.new("RGB",(w,h))
    g=ImageDraw.Draw(im)
    for y in range(h):g.line((0,y,w,y),fill=mix(main if variant%2 else ink,light,y/h))
    def disc(x,y,r,c):g.ellipse((x-r,y-r,x+r,y+r),fill="#"+c)
    def line(points,c,width=6):g.line(points,fill="#"+c,width=width,joint="curve")
    x=rnd.randint(480,1320)
    disc(x,470,220,sun)
    for i in range(110):
        xx,yy=rnd.randrange(w),rnd.randrange(710)
        if math.hypot(xx-x,yy-470)>245:disc(xx,yy,rnd.choice([1,2,3]),paper)
    if theme=="природа":
        for j in range(5):
            phase=rnd.uniform(0,5)
            path=[(i,int(820+j*144+120*math.cos(i/400+phase)+40*math.sin(i/220))) for i in range(0,w+5,4)]
            g.polygon(path+[(w,h),(0,h)],fill=mix(light,ink,.19+.2*j))
        for xx,yy,L in ((1340,630,197),(465,520,328),(930,720,137)):
            ground=1040 if xx!=465 else 1190
            g.polygon([(xx-6,yy),(xx+6,yy),(xx+19,ground),(xx-19,ground)],fill="#"+paper)
            rot=rnd.uniform(0,2)
            for i in range(3):
                a=rot+i*math.tau/3
                def pt(u,v):return (xx+L*(u*math.cos(a)-v*math.sin(a)),yy+L*(u*math.sin(a)+v*math.cos(a)))
                g.polygon([pt(0,0),pt(.22,-.064),pt(1,0),pt(.22,.038)],fill="#"+paper)
            disc(xx,yy,18,main)
        for n in range(6):
            line([(i,1300+n*25+int(70*math.sin(i/420))) for i in range(0,w+6,6)],light,3)
    elif theme=="технологии":
        for j in range(11):
            a=.14*j
            line([(900+int(783*math.cos(t)*math.cos(a)-305*math.sin(t)*math.sin(a)),760+int(783*math.cos(t)*math.sin(a)+305*math.sin(t)*math.cos(a))) for t in (k*math.tau/240 for k in range(241))],light,4)
        disc(900,760,255,ink)
        for r in range(220,0,-1):disc(900,760,r,"".join(f"{n:02x}" for n in mix(light,main,r/220)))
        for xx,yy in ((310,510),(1490,1020),(1110,166)):disc(xx,yy,48,paper)
    elif theme=="финансы":
        for i in range(10):
            a=i*191-40
            y=rnd.randint(600,1040)-i*23
            g.polygon([(a,y),(a+160,y-65),(a+160,h),(a,h)],fill="#"+(ink if i%2 else main))
            for z in range(y+50,h,72):
                for k in range(3):line([(a+20+k*44,z-k*17),(a+41+k*44,z-k*17-8)],rnd.choice([light,paper,sun]),9)
        line([(0,1410),(470,1160),(960,1250),(1800,845)],sun,23)
    elif theme=="культура":
        for i in range(4):
            cx=200+i*456
            cy=780+int(218*math.cos(i+variant))
            for j in range(9):
                r=221-j*18
                col=(ink,paper,main,sun)[(i+j)%4]
                disc(cx,cy,r,col)
                g.rectangle((cx-r,cy,cx+r,h),fill="#"+col)
    else:
        for i in range(8):
            xx=170+i*186
            top=rnd.randint(375,850)
            c=(main,light,paper,sun)[i%4]
            g.rounded_rectangle((xx,top,xx+160,1280),radius=18,fill="#"+c)
            for yy in (top+62,top+96,1190):line([(xx+18,yy),(xx+142,yy)],paper if c==main else ink,7)
        g.rectangle((0,1280,w,h),fill="#"+ink)
    b=io.BytesIO()
    im.resize((1200,1000),Image.Resampling.LANCZOS).save(b,"PNG")
    return b.getvalue()
