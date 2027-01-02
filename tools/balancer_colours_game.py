"""Balancers on belts other than the turbo ones they were measured on: 60 of each colour, drawn at random, in Factorio.

    python watch/turn.py "Balancery: inne kolory" -- python tools/balancer_colours_game.py   (about 10 minutes)
"""
import json,random,sys,time
sys.path.insert(0, 'tools')
import balancer_known_game as g
from bp_studio.catalog import BELTS
rs=[r for r in json.load(open('src/bp_studio/balancers/known.json',encoding='utf-8')) if r['game'] and r['one_colour'] and r['splitters']<100]
for tier,slow in (('transport-belt',4),('fast-transport-belt',2),('express-transport-belt',1.34)):
    can=[r for r in rs if BELTS[tier].max_underground_gap>=r['gap']]; some=random.Random(7).sample(can,60); g.TIER=tier; t=time.time()
    a=g.careful(some,int(g.FIRST*slow)); again=[i for i,x in enumerate(a) if x]
    if again:
        for i,x in zip(again,g.careful([some[i] for i in again],int(g.AGAIN*slow))): a[i]=x
    print(tier,sum(not x for x in a),'z 60',f'{time.time()-t:.0f} s',[(some[i]['n'],some[i]['m'],some[i]['across'],some[i]['along'],x) for i,x in enumerate(a) if x],flush=True)
