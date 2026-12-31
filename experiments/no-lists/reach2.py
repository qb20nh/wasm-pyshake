import pickle,struct,bisect,gzip,collections,sys
mem,syms=pickle.load(open('data.pkl','rb'));END=0xd7b50
# one entry per address: named symbols split the sections they are in
starts={}
for a,n,name in syms:
    if 0x400<=a<END and n and not name.startswith('.') and name!='DATA':
        if a not in starts or n<starts[a][0]: starts[a]=(n,name)
# the linker's merged strings: each one is only reached by a pointer into it
a0=next(a for a,(n,nm) in starts.items() if '<internal>' in nm);n0=starts[a0][0];p=a0
while p<a0+n0:
    starts[p]=(0,'<string>'); e=mem.index(0,p)+1
    while e<a0+n0 and mem[e]==0: e+=1
    p=e
addrs=sorted(starts)
def block(x):
    i=bisect.bisect_right(addrs,x)-1
    return i if i>=0 else None
ends=addrs[1:]+[END]
print('blocks',len(addrs),'largest',sorted(((ends[i]-a,starts[a][1][-60:]) for i,a in enumerate(addrs)),reverse=True)[:12])
live=set();stack=[]
for l in open('consts.txt'):
    v=int(l)
    if 0x400-128<=v<END:
        # Code can point before the start of a table, such as table[-1].
        first=block(v) or 0; j=first
        while j<len(addrs) and addrs[j]<=v+(0 if starts[addrs[first]][1]=='<string>' and j==first else 128):
            if starts[addrs[j]][1]!='<string>' or j==first: stack.append(j)
            j+=1
while stack:
    i=stack.pop()
    if i is None or i in live: continue
    live.add(i);a,e=addrs[i],ends[i]
    for p in range((a+3)&~3,min(e,len(mem))-3,4):
        v=struct.unpack_from('<I',mem,p)[0]
        if 0x400<=v<END:
            j=block(v)
            if j not in live: stack.append(j)
dead=[i for i in range(len(addrs)) if i not in live]
z=bytearray(mem)
for i in dead: z[addrs[i]:ends[i]]=bytes(max(0,min(ends[i],len(mem))-addrs[i]))
g=lambda b:len(gzip.compress(bytes(b),9))
print('live',len(live),'dead',len(dead),'dead bytes',sum(ends[i]-addrs[i] for i in dead),'gzip all',g(mem),'without dead',g(z))
big=sorted(((g(mem[addrs[i]:ends[i]]),starts[addrs[i]][1][-50:]) for i in live),reverse=True)[:25]
print(*big,sep='\n')
c=collections.Counter()
for i in live:
    n=starts[addrs[i]][1]; k='doc' if '__doc__' in n or n.endswith('_doc') else 'keywords' if '_keywords' in n or '_kwtuple' in n or '_parser' in n else 'methods' if 'methods' in n or 'getset' in n or 'members' in n or 'slots' in n else 'other'
    c[k]+=ends[i]-addrs[i]
print(c); pickle.dump([(addrs[i],ends[i]) for i in dead],open('dead.pkl','wb'))
