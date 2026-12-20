"""SAPI test audio to real offline recognition, command routing, approval and Qt canvas input."""
import json
import subprocess
import sys
import time
import traceback
from pathlib import Path

from PySide6.QtWidgets import QApplication
from speech import synth
from support import foreground

from skyfall.audio.local import Decoder, recognizer
from skyfall.desktop.window import Bar
from skyfall.runtime.surface import gui, windows


def run():
    app=QApplication([])
    model=recognizer()
    bar=Bar()
    bar.show()
    events=[]
    proc=subprocess.Popen([sys.executable,str(Path(__file__).with_name("studio.py"))],stdout=-1,text=True)
    pid=int(proc.stdout.readline())
    def until(condition,seconds=22):
        start=time.monotonic()
        while not condition():
            app.processEvents()
            if time.monotonic()-start>seconds:raise TimeoutError("No expected state: "+bar.status.text()[:100])
            time.sleep(.03)
    def speak(text):
        dec=Decoder(model)
        pcm=synth(text)
        words=[v for i in range(0,len(pcm),1280) if (v:=dec.feed(pcm[i:i+1280])) and v[0]]
        assert len(words)==1
        bar.voice.received.emit(*words[0])
        events.append({"phrase":text,"heard":words[0][0],"confidence":words[0][1]})
    try:
        until(lambda:any(b["pid"]==pid for b,_ in windows().values()))
        h=next(h for h,(b,_) in windows().items() if b["pid"]==pid)
        assert foreground(h)
        until(lambda:"Listening" in bar.status.text())
        for response in ("cancel","confirm"):
            assert gui.GetForegroundWindow()==h
            speak("skyfall save")
            until(lambda:bar.voice.pending and bar.voice.pending[2] and time.monotonic()>bar.voice.pending[2])
            speak(response)
            until(lambda:bar.worker and not bar.worker.is_alive())
            app.processEvents()
            if response=="confirm":
                assert bar.status.text()=="Action verified",bar.status.text()
                assert proc.stdout.readline().strip()=="Saved"
            else:assert bar.surface.cancelled.is_set()
        speak("stop")
        assert not bar.voice.continuous and bar.surface.cancelled.is_set()
        return {"status":"pass","events":events}
    except Exception as error: # noqa: BLE001
        traceback.print_exc()
        return {"status":"failed","error":str(error),"events":events}
    finally:
        bar.close()
        proc.terminate()
        proc.wait()

if __name__=="__main__":print(json.dumps(run()))
