import sys,gc,random,json,collections,subprocess
sys.path.insert(0,'/home/user/gh-space-shooter/src')
from gh_space_shooter.animation_pipeline import encode_animation
from gh_space_shooter.game import ColumnStrategy,RandomStrategy,RowStrategy
data=json.load(open('g.json'))
for fmt in ('svg','gif'):
    for i in range(3):
        gc.collect();gc.disable();gc.set_debug(gc.DEBUG_SAVEALL);random.seed(1)
        encode_animation(data,RandomStrategy(),f'o.{fmt}',fps=25,watermark=True,max_frames=250)
        gc.collect();c=collections.Counter(type(o).__name__ for o in gc.garbage)
        print(fmt,i,'objects in loops:',sum(c.values()),c.most_common(5));gc.garbage.clear();gc.set_debug(0)
