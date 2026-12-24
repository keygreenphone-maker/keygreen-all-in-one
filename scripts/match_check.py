# 읽기 전용: 최근 발주 20건의 설계사·시공사 매칭을 로그에 출력. 전송·저장 없음.
import json, os
import firebase_admin
from firebase_admin import credentials, firestore
import g2b_delivery_monitor as m
firebase_admin.initialize_app(credentials.Certificate(json.loads(os.environ['FIREBASE_SERVICE_ACCOUNT'])))
db = firestore.client()
docs = [d.to_dict() for d in db.collection(m.FIRESTORE_COLLECTION).stream()]
orders = {}
for d in sorted(docs, key=lambda x: (str(x.get('cntrctDlvrReqDate') or ''), str(x.get('notifiedAt') or '')), reverse=True):
    orders.setdefault(d.get('cntrctDlvrReqNo'), d)
items = list(orders.values())[:20]
lookup = m.build_design_lookup(db, items)
for i, it in enumerate(items, 1):
    print(f"CHECK|{i}|{m._fmt_date(it.get('cntrctDlvrReqDate'))}|{it.get('cntrctDlvrReqNm')}|{it.get('dminsttNm')}")
    for line in lookup(it).strip().split('\n'):
        print('CHECK|   ' + line)
