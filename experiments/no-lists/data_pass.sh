# data_pass.sh <in.wasm> <map> <out.wasm>: drop data that the remaining code cannot reach
S=/tmp/claude-0/s/364357765254/scratchpad; cd $S/exp; B=$S/work/emsdk-5.0.3/upstream/bin
T=$(mktemp -d $S/exp/dp.XXXX); cp $1 $T/auto.wasm; cp $2 $T/auto.map; cd $T
$B/wasm-dis --all-features auto.wasm -o auto.wat; grep -v '^ (data' auto.wat | grep -oE 'i32\.const -?[0-9]+|offset=[0-9]+' | grep -oE '[0-9]+$' | cat - <(grep -oE 'i64\.const -?[0-9]+' auto.wat | awk '{print $2}' | python3 -c 'import sys;[print(x&0xffffffff,(x>>32)&0xffffffff,sep=chr(10)) for x in map(int,sys.stdin)]' | sed 's/\\\\//g') | sort -un > consts.txt
END=$(awk '$4==".bss"{print $1}' auto.map | head -1); python3 $S/exp/data.py >/dev/null; sed "s/END=0xd7b50/END=0x$END/" $S/exp/reach2.py > r.py; python3 r.py | grep -vE '^\(|^blocks'; python3 r.py | grep -E '^\(' | head -${4:-0}
sed "s#open('data.py')#open('$S/exp/data.py')#" $S/exp/apply.py > a.py; python3 a.py; cd ..; mv $T/moved.wasm $3; echo $(stat -c%s $3) $(gzip -9c $3 | wc -c)
