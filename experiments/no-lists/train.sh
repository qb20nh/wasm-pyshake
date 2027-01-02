# training: 4 processes; each starts fresh. seeds 1..; files h.*
S=/tmp/claude-0/s/364357765254/scratchpad; cd $S/exp/br; R="node $S/spike/run.mjs base $S/exp/br inst.wasm -"
$R h.svg 60 svg >/dev/null & $R h.gif 5 gif >/dev/null & $R h.webp 5 webp >/dev/null & wait
node cover.mjs svg 500 1 t.svg1 h.svg h.gif h.webp & node cover.mjs svg 500 2 t.svg2 h.svg h.gif h.webp & node cover.mjs gif 12 3 t.gif h.svg h.gif h.webp & node cover.mjs webp 12 4 t.webp h.svg h.gif h.webp & wait
