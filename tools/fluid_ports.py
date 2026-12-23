"""Which port of a machine takes which fluid: every fluid at every port, in the game.

    python tools/fluid_ports.py <file for the result>
"""
import sys,shutil,itertools
from pathlib import Path
from bp_studio import oracle as o
from bp_studio.catalog import MACHINES,RECIPES,get_fluidbox_ports
from bp_studio.models import *
from draftsman.data import recipes as R
tests=[];x=0
for name,spec in RECIPES.items():
    fl=[n for n,_,k in spec.ingredients if k=="fluid"]
    cats=set(R.raw[name].get("categories") or [R.raw[name].get("category")])
    if len(fl)<2: continue
    for m in ("cryogenic-plant","chemical-plant","foundry","biochamber","oil-refinery","electromagnetic-plant"):
        ports=get_fluidbox_ports(m,0,0,0,"input")
        for p in itertools.permutations(range(len(ports)),2):
            tests.append((name,m,x,fl,p,[ports[i] for i in p])); x+=9
lua="local T={"+",".join('{r="%s",m="%s",x=%d,w=%d,f={"%s","%s"},p={{%d,%d},{%d,%d}},k="%d-%d"}'%(n,m,x,MACHINES[m].width,*f,*q[0][:2],*q[1][:2],*p) for n,m,x,f,p,q in tests)+"}\n"
DUMP=lua+'''
script.on_nth_tick(1200, function(ev)
  if not storage.lab then
    local s=game.create_surface("lab",{width=0,height=0,default_enable_all_autoplace_controls=false,property_expression_names={},autoplace_settings={}})
    s.generate_with_lab_tiles=true
    storage.lab={}
    for i,t in ipairs(T) do
      local X,Y=(i%60)*10-300, math.floor(i/60)*12
      s.request_to_generate_chunks({X,Y},1)
      s.force_generate_chunk_requests()
      local m=s.create_entity({name=t.m,position={X+t.w/2,Y+t.w/2},force="player"})
      if m then
        local ok,err=pcall(function() m.set_recipe(t.r) end)
        if ok and m.get_recipe() then
          for k=1,2 do local ip=s.create_entity({name="infinity-pipe",position={X+t.p[k][1]+0.5,Y+t.p[k][2]+0.5},force="player"}); ip.set_infinity_pipe_filter({name=t.f[k],percentage=1,mode="exactly"}) end
          storage.lab[#storage.lab+1]={m=m,t=i}
        end
      end
    end
  elseif not storage.told then storage.told=true
    local out={}
    for _,q in ipairs(storage.lab) do local t=T[q.t]; local c={}
      for n,a in pairs(q.m.get_fluid_contents()) do c[#c+1]=n..":"..math.floor(a) end
      out[#out+1]=t.r.." "..t.m.." ports "..t.k.." for "..t.f[1]..","..t.f[2].." -> "..table.concat(c," ") end
    helpers.write_file("dump.txt", table.concat(out,"\\n").."\\n", true)
  end
end)
'''
b=o._build_control_lua; o._build_control_lua=lambda *a,**k:b(*a,**k)+DUMP
rm=o.remove_dir
def keep(sb):
    f=Path(sb)/"script-output"/"dump.txt"
    if f.is_file(): shutil.copy(f,sys.argv[1])
    rm(sb)
o.remove_dir=keep
from bp_studio.cells import _strip_layouts
cfg=StudioConfig(target_recipe="iron-gear-wheel",target_items_per_sec=5.0)
r=o.verify_variants_in_factorio([_strip_layouts(cfg,BeaconStrategy.NONE)[0]],cfg,measure_ticks=1800,warmup=3000)
print(r["error"])
for l in open(sys.argv[1]): 
    if l.split("->")[1].count(":")==2: print(l.strip())
print(sum(1 for _ in open(sys.argv[1])))
