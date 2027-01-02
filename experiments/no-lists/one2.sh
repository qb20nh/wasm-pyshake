#!/bin/bash
# one.sh <name> <ON list>
S=/tmp/claude-0/s/364357765254/scratchpad; D=$S/exp/b/$1; mkdir -p $D/work $D/out
for x in cpython-3.14.2 emsdk-5.0.3 freetype-2-14-3 libwebp-1.6.0 pillow-12.2.0 host; do ln -sfn $S/work/$x $D/work/$x; done
export ON=$2 JOBS=${JOBS:-4}
$S/exp/py2/web/runtime/build.sh $D/work $D/out > $D/log 2>&1; echo "$1 exit $?" >> $D/log
t=0; for f in runtime.wasm app.bin runtime.mjs rare.wasm; do n=$(gzip -9c $D/out/$f | wc -c); echo -n "$f $n  "; done; echo
