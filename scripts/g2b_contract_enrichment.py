"""Best-effort, read-only G2B contract evidence for production Telegram alerts."""

import datetime as dt
import html
import json
import re
import threading
import time
import unicodedata
from urllib.parse import unquote

import requests

_BASE = 'https://apis.data.go.kr/1230000/ao/CntrctInfoService/'
_OPERATIONS = {
    'design': 'getCntrctInfoListServcPPSSrch',
    'works': 'getCntrctInfoListCnstwkPPSSrch',
}
_TITLE_FIELD = {'design': 'cntrctNm', 'works': 'cnstwkNm'}
_WINDOW_DAYS = 7  # longer ranges are rejected (resultCode 07)
_WINDOW_COUNT = {'design': 52, 'works': 52}
_PAGE_SIZE = 50
_MAX_PAGES = 2
_MAX_REQUESTS = 300
_MAX_SECONDS = 300.0
_SOCKET_TIMEOUT = 15.0
_MAX_BYTES = 512 * 1024

# Strip only explicit delivery/role suffixes. Keep geographical and segment text
# even if the upstream formatting varies in spacing. No substring match locally.
_DELIVERY_SUFFIX = re.compile(
    r'(?:\s*[-–·,:]\s*|\s+|(?=\())(?:\(?\s*관급\s*(?:자재|물품)\b[^()]*'
    r'(?:\([^()]*\))?\)?|\(\s*잔디\s*보호\s*매트\s*\))$'
)
# Delivery titles also end in “-잔디보호매트” or start with “[관급자재]”.
_MATERIAL_TAIL = re.compile(
    r'\s*[-–·,:_]\s*잔디\s*보호\s*매트(?:\s*(?:구입|구매|설치|납품))?$')
_MATERIAL_HEAD = re.compile(r'^\s*[\[(]\s*(?:관급|사급)[^\])]*[\])]\s*')
# Trade and multi-year contract tags are not part of the project name.
_ROUND_TAG = re.compile(r'\s*\((?:장기\s*계속|\d+\s*차)[^()]*\)')
_TRADE_TAG = re.compile(r'\s*\((?:조경|건축|토목)(?:\s*공사)?\)\s*$')

_DESIGN_SUFFIX = re.compile(
    r'\s*[-–·,:]?\s*(?:(?:기본\s*(?:및|·|/|,)\s*)?(?:기본\s*설계|실시\s*설계)'
    r'(?:\s*용역)?|설계\s*용역)$'
)
_EXCLUDED = re.compile(r'관급|자재|물품|구매|구입|납품|제조|감리|건설사업관리|폐기물|철거|별도발주')
_WORKS_SUFFIX = re.compile(r'\s*(?:공사|사업)$')
_PACKED = re.compile(r'\[([^\[\]]*)\]')
_CONTRACT_NUMBER = re.compile(r'[A-Za-z0-9][A-Za-z0-9-]{0,39}')


def _text(value):
    return ' '.join(unicodedata.normalize('NFC', value).split()) if isinstance(value, str) else ''


def _key(value):
    # Never join consecutive numeric tokens (e.g. “1 2공구” and “12공구”).
    return re.sub(r'(?<!\d) | (?!\d)', '', _text(value))


def _date(value):
    value = _text(value)
    if not re.fullmatch(r'\d{8}|\d{4}-\d{2}-\d{2}', value, re.ASCII):
        return None
    try:
        return dt.date.fromisoformat(value)
    except ValueError:
        return None


def _groups(value):
    if not isinstance(value, str) or _PACKED.sub('', value).strip():
        return []
    return [entry.split('^') for entry in _PACKED.findall(value)]


def _agency_matches(row, agency):
    groups = _groups(row.get('dminsttList'))
    return bool(groups) and all(len(g) >= 3 and _key(g[2]) for g in groups) and any(
        _key(g[2]) == agency for g in groups)


def _project(row, role):
    title = _TRADE_TAG.sub('', _ROUND_TAG.sub('', _text(row.get(_TITLE_FIELD[role])))).strip()
    division = _key(row.get('bsnsDivNm'))
    if _EXCLUDED.search(_key(title)):
        return ''
    if role == 'design':
        title, count = _DESIGN_SUFFIX.subn('', title)
        if not count or division != '기술용역':
            return ''
    elif not title or any(tag in division for tag in ('물품', '용역', '외자')):
        return ''
    return _key(_WORKS_SUFFIX.sub('', title))


def _evidence(row):
    groups = _groups(row.get('corpList'))
    if not groups or any(len(g) < 4 or not _text(g[3]) for g in groups):
        return None
    reps = [g for g in groups if _key(g[1]) in {'대표', '대표업체'}]
    if not reps and len(groups) == 1:
        reps = groups
    if len(reps) != 1:
        return None
    name = _text(reps[0][3])
    number = next((n for f in ('untyCntrctNo', 'dcsnCntrctNo')
                   if _CONTRACT_NUMBER.fullmatch(n := _text(row.get(f)))), None)
    if not number or len(name) > 150 or any(unicodedata.category(c).startswith('C') for c in name):
        return None
    # A number from the official API is safer than inferring a deep link.
    return html.escape(name), f'나라장터 계약번호 {html.escape(number)}'


def _decode_page(data):
    envelope = data['response']
    if envelope['header']['resultCode'] != '00':
        raise ValueError
    body = envelope['body']
    total = body['totalCount']
    if type(total) not in (int, str) or not re.fullmatch(r'[0-9]+', str(total)):
        raise ValueError
    total = int(total)
    rows = body.get('items')
    if isinstance(rows, dict) and 'item' in rows:
        rows = rows['item']
    if isinstance(rows, dict):
        rows = [rows]
    if rows in (None, '') and not total:
        rows = []
    if not isinstance(rows, list) or not all(isinstance(row, dict) for row in rows):
        raise ValueError
    return rows, total


class ContractEnricher:
    """Per-run cache, HTTP request cap, and shared monotonic wall-clock budget."""

    def __init__(self, service_key):
        self._key = unquote(service_key.strip())
        self._cache = {}
        self._deadline = 0.0
        self._requests = 0

    def _read_page(self, role, params):
        # requests timeouts do not bound DNS or slow streaming wall time. A
        # timed-out daemon cannot block exit; the run never starts another
        # request after the shared deadline. At most one worker is outstanding.
        url = _BASE + _OPERATIONS[role]
        deadline = self._deadline
        result = []

        def fetch():
            try:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    return
                timeout = min(remaining, _SOCKET_TIMEOUT)
                with requests.Session() as session:
                    session.trust_env = False
                    with session.get(url, params=params, timeout=(timeout, timeout),
                                     allow_redirects=False, stream=True) as response:
                        if response.status_code != 200:
                            return
                        data = bytearray()
                        for chunk in response.iter_content(chunk_size=8192):
                            if (time.monotonic() >= deadline
                                    or len(data) + len(chunk) > _MAX_BYTES):
                                return
                            data.extend(chunk)
                result.append(_decode_page(json.loads(data)))
            except Exception:
                # Request URLs/errors can contain the private key; never log them.
                return

        if self._requests >= _MAX_REQUESTS or time.monotonic() >= deadline:
            return None
        self._requests += 1
        worker = threading.Thread(target=fetch, daemon=True)
        worker.start()
        worker.join(max(0, deadline - time.monotonic()))
        if result and not worker.is_alive() and time.monotonic() < deadline:
            return result[0]
        return None

    def _search(self, role, query, project, agency, anchor, search_end):
        if role == 'design':
            search_end = anchor
        match = None
        found = False
        for offset in range(_WINDOW_COUNT[role]):
            end = search_end - dt.timedelta(days=offset * _WINDOW_DAYS)
            start = end - dt.timedelta(days=_WINDOW_DAYS - 1)
            total = None
            for page in range(1, _MAX_PAGES + 1):
                data = self._read_page(role, {
                    'serviceKey': self._key, 'type': 'json', 'inqryDiv': '1',
                    'inqryBgnDate': start.strftime('%Y%m%d'), 'inqryEndDate': end.strftime('%Y%m%d'),
                    _TITLE_FIELD[role]: query, 'pageNo': str(page), 'numOfRows': str(_PAGE_SIZE),
                })
                if data is None:
                    return None
                rows, count = data
                if ((total is not None and count != total) or count > _MAX_PAGES * _PAGE_SIZE
                        or len(rows) != min(_PAGE_SIZE, max(0, count - (page - 1) * _PAGE_SIZE))):
                    return None
                total = count
                for row in rows:
                    if _project(row, role) != project or not _agency_matches(row, agency):
                        continue
                    date = _date(row.get('cntrctDate') or row.get('cntrctCnclsDate'))
                    if not date or not start <= date <= end or found:
                        return None
                    found, match = True, _evidence(row)
                if page * _PAGE_SIZE >= total:
                    break
            if found:
                break  # Newest window with a match; older ones are not needed.
        return match

    def footer(self, item):
        design = works = None
        if self._key:
            try:
                title = _text(item.get('cntrctDlvrReqNm'))
                delivery_project = _MATERIAL_HEAD.sub(
                    '', _MATERIAL_TAIL.sub('', _DELIVERY_SUFFIX.sub('', title)))
                stripped = delivery_project != title
                delivery_project = _TRADE_TAG.sub('', delivery_project).strip()
                query = _WORKS_SUFFIX.sub('', delivery_project).strip()
                agency = _key(item.get('dminsttNm'))
                dates = [_date(item.get(field)) for field in ('IntlCntrctDlvrReqDate', 'cntrctDlvrReqDate')]
                anchor = min((d for d in dates if d), default=None)
                search_end = min(max(d for d in dates if d), anchor + dt.timedelta(days=21)) if anchor else None
                # Require an explicit material suffix or a works title; retain
                # the project segment even when the name does not end in 공사.
                if (anchor and agency and 4 <= len(_key(query)) <= 120
                        and not _EXCLUDED.search(_key(query))
                        and (stripped or _WORKS_SUFFIX.search(delivery_project))):
                    cache_key = (_key(query), agency, anchor, search_end)
                    if cache_key not in self._cache:
                        if not self._deadline:
                            self._deadline = time.monotonic() + _MAX_SECONDS
                        self._cache[cache_key] = tuple(
                            self._search(role, query, *cache_key) for role in _OPERATIONS)
                    design, works = self._cache[cache_key]
            except Exception:
                pass  # Optional enrichment must never fail the existing alert.
        sources = [f'{label} — {evidence[1]}' for label, evidence in (('설계', design), ('시공', works)) if evidence]
        source = ' / '.join(sources) or '미확인'
        return (f'설계사: {design[0] if design else "미확인"}\n'
                f'시공사: {works[0] if works else "미확인"}\n출처: {source}')
