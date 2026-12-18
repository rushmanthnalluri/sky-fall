import subprocess,sys,time,json,traceback
from pathlib import Path
from support import foreground
from skyfall.runtime.engine import Engine
from skyfall.runtime.surface import Surface,windows,gui,identity
from skyfall.audio.commands import confirmation

def run():
    p=subprocess.Popen([sys.executable,str(Path(__file__).with_name("studio.py"))],stdout=-1,text=True)
    pid=int(p.stdout.readline())
    evidence=[]
    try:
        for _ in range(100):
            b=next((b for b,a in windows().values() if b["pid"]==pid),None)
            if b:break
            time.sleep(.1)
        assert b and foreground(b["hwnd"])
        with Surface() as s:
            engine=Engine(s,[b],lambda text:False)
            o=engine.observe(b)
            args={"x1":144,"y1":90,"x2":365,"y2":90}
            try:engine.perform(b,o,"drag",args)
            except RuntimeError as exc:assert "denied" in str(exc)
            else:raise AssertionError("Unapproved drag")
            evidence.append("denied drag")
            engine.approve=lambda text:True # local simulated approval, this target only
            post=engine.perform(b,o,"drag",args)
            assert p.stdout.readline().strip()=="drag 341"
            evidence.append("track moved")
            for key in ("J","K","L"):
                obs=s.ask(b)
                n=next(n for n in obs["nodes"] if n["focus"])
                engine.perform(b,obs,"shortcut",{"id":n["id"],"chord":key})
                assert p.stdout.readline().strip()==key
                evidence.append(key)
            obs=s.ask(b)
            n=next(n for n in obs["nodes"] if n["focus"])
            modal=engine.perform(b,obs,"shortcut",{"id":n["id"],"chord":"Ctrl+M"})
            assert p.stdout.readline().strip()=="export"
            child=modal["binding"]
            assert child["pid"]==pid and gui.GetWindowText(child["hwnd"])=="Export Media"
            evidence.append("modal export")
            n=next(n for n in modal["nodes"] if n["name"]=="Save")
            post=engine.perform(child,modal,"invoke",{"id":n["id"]})
            assert post["binding"]==b
            assert p.stdout.readline().strip()=="Saved"
            evidence.append("modal save")
    except Exception as exc: # noqa: BLE001
        traceback.print_exc()
        return dict(status="failed",checks=evidence,error=str(exc))
    finally:
        p.terminate()
        p.wait()
    return dict(status="pass",checks=evidence)
if __name__=="__main__":
    print(json.dumps(run()))


