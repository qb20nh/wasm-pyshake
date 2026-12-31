# Move dead data out of the primary file; put it into the rare file.
import pickle,struct
exec(open('data.py').read().split('segs=parse')[0])
mem,_=pickle.load(open('data.pkl','rb'));dead=pickle.load(open('dead.pkl','rb'));m=bytearray(mem)
for a,e in dead: m[a:min(e,len(m))]=bytes(max(0,min(e,len(m))-a))
leb=lambda n:bytes([n]) if n<128 else bytes([n&127|128])+leb(n>>7)
def sleb(n):
    r=b''
    while 1:
        x=n&127;n>>=7
        if (n==0 and not x&64):return r+bytes([x])
        r+=bytes([x|128])
def segments(mem):
    out=[];i=0
    while i<len(mem):
        if not mem[i]: i+=1;continue
        j=i+1;z=0;k=j
        while k<len(mem) and z<12:
            if mem[k]: z=0;j=k+1
            else: z+=1
            k+=1
        out.append((i,bytes(mem[i:j])));i=j
    return out
b=open('auto.wasm','rb').read();o=b[:8];p=8
sg=segments(m);print('segments',len(sg))
def rl(p):
    r=s=0
    while 1:
        x=b[p];p+=1;r|=(x&127)<<s;s+=7
        if x<128:return r,p
while p<len(b):
    i=b[p];n,q=rl(p+1);body=b[q:q+n];p=q+n
    if i==12: body=leb(len(sg))
    if i==11: body=leb(len(sg))+b''.join(b'\0\x41'+sleb(a)+b'\x0b'+leb(len(d))+d for a,d in sg)
    o+=bytes([i])+leb(len(body))+body
open('moved.wasm','wb').write(o)
