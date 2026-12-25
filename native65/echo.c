#include <speex/speex_echo.h>
#include <stdint.h>
#include <stdlib.h>
/* 10 ms at 16 kHz, adaptive 240 ms echo path. */
void *new_filter(void) {
    SpeexEchoState *s=speex_echo_state_init(160,3840);
    int rate=16000;
    if(s) speex_echo_ctl(s,SPEEX_ECHO_SET_SAMPLING_RATE,&rate);
    return s;
}
void clean_frame(void *state,const int16_t *mic,const int16_t *ref,int16_t *out) {
    speex_echo_cancellation(state,mic,ref,out);
}
void free_filter(void *state){speex_echo_state_destroy(state);}
