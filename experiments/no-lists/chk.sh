# chk.sh <wasm> [dir]: 28 renders against the deployed build
S=/tmp/claude-0/s/364357765254/scratchpad; D=${2:-$S/exp/br}
for r in "svg 20" "gif 4" "webp 4"; do set -- $r $1; f=$1; (node $S/spike/run.mjs base $D $3 - - $2 $f > c.$f 2>&1; diff <(grep ^$f $S/spike/o.base.$f) <(grep ^$f c.$f) >/dev/null && echo "$f same" || { echo $f DIFF; grep -m3 -i error c.$f; } ) & set -- $3; done; wait
