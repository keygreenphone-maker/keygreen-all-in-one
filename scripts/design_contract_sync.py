"""설계용역·공사 계약을 주 단위로 받아 Firestore에 쌓는다. 알림 전송은 하지 않는다."""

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


# 공사계약은 주당 2만 건이라 잔디가 깔릴 만한 이름만 저장한다
_WORKS_KEEP = re.compile(r'공원|골프|조경|숲|정원|광장|체육|운동|녹지|잔디|놀이|쉼터|지구|마을|학교|파크|'
                         r'하천|천변|수변|문화|센터|생태|관광|캠핑|야구|축구')
_WORKS_DROP = re.compile(r'설계|감리|용역|전기|통신|소방|폐기물|구매|자재|제조')
KINDS = {
    'design': {
        'url': URL, 'field': 'cntrctNm', 'filter': {'cntrctNm': '설계'}, 'collection': 'designContracts',
        'weeks': HISTORY_WEEKS, 'keep': lambda t: '설계' in t,
    },
    'works': {
        'url': URL.replace('ListServc', 'ListCnstwk'), 'field': 'cnstwkNm', 'filter': {},
        'collection': 'worksContracts', 'weeks': 78,
        'keep': lambda t: bool(_WORKS_KEEP.search(t)) and not _WORKS_DROP.search(t),
    },
}


def parse_row(item, kind='design'):
    """API 항목 -> [계약일, 계약명, 수요기관, 업체]. 쓸 수 없으면 None."""
    title = str(item.get(KINDS[kind]['field']) or '').strip()
    date = str(item.get('cntrctCnclsDate') or item.get('cntrctDate') or '')[:10]
    agencies = [g.split('^') for g in re.findall(r'\[([^\]]*)\]', str(item.get('dminsttList') or ''))]
    corps = [g.split('^') for g in re.findall(r'\[([^\]]*)\]', str(item.get('corpList') or ''))]
    agencies = [g[2] for g in agencies if len(g) > 2 and g[2]]
    corps = [g for g in corps if len(g) > 3 and g[3]]
    if not KINDS[kind]['keep'](title) or not agencies or not corps:
        return None
    lead = next((g for g in corps if g[1] == '주계약업체'), corps[0])
    # 대표업체를 앞에 두고 공동 참여 업체를 모두 적는다
    vendor = ', '.join(dict.fromkeys([lead[3]] + [g[3] for g in corps]))
    return [date, title, ' '.join(agencies), vendor]


def week_starts(today, stored, weeks=HISTORY_WEEKS):
    """이번에 받을 주(월요일) 목록: 최근 주 전부 + 아직 없는 과거 주(최신부터)."""
    monday = today - dt.timedelta(days=today.weekday())
    every = [monday - dt.timedelta(weeks=i) for i in range(weeks)]
    return every[:REFRESH_WEEKS], [w for w in every[REFRESH_WEEKS:] if w.isoformat() not in stored]


def request_args(url, params, env):
    """프록시 설정이 둘 다 있으면 서울 프록시를 거친다. (주소, 파라미터, 헤더)를 돌려준다."""
    proxy, secret = env.get('G2B_PROXY_URL'), env.get('PROXY_SECRET')
    if not (proxy and secret):
        return url, params, {}
    return proxy, {**params, 'op': url.rsplit('/', 1)[1]}, {'x-proxy-key': secret}


def _get(url, params):
    for attempt in range(8):
        try:
            target, query, headers = request_args(url, params, os.environ)
            response = requests.get(target, params=query, headers=headers, timeout=(10, 40))
            if not response.ok:
                print('  HTTP', response.status_code, flush=True)
            body = response.json()['response']
            if body['header']['resultCode'] != '00':
                raise RuntimeError('resultCode ' + body['header']['resultCode'])
            return body['body']
        except Exception as error:   # 오류 본문에 키가 섞일 수 있어 종류만 남긴다
            print('  재시도', type(error).__name__, flush=True)
            time.sleep(min(3 * (attempt + 1), 15))
    raise RuntimeError('조회 실패')


def fetch_week(start, key, kind='design'):
    spec = KINDS[kind]
    # 프록시(Vercel)는 응답 크기에 한도가 있어 한 번에 받는 건수를 줄인다
    size = '500' if os.environ.get('G2B_PROXY_URL') and os.environ.get('PROXY_SECRET') else '999'
    rows, seen, page = [], 0, 1
    while True:
        body = _get(spec['url'], {'serviceKey': key, 'type': 'json', 'inqryDiv': '1', **spec['filter'],
                     'inqryBgnDate': start.strftime('%Y%m%d'),
                     'inqryEndDate': (start + dt.timedelta(days=6)).strftime('%Y%m%d'),
                     'pageNo': str(page), 'numOfRows': size})
        items = body.get('items') or []
        if isinstance(items, dict):
            items = items.get('item', [])
        if isinstance(items, dict):
            items = [items]
        seen += len(items)
        rows += [r for r in (parse_row(i, kind) for i in items) if r]
        total = int(body['totalCount'])
        if seen >= total:
            return rows
        if not items:
            raise RuntimeError('페이지 누락')
        page += 1


def pack(rows):
    return gzip.compress(json.dumps(rows, ensure_ascii=False).encode())


def load_contracts(db, kind='design', keep=None):
    rows = []
    for doc in db.collection(KINDS[kind]['collection']).stream(timeout=60):
        week = json.loads(gzip.decompress(doc.to_dict()['data']))
        rows += week if keep is None else [r for r in week if keep(r)]
    return rows


def current_weeks(db, collection):
    return {d.id for d in db.collection(collection).stream(timeout=60)
            if d.to_dict().get('v') == FORMAT}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--minutes', type=float, default=20)
    parser.add_argument('--kind', choices=KINDS, default='design')
    args = parser.parse_args()
    spec = KINDS[args.kind]

    import firebase_admin
    from firebase_admin import credentials, firestore
    firebase_admin.initialize_app(credentials.Certificate(
        json.loads(os.environ['FIREBASE_SERVICE_ACCOUNT'])))
    db = firestore.client()
    key = unquote(os.environ['G2B_CONTRACT_SERVICE_KEY'].strip())

    stored = current_weeks(db, spec['collection'])
    today = dt.datetime.now(dt.timezone(dt.timedelta(hours=9))).date()
    recent, missing = week_starts(today, stored, spec['weeks'])
    deadline = time.monotonic() + args.minutes * 60
    done = failed = 0
    for start in recent + missing:
        if time.monotonic() > deadline or failed >= 3:
            break
        try:
            rows = fetch_week(start, key, args.kind)
        except RuntimeError as error:
            print(f'{start} 실패: {error}')
            failed += 1
            continue
        db.collection(spec['collection']).document(start.isoformat()).set({'data': pack(rows), 'v': FORMAT})
        done += 1
        print(f'{start} {len(rows)}건', flush=True)
    stored = current_weeks(db, spec['collection'])
    print(f"이번 {done}주 저장, 실패 {failed}, 누적 {len(stored)}/{spec['weeks']}주")
    if done == 0:
        sys.exit(1)


if __name__ == '__main__':
    main()
