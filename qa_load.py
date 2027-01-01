import httpx, json, time, os, random, string, threading, queue, statistics, subprocess, sys
from concurrent.futures import ThreadPoolExecutor, as_completed

BASE='http://127.0.0.1:8001'
PW='LoadtestPass123!'
USERS=100
CONC_STEPS=[10,25,50,100]
QA_UPLOAD_DIR=r'D:\personal-rag-assistant\uploads\qa_manual'
os.makedirs(QA_UPLOAD_DIR, exist_ok=True)

sample_path=os.path.join(QA_UPLOAD_DIR,'load_sample.txt')
with open(sample_path,'wb') as f:
    f.write(b'Load test document. Project Apollo owner is Neha Verma. Launch date is 2027-04-10.')

results={}

print('==REGISTER 100 USERS==')
reg_timings=[]; reg_fail=0; reg_status={}
def reg_one(i):
    email=f"loadtest_{i:03d}@example.com"
    t0=time.perf_counter()
    try:
        r=httpx.post(f"{BASE}/api/auth/register", json={"email":email,"password":PW,"name":f"Load {i}"}, timeout=30)
        dt=(time.perf_counter()-t0)*1000
        return i,r.status_code,dt,r.text[:120]
    except Exception as e:
        dt=(time.perf_counter()-t0)*1000
        return i,0,dt,str(e)[:120]

with ThreadPoolExecutor(max_workers=10) as ex:
    futs=[ex.submit(reg_one,i) for i in range(1,USERS+1)]
    for fut in as_completed(futs):
        i,st,dt,body=fut.result()
        reg_timings.append(dt)
        reg_status[st]=reg_status.get(st,0)+1
        if st!=201:
            reg_fail+=1
            if reg_fail<=10: print('REG FAIL',i,st,body)

reg_timings.sort()
results['register']={
    'users':USERS,'fail':reg_fail,'ok':USERS-reg_fail,'status_counts':reg_status,
    'avg_ms':round(statistics.mean(reg_timings),1) if reg_timings else None,
    'p95_ms':round(reg_timings[int(0.95*len(reg_timings))-1],1) if reg_timings else None,
    'max_ms':round(max(reg_timings),1) if reg_timings else None,
}
print('REGISTER SUMMARY', json.dumps(results['register']))
