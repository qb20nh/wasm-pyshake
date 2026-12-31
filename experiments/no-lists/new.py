import sys,collections
own=[int(x) for x in open('owners.txt')];imp=int(sys.argv[1]);names={}
for l in open('fmap.txt'):
    i,_,n=l.strip().partition(':');names[int(i)]=n
def load(f): return open(f,'rb').read()
a=[load(f) for f in sys.argv[2].split(',')]
for f in sys.argv[3:]:
    n=load(f);c=collections.Counter(names.get(own[i]+imp) for i in range(len(own)) if n[i] and not any(x[i] for x in a))
    print(f,sum(c.values()),c.most_common(14))
