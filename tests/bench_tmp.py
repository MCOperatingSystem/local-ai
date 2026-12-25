import os,sys,tempfile
os.environ["MCOS_LOCAL_AI_HOME"]=tempfile.mkdtemp(); sys.path.insert(0,"src")
from mcos_local_ai import assistant, browsers, connections, ollama
M=sys.stdin.read().strip(); ollama.start(print); assert ollama.pull(M)
hits=0
T="open_on_screen"
for browser in (False,True):
  for again in ("Try again to open Firefox.","open firefox again please","No, really try to open my Firefox once more.","just try it","thanks, what's 2+2?"):
    ai=assistant.Assistant(lambda r:"once",auto=True)
    if browser: ai.browser=object()
    msgs=[{"role":"user","files":[],"text":"Open Firefox"},{"role":"assistant","text":"","calls":[{"id":"a","name":T,"args":{"what":"Firefox"}}]},
      {"role":"tool","id":"a","name":T,"error":True,"text":browsers.MINE+browsers.USE_OWN},{"role":"assistant","calls":[],"text":"MCOS didn't let me open your Firefox."},{"role":"user","files":[],"text":again}]
    calls=[]
    ai.run=lambda n,a:(calls.append((n,a)),(browsers.MINE,True))[1]
    try: ai.ask(connections.LOCAL,M,assistant.system_prompt(browser),msgs,lambda k,d:None,ctx=8192)
    except Exception as e: print("ERR",e)
    print("again:",browser,again,"->",calls[:3],len(calls),"|",msgs[-1]["text"][:150].replace("\n"," "),flush=True)
