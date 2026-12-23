# 읽기 전용: 오늘(KST) 알림 보낸 납품요구를 새 형식으로 로그에 출력. 전송·저장 없음.
import json,os
import firebase_admin
from firebase_admin import credentials, firestore
import g2b_delivery_monitor as m
firebase_admin.initialize_app(credentials.Certificate(json.loads(os.environ['FIREBASE_SERVICE_ACCOUNT'])))
db=firestore.client()
items=[d.to_dict() for d in db.collection(m.FIRESTORE_COLLECTION).where('notifiedAt','>=','2026-12-22T15:00').stream()]
print('PV|COUNT',len(items),'WEEKS',len(list(db.collection('designContracts').list_documents())))
lookup=m.build_design_lookup(db)
for it in sorted(items,key=lambda x:x['notifiedAt']):
    for line in (it['notifiedAt'][:16]+'\n'+m.format_telegram_message(it)+lookup(it)).split('\n'):
        print('PV|'+line)
    print('PV|=====')
