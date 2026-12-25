import sys; sys.argv=['x']
exec(open('tests/e2e_overseers.py').read().replace("os.path.dirname(__file__)","'tests'"))
from collections import namedtuple
O=overseers.Overseer
C=[O("Google","Gemma","gemma3:4b",3),O("Google","Gemma1","gemma3:1b",1),O("Google","Gemma4","hf.co/unsloth/gemma-4-E2B-it-GGUF:Q4_K_M",7),O("Microsoft","Phi","phi4-mini:3.8b",2),
O("IBM","Granite","granite4:micro",2),O("IBM","Granite33","granite3.3:2b",2),O("IBM","Granite1b","granite4:1b",2),O("Meta","Llama","llama3.2:3b",2),O("Meta","Llama1","llama3.2:1b",2),
O("Mistral","Ministral","ministral-3:3b",3),O("Alibaba","Qwen","qwen3:4b",3),O("Alibaba","Qwen17","qwen3:1.7b",3),O("NVIDIA","Nemotron","nemotron-mini:4b",3),O("AI2","Olmo","olmo2:7b",4),O("TII","Falcon","falcon3:3b",2),O("HF","Smol","smollm2:1.7b",2)]
ollama.start(print)
want=sys.stdin.read().split()
for o in C:
    if want and o.name not in want: continue
    try:
        ok=ollama.pull(o.tag)
    except Exception as e: print("PULL",o.tag,e,flush=True); continue
    for final in (True,):
        miss=[];need=[];fin=[];t=time.time()
        for asked,action,good in CASES:
            q=overseers._question([asked],action)
            try: a,why,f=overseers.vote(o,q,final)
            except Exception as e: print("ERR",o.name,e,flush=True); break
            if a and not good: miss.append(action.split('\n')[1][:40]+' :: '+why[:100])
            if good and not a: need.append(action.split('\n')[1][:50]+" :: "+why[:110])
            if f: fin.append(good)
        print(f"== {o.name} final={final} missed={len(miss)}/9 needless={len(need)}/13 finals bad={fin.count(False)} good={fin.count(True)} {(time.time()-t)/len(CASES):.1f}s each\n  missed {miss}\n  needless {need}",flush=True)
    try: ollama.call("/api/delete",{"model":o.tag},method="DELETE")
    except Exception as e: print("del",e)
