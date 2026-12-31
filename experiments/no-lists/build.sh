# build.sh <hits>: small wasm from kept blocks
S=/tmp/claude-0/s/364357765254/scratchpad; cd $S/exp/br; B=$S/work/emsdk-5.0.3/upstream/bin; k=$1
node ../cov.mjs strip whole.wasm $k.0.wasm $k >/dev/null; $B/wasm-opt --all-features --disable-custom-descriptors --strip-debug --strip-producers -Oz $k.0.wasm -o $k.1.wasm
(cd ..; bash data_pass.sh $S/exp/br/$k.1.wasm $S/exp/auto.map $S/exp/br/$k.wasm >/dev/null); r=$(gzip -9c $k.wasm | wc -c); echo "$k runtime $r total $((r+$(gzip -9c app.bin|wc -c)+$(gzip -9c runtime.mjs|wc -c)))"
