import os,requests,time,json
from urllib.parse import unquote
key=unquote(os.environ['KEY'].strip())
URL='https://apis.data.go.kr/1230000/ao/CntrctInfoService/getCntrctInfoListCnstwkPPSSrch'
def get(b,e,n,extra={}):
    for i in range(8):
        try:
            r=requests.get(URL,params={'serviceKey':key,'type':'json','inqryDiv':'1','inqryBgnDate':b,'inqryEndDate':e,'pageNo':1,'numOfRows':n,**extra},timeout=40).json()['response']
            assert r['header']['resultCode']=='00'
            return r['body']
        except Exception as ex:
            print('retry',type(ex).__name__); time.sleep(5)
b=get('20261207','20261213',5)
print('ONE|TOTAL',b['totalCount'])
it=b['items']; it=it.get('item',it) if isinstance(it,dict) else it
print('ONE|FIELDS',sorted(it[0]))
for x in it[:3]: print('ONE|',json.dumps({k:x.get(k) for k in ('cnstwkNm','cntrctNm','cntrctCnclsDate','cntrctDate','dminsttList','corpList')},ensure_ascii=False))
