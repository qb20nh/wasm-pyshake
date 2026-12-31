import collections
own=[int(x) for x in open('owners.txt')];n=len(own)
L=lambda f:open(f,'rb').read()[:n]
def union(fs):
    r=bytearray(n)
    for f in fs:
        for i,x in enumerate(L(f)): r[i]|=x
    return r
import glob
base=union(['h.svg','h.gif','h.webp']);full=union(glob.glob('t.*'));start=L('start.cov')
late={own[i] for i in range(n) if full[i] and not base[i]}
size=collections.Counter(own);cold=collections.Counter(own[i] for i in range(n) if not full[i]);live={own[i] for i in range(n) if full[i]}
# blocks of the render itself, by function
after=set()
for f in ('q.svg',): pass
def save(name,fs):
    r=bytearray(full)
    for i in range(n):
        if own[i] in fs: r[i]=1
    open(name,'wb').write(bytes(r).ljust(2<<20,b'\0'));print(name,'whole functions',len(fs),'blocks',sum(r))
save('kA',set());save('kB',late)
for k in (4,10,25): save(f'kC{k}',late|{f for f in live if cold[f]<=k})
save('kD',late|{f for f in live if cold[f]<=150})
