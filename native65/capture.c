#define COBJMACROS
#define _WIN32_WINNT 0x0601
#include <windows.h>
#include <mmdeviceapi.h>
#include <audioclient.h>
#include <ks.h>
#include <ksmedia.h>
#include <stdint.h>
#include <stdio.h>
#include <io.h>
#include <fcntl.h>
#include <math.h>
void *new_filter(void);
void free_filter(void *);
void clean_frame(void *,const int16_t *,const int16_t *,int16_t *);
typedef struct {
    IAudioClient *audio;
    IAudioCaptureClient *input;
    WAVEFORMATEX *format;
    int floating,loop;
    int64_t next;
} Device;
static const CLSID enumerator={0xbcde0395,0xe52f,0x467c,{0x8e,0x3d,0xc4,0x57,0x92,0x91,0x69,0x2e}};
static const IID enumeration={0xa95664d2,0x9614,0x4f35,{0xa7,0x46,0xde,0x8d,0xb6,0x36,0x17,0xe6}};
static const IID client={0x1cb9ad4c,0xdbfa,0x4c32,{0xb1,0x78,0xc2,0xf5,0x68,0xa7,0x03,0xb2}};
static const IID capture={0xc8adbd64,0xe71e,0x48a0,{0xa4,0xde,0x18,0x5c,0x39,0x5c,0xd3,0x17}};
#define TRY(expr) do{HRESULT hr=(expr);if(FAILED(hr)){fprintf(stderr,"WASAPI line %d (0x%08lx)\n",__LINE__,(unsigned long)hr);return 0;}}while(0)
static int open_device(IMMDeviceEnumerator *e,Device *d,int loop) {
    IMMDevice *m=NULL;
    d->loop=loop;
    TRY(IMMDeviceEnumerator_GetDefaultAudioEndpoint(e,loop?eRender:eCapture,eConsole,&m));
    TRY(IMMDevice_Activate(m,&client,CLSCTX_ALL,NULL,(void**)&d->audio));
    IMMDevice_Release(m);
    TRY(IAudioClient_GetMixFormat(d->audio,&d->format));
    WAVEFORMATEX *f=d->format;
    int type=f->wFormatTag;
    if(type==WAVE_FORMAT_EXTENSIBLE && f->cbSize>=22)type=((WAVEFORMATEXTENSIBLE*)f)->SubFormat.Data1;
    d->floating=type==3;
    if(!((type==3 && f->wBitsPerSample==32)||(type==1 && (f->wBitsPerSample==16||f->wBitsPerSample==32)))||
       !f->nChannels||f->nSamplesPerSec<8000||f->nBlockAlign!=f->nChannels*(f->wBitsPerSample/8))return 0;
    TRY(IAudioClient_Initialize(d->audio,AUDCLNT_SHAREMODE_SHARED,loop?AUDCLNT_STREAMFLAGS_LOOPBACK:0,1000000,0,f,NULL));
    TRY(IAudioClient_GetService(d->audio,&capture,(void**)&d->input));
    TRY(IAudioClient_Start(d->audio));
    return 1;
}
static float sample(Device *d,BYTE *data,int index) {
    if(!data)return 0;
    WAVEFORMATEX *f=d->format;
    BYTE *p=data+index*f->nBlockAlign;
    float sum=0;
    for(int k=0;k<f->nChannels;k++)
        sum+=d->floating?((float*)p)[k]:(f->wBitsPerSample==16?((int16_t*)p)[k]/32768.f:((int32_t*)p)[k]/2147483648.f);
    return sum/f->nChannels;
}
/* Timestamps use the same 100 ns QPC domain on both endpoints. Never reuse
   stale reference data when Windows stops delivering silent render packets. */
#define CAP 32768
static int64_t stamp[CAP],begin=0,end=0;
static int16_t reference[CAP],mic[CAP];
static int drain(Device *d){
    UINT32 n;
    for(;;){
        TRY(IAudioCaptureClient_GetNextPacketSize(d->input,&n));
        if(!n)return 1;
        BYTE *ptr=NULL;
        DWORD flags=0;
        UINT64 qpc=0;
        TRY(IAudioCaptureClient_GetBuffer(d->input,&ptr,&n,&flags,NULL,&qpc));
        if(!n || (flags&AUDCLNT_BUFFERFLAGS_TIMESTAMP_ERROR))return 0;
        if(flags&AUDCLNT_BUFFERFLAGS_SILENT)ptr=NULL;
        double rate=d->format->nSamplesPerSec;
        int64_t start=(qpc+312)/625;
        int64_t finish=start+(int64_t)llround(n*16000.0/rate);
        if(d->next && llabs(start-d->next)<=2)start=d->next;
        if(!d->loop && (!begin||llabs(start-end)>800))begin=end=start;
        if(!d->loop)while(end<start){mic[end%CAP]=0;end++;}
        for(int64_t t=start;t<finish;t++){
            double pos=(t-start)*rate/16000.;
            int j=(int)pos;
            if(j>=(int)n)j=n-1;
            float a=sample(d,ptr,j);
            if(j+1<(int)n)a+=(sample(d,ptr,j+1)-a)*(pos-j);
            int16_t v=(int16_t)(fmin(1.,fmax(-1.,a))*32767.);
            if(d->loop){stamp[t%CAP]=t;reference[t%CAP]=v;}
            else mic[t%CAP]=v;
        }
        if(!d->loop)end=finish;
        d->next=finish;
        TRY(IAudioCaptureClient_ReleaseBuffer(d->input,n));
    }
}
static int run(void){
    IMMDeviceEnumerator *e=NULL;
    Device speaker={0},input={0};
    TRY(CoInitializeEx(NULL,COINIT_MULTITHREADED));
    TRY(CoCreateInstance(&enumerator,NULL,CLSCTX_ALL,&enumeration,(void**)&e));
    if(!open_device(e,&speaker,1)||!open_device(e,&input,0))return 0;
    void *state=new_filter();
    if(!state)return 0;
    while(drain(&speaker)&&drain(&input)){
        if(end-begin>=CAP)break;
        while(end-begin>=480){
            int16_t recorded[160],rendered[160],out[160];
            for(int i=0;i<160;i++){
                int64_t t=begin+i,ref=t+160;
                recorded[i]=mic[t%CAP];
                rendered[i]=ref>=0&&stamp[ref%CAP]==ref?reference[ref%CAP]:0;
            }
            clean_frame(state,recorded,rendered,out);
            if(fwrite(out,sizeof(out),1,stdout)!=1)goto done;
            begin+=160;
        }
        Sleep(3);
    }
done:
    free_filter(state);
    return 0;
}
int main(void){
    _setmode(_fileno(stdout),_O_BINARY);
    setvbuf(stdout,NULL,_IONBF,0);
    return run()?0:1;
}
