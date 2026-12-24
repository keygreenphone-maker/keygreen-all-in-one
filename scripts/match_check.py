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
from design_contract_sync import load_contracts
from design_match import Matcher, same_agency
design = Matcher(load_contracts(db))
agencies = {i.get('dminsttNm') or '' for i in items}
works = Matcher(load_contracts(db, 'works', lambda r: any(same_agency(a, r[2]) for a in agencies)), weights=design, prefer='조경')
for i, it in enumerate(items, 1):
    print(f"CHECK|{i}|{m._fmt_date(it.get('cntrctDlvrReqDate'))}|{it.get('cntrctDlvrReqNm')}|{it.get('dminsttNm')}")
    for label, matcher in (('설계', design), ('시공', works)):
        level, hits = matcher.find(it.get('cntrctDlvrReqNm') or '', it.get('dminsttNm') or '', m._fmt_date(it.get('cntrctDlvrReqDate')))
        print(f'CHECK|   {label}|{level}|{hits}')
