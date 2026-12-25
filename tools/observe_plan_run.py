"""Sample descendants of an explicit job PID and archive CAD bootstrap scripts. No CAD control."""
from pathlib import Path
import argparse
import hashlib
import json
import os
import re
import time
import psutil


def observe(pid, out):
    root=psutil.Process(pid)
    seen=set()
    scripts=set()
    log=out/'children.jsonl'
    start=time.monotonic()
    with log.open('x',encoding='utf8') as stream:
        (out/'ready').touch()
        while root.is_running() and not (out/'done').exists() and time.monotonic()-start < 1800:
            try:
                current=root.children(recursive=True)
            except psutil.NoSuchProcess:
                break
            for p in current:
                if p.pid==os.getpid():
                    continue
                try:
                    if p not in seen:
                        name=p.name()
                        argv=p.cmdline() if name.lower() in ('pwsh.exe','powershell.exe','acad.exe','python.exe','pythonw.exe','cmd.exe','cscript.exe','wscript.exe') else []
                        entry={'name':name,'pid':p.pid,'parent':p.ppid(),'created':p.create_time(),
                               'exe':p.exe(),'argv':argv}
                        if name.lower()=='acad.exe':
                            for arg in argv:
                                if arg.lower().endswith('.scr'):
                                    path=Path(arg)
                                    if path.is_file() and path.parent not in scripts:
                                        raw=path.read_bytes()
                                        entry['scriptSHA256']=hashlib.sha256(raw).hexdigest().upper()
                                        (out/f'{p.pid}-{path.name}').write_bytes(raw)
                                        scripts.add(path.parent)
                        stream.write(json.dumps(entry,ensure_ascii=False)+'\n')
                        stream.flush()
                        seen.add(p)
                except (psutil.Error,OSError):
                    continue
            time.sleep(.10)
    (out/'finished').write_text(str(len(seen)),encoding='ascii')


if __name__=='__main__':
    ap=argparse.ArgumentParser()
    ap.add_argument('pid',type=int)
    ap.add_argument('output',type=Path)
    a=ap.parse_args()
    observe(a.pid,a.output)
