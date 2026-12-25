set -eu
HERE=$(pwd)
BUILD=$(mktemp -d)
tar -xzf speexdsp-1.2.1.tar.gz -C "$BUILD"
cd "$BUILD/speexdsp-1.2.1"
printf '#include <stdint.h>\ntypedef int16_t spx_int16_t; typedef uint16_t spx_uint16_t; typedef int32_t spx_int32_t; typedef uint32_t spx_uint32_t;\n' >include/speex/speexdsp_config_types.h
set -- -O2 -DFLOATING_POINT -DUSE_KISS_FFT -DEXPORT= -Iinclude -Ilibspeexdsp libspeexdsp/mdf.c libspeexdsp/fftwrap.c libspeexdsp/kiss_fft.c libspeexdsp/kiss_fftr.c "$HERE/echo.c"
gcc -shared -fPIC "$@" -lm -o "$HERE/../../echo65.so"
x86_64-w64-mingw32-gcc -static -s "$@" "$HERE/capture.c" -lole32 -lm -o "$HERE/FreefallAudio65.exe"
