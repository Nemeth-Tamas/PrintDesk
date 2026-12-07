"""Host-side physical calibration; no print jobs or SNMP writes."""
import json
import subprocess
import time
from pathlib import Path
from datetime import datetime

JOBS = [
 ("04_a4_color_duplex", "04_A4_color_duplex.pdf | A4, color, duplex, all pages", (1,2,1)),
 ("05_a4_bw_odd_duplex", "05_A4_BW_odd_duplex.pdf | A4, B/W, duplex, all 3 pages", (2,3,1)),
 ("06_a4_mixed_duplex", "06_A4_mixed_duplex.pdf | A4, AUTO COLOR if available, duplex, all pages. Report driver color mode.", (1,2,1)),
 ("07_a3_bw_simplex", "07_A3_BW_simplex.pdf | A3, B/W, simplex", (1,1,0)),
 ("08_a3_bw_duplex", "08_A3_BW_duplex.pdf | A3, B/W, duplex, all pages", (1,2,1)),
 ("09_a3_color_simplex", "09_A3_color_simplex.pdf | A3, color, simplex", (1,1,0)),
 ("10_a3_color_duplex", "10_A3_color_duplex.pdf | A3, color, duplex, all pages", (1,2,1)),
 ("11_copy_bw_simplex", "COPY one existing A4 B/W original, B/W, simplex", (1,1,0)),
 ("12_copy_bw_duplex", "COPY both sides of existing A4 B/W duplex original onto ONE A4 sheet, B/W, 2-sided to 2-sided", (1,2,1)),
]

def snapshot():
    return json.loads(subprocess.check_output(
        ["docker","compose","exec","-T","printdesk","python","-m","app.printer.sheets"],
        text=True, timeout=30))

def counters(v):
    return {k:counters(n) for k,n in v.items() if k!="timestamp"} if isinstance(v,dict) else v

def stable():
    previous = snapshot()
    for _ in range(10):
        time.sleep(3)
        current = snapshot()
        if counters(previous)==counters(current):
            return current
        previous=current
    raise RuntimeError("Counters did not settle")

def delta(before,after):
    return {k:delta(before[k],v) if isinstance(v,dict) else v-before[k]
            for k,v in after.items() if k!="timestamp"}

def main():
    directory=Path.home()/("printdesk-calibration-"+datetime.now().strftime("%Y%m%d-%H%M%S-%f"))
    directory.mkdir()
    def save(name,value):
        (directory/name).write_text(json.dumps(value,indent=2)+"\n")
    print("READ ONLY; no automatic printing. Results:",directory)
    for name,instruction,expected in JOBS:
        print("\n=== "+name+" ===")
        answer=input("Ensure Xerox idle. ENTER baseline, s skip, q quit: ").strip().lower()
        if answer=="q": break
        if answer=="s": continue
        before=stable()
        save(name+"_before.json",before)
        print("BASELINE CAPTURED. >>> "+instruction,flush=True)
        if input("Wait until job finishes and device idle; ENTER or q to quit: ").strip().lower()=="q": break
        after=stable()
        save(name+"_after.json",after)
        result=delta(before,after)
        save(name+"_delta.json",result)
        actual=(result["sheets"],result["impressions"]["total"],result["duplex"])
        print(json.dumps(result,indent=2))
        print("Expected sheets/sides/duplex (hypothesis):",expected)
        print("Observed:",actual,"MATCH" if actual==expected else "INVESTIGATE")
        note=input("Actual output/driver notes (ENTER if as instructed): ").strip()
        save(name+"_notes.json",{"note":note,"expected":expected,"observed":actual})
    print("\n=== ROUND 2 COMPLETE ===")
    print("Evidence saved:",directory)

if __name__=="__main__":
    main()
