import os,re,json,time,requests
from urllib.parse import unquote
URL='https://apis.data.go.kr/1230000/ao/CntrctInfoService/getCntrctInfoListServcPPSSrch'
key=unquote(os.environ['KEY'].strip())
def get(page):
    for i in range(10):
        try:
            r=requests.get(URL,params={'serviceKey':key,'type':'json','inqryDiv':'1','inqryBgnDate':'20261208','inqryEndDate':'20261214','pageNo':page,'numOfRows':500,'cntrctNm':'설계'},timeout=30)
            d=r.json()['response']
            assert d['header']['resultCode']=='00', d['header']['resultCode']
            return d['body']
        except Exception as e:
            print('retry',page,type(e).__name__); time.sleep(5)
    raise SystemExit('failed')
rows=[];p=1
while True:
    b=get(p); it=b.get('items') or []; print('page',p,b['totalCount'],flush=True)
    if isinstance(it,dict): it=it.get('item',[])
    rows+=it
    if not it or len(rows)>=int(b['totalCount']): break
    p+=1
print('TOTAL',len(rows),b['totalCount'])
print('FIELDS',sorted(rows[0]) if rows else [])
for x in rows:
    if '설계' in str(x.get('cntrctNm')):
        print('ROW',json.dumps({k:x.get(k) for k in ('cntrctNm','cntrctCnclsDate','cntrctDate','rgstDt','dminsttList','corpList','cntrctInsttNm')},ensure_ascii=False))
