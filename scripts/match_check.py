import json,os,time
import firebase_admin
from firebase_admin import credentials, firestore
from design_contract_sync import load_contracts
from design_match import Matcher
firebase_admin.initialize_app(credentials.Certificate(json.loads(os.environ['FIREBASE_SERVICE_ACCOUNT'])))
t=time.time(); rows=load_contracts(firestore.client()); m=Matcher(rows)
print('CHECK rows',len(rows),'load sec',round(time.time()-t,1))
for d,title,a in json.load(open('orders.json')):
    level,hits=m.find(title,a,d)
    print('CHECK',level,'|',title,'|',a,'|',hits)
print('CHECK sec',round(time.time()-t,1))
