"""설계용역 계약을 주 단위로 받아 Firestore에 쌓는다. 알림 전송은 하지 않는다."""

import argparse
import datetime as dt
import gzip
import json
import os
import re
import sys
import time
from urllib.parse import unquote

import requests

URL = ('https://apis.data.go.kr/1230000/ao/CntrctInfoService/'
       'getCntrctInfoListServcPPSSrch')
COLLECTION = 'designContracts'
HISTORY_WEEKS = 156   # 약 3년
REFRESH_WEEKS = 6     # 늦게 등록되는 계약 때문에 최근 주는 다시 받는다
FORMAT = 2            # 저장 형식이 바뀌면 올린다. 옛 형식의 주는 다시 받는다


def parse_row(item):
    """API 항목 -> [계약일, 용역명, 수요기관, 업체]. 쓸 수 없으면 None."""
    title = str(item.get('cntrctNm') or '').strip()
    date = str(item.get('cntrctCnclsDate') or item.get('cntrctDate') or '')[:10]
    agencies = [g.split('^') for g in re.findall(r'\[([^\]]*)\]', str(item.get('dminsttList') or ''))]
    corps = [g.split('^') for g in re.findall(r'\[([^\]]*)\]', str(item.get('corpList') or ''))]
    agencies = [g[2] for g in agencies if len(g) > 2 and g[2]]
    corps = [g for g in corps if len(g) > 3 and g[3]]
    if '설계' not in title or not agencies or not corps:
        return None
    lead = next((g for g in corps if g[1] == '주계약업체'), corps[0])
    # 대표업체를 앞에 두고 공동 참여 업체를 모두 적는다
    vendor = ', '.join(dict.fromkeys([lead[3]] + [g[3] for g in corps]))
    return [date, title, ' '.join(agencies), vendor]


def week_starts(today, stored):
    """이번에 받을 주(월요일) 목록: 최근 주 전부 + 아직 없는 과거 주(최신부터)."""
    monday = today - dt.timedelta(days=today.weekday())
    every = [monday - dt.timedelta(weeks=i) for i in range(HISTORY_WEEKS)]
    return every[:REFRESH_WEEKS], [w for w in every[REFRESH_WEEKS:] if w.isoformat() not in stored]


def _get(params):
    for attempt in range(8):
        try:
            body = requests.get(URL, params=params, timeout=(10, 30)).json()['response']
            if body['header']['resultCode'] != '00':
                raise RuntimeError('resultCode ' + body['header']['resultCode'])
            return body['body']
        except Exception as error:   # 오류 본문에 키가 섞일 수 있어 종류만 남긴다
            print('  재시도', type(error).__name__, flush=True)
            time.sleep(min(3 * (attempt + 1), 15))
    raise RuntimeError('조회 실패')


def fetch_week(start, key):
    rows, seen, page = [], 0, 1
    while True:
        body = _get({'serviceKey': key, 'type': 'json', 'inqryDiv': '1', 'cntrctNm': '설계',
                     'inqryBgnDate': start.strftime('%Y%m%d'),
                     'inqryEndDate': (start + dt.timedelta(days=6)).strftime('%Y%m%d'),
                     'pageNo': str(page), 'numOfRows': '500'})
        items = body.get('items') or []
        if isinstance(items, dict):
            items = items.get('item', [])
        if isinstance(items, dict):
            items = [items]
        seen += len(items)
        rows += [r for r in map(parse_row, items) if r]
        total = int(body['totalCount'])
        if seen >= total:
            return rows
        if not items:
            raise RuntimeError('페이지 누락')
        page += 1


def pack(rows):
    return gzip.compress(json.dumps(rows, ensure_ascii=False).encode())


def load_contracts(db):
    rows = []
    for doc in db.collection(COLLECTION).stream(timeout=60):
        rows += json.loads(gzip.decompress(doc.to_dict()['data']))
    return rows


def current_weeks(db):
    return {d.id for d in db.collection(COLLECTION).stream(timeout=60)
            if d.to_dict().get('v') == FORMAT}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--minutes', type=float, default=20)
    args = parser.parse_args()

    import firebase_admin
    from firebase_admin import credentials, firestore
    firebase_admin.initialize_app(credentials.Certificate(
        json.loads(os.environ['FIREBASE_SERVICE_ACCOUNT'])))
    db = firestore.client()
    key = unquote(os.environ['G2B_CONTRACT_SERVICE_KEY'].strip())

    stored = current_weeks(db)
    recent, missing = week_starts(dt.datetime.now(dt.timezone(dt.timedelta(hours=9))).date(), stored)
    deadline = time.monotonic() + args.minutes * 60
    done = failed = 0
    for start in recent + missing:
        if time.monotonic() > deadline or failed >= 3:
            break
        try:
            rows = fetch_week(start, key)
        except RuntimeError as error:
            print(f'{start} 실패: {error}')
            failed += 1
            continue
        db.collection(COLLECTION).document(start.isoformat()).set({'data': pack(rows), 'v': FORMAT})
        done += 1
        print(f'{start} {len(rows)}건', flush=True)
    stored = current_weeks(db)
    print(f'이번 {done}주 저장, 실패 {failed}, 누적 {len(stored)}/{HISTORY_WEEKS}주')
    if done == 0:
        sys.exit(1)


if __name__ == '__main__':
    main()
