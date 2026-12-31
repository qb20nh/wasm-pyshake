# Biggest data symbols and how much only left-out code can refer to.
import re,sys,struct,gzip,subprocess,bisect
S='/tmp/claude-0/s/364357765254/scratchpad'
def parse(f):
    b=open(f,'rb').read()
    def leb(p):
        r=s=0
        while 1:
            x=b[p];p+=1;r|=(x&127)<<s;s+=7
            if x<128:return r,p
    p=8;m={}
    while p<len(b):
        i=b[p];n,p=leb(p+1);q=p
        if i==11:
            c,q=leb(q)
            for _ in range(c):
                f_,q=leb(q);a,q=leb(q+1);q+=1;n2,q=leb(q);m[a]=b[q:q+n2];q+=n2
        p+=n
    return m
segs=parse('auto.wasm');end=max(a+len(d) for a,d in segs.items())
mem=bytearray(end)
for a,d in segs.items(): mem[a:a+len(d)]=d
syms=[]
for l in open('auto.map'):
    m=re.match(r'\s+([0-9a-f]+)\s+([0-9a-f-]+)\s+([0-9a-f]+)\s+(\S.*)$',l)
    if m:
        syms.append((int(m[1],16),int(m[3],16),m[4]))
print(len(syms),syms[:3])
import pickle;pickle.dump((bytes(mem),syms),open('data.pkl','wb'))
