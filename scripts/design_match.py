"""발주 계약명·수요기관으로 설계용역 계약을 찾는다 (AI 미사용)."""

import collections
import html
import math
import re

_NOISE = re.compile(
    r'잔디\s*보호\s*매트|관급\s*자재|관급|사급|혁신\s*제품|실시\s*설계|기본\s*설계|기본\s*계획|설계\s*용역|조달\s*구매')
_STOP = set('자재 구매 구입 설치 납품 지급 공사 사업 조성 용역 설계 실시 기본 신축 조경 건축 토목 정비 및 일원 '
            '변경 단계 구간 확장 확충 보완 부대 공원관리용'.split())
# 어느 지역에나 있는 말. 이것만 겹치면 같은 사업으로 보지 않는다.
_GENERIC = re.compile(
    r'파크골프장|파크|골프장|체육공원|공원|녹지|광장|정원|도시숲|생활환경숲|생활밀착형숲|숲|실외|체육시설|'
    r'운동장|농촌공간|기후대응|복합문화|쉼터|놀이터|산책로|지방|지구|마을|다목적|\d+')
_FACILITY = re.compile(r'파크골프장|골프장|체육공원|공원|정원|광장|도시숲|숲|운동장|녹지')
# 같은 사업 이름이 붙어도 조경 설계가 아닌 부대 용역. 발주명에 같은 말이 있으면 남긴다.
_SIDE = ('설계의도', '도로', '진입로', '조명', '전기', '통신', '소방', '지장물')
# 행정구역 통합·개칭 전후 이름
_PROVINCE_ALIAS = {
    '전남광주통합특별시': {'전남광주통합특별시', '전라남도', '광주광역시'},
    '강원특별자치도': {'강원특별자치도', '강원도'},
    '전북특별자치도': {'전북특별자치도', '전라북도'},
}


def _tokens(title):
    text = _NOISE.sub(' ', str(title or ''))
    text = re.sub(r'[\[\]()<>「」\-–·,:_/~.]', ' ', text)
    out = []
    for word in text.split():
        word = re.sub(r'(조성사업|조성공사|조성|사업|공사|용역|신축|정비|일대|일원)$', '', word)
        if word and word not in _STOP and not re.fullmatch(r'\d+(차|차분|년|년도|단계|공구)?', word):
            out.append(word)
    return out


def _grams(tokens):
    joined = ''.join(tokens)
    return {joined[i:i + 2] for i in range(len(joined) - 1)}


def same_agency(delivery_agency, contract_agency):
    """시·군·구 이름이 같아야 한다. 도 이름은 개칭 전후를 같게 본다."""
    mine = re.sub(r'\(.*?\)', ' ', str(delivery_agency or '')).split()
    other = re.sub(r'\(.*?\)', ' ', str(contract_agency or '')).split()
    if not mine or not other:
        return False
    local = [w for w in mine[1:] if re.search(r'(시|군|구)$', w)]
    if not local:
        return mine[-1] in other
    if local[0] not in other:
        return False
    head = other[0]
    if head == local[0] or not re.search(r'(특별시|광역시|특별자치시|특별자치도|도)$', head):
        return True
    return head == mine[0] or head in _PROVINCE_ALIAS.get(mine[0], set())


class Matcher:
    """contracts: [계약일 YYYY-MM-DD, 계약명, 수요기관, 업체] 목록.

    weights: 단어 희귀도를 빌려올 Matcher. 목록이 작을 때(수요기관으로 거른 공사계약) 쓴다.
    prefer: 계약명에 이 말이 있으면 우선한다(공사는 '조경').
    """

    def __init__(self, contracts, weights=None, prefer=None):
        self.rows = [(c, _grams(_tokens(c[1]))) for c in contracts
                     if not re.search('감리|건설사업관리|폐기물', c[1])]
        self.prefer = prefer
        if weights:
            self.df, self.total = weights.df, weights.total
        else:
            self.df = collections.Counter(g for _, grams in self.rows for g in grams)
            self.total = len(self.rows)

    def _weight(self, grams):
        n = self.total
        return sum(math.log((n + 1) / (self.df[g] + 1)) for g in grams)

    def find(self, title, agency, order_date):
        """('확실'|'추정'|'미확인', [(업체, 용역명)])"""
        # 유지관리용 구매는 특정 사업이 아니라 설계·시공 계약이 없다
        if re.search(r'관리용|유지\s*관리', title):
            return '미확인', []
        tokens = _tokens(title)
        query = _grams(tokens)
        distinct = _grams([w for w in (_GENERIC.sub('', t) for t in tokens) if w])
        total = self._weight(query) or 1
        facility = set(_FACILITY.findall(title))
        found = []
        for (date, name, buyer, vendor), grams in self.rows:
            shared = query & grams
            if not shared or (order_date and date > order_date) or not same_agency(agency, buyer):
                continue
            if any(w in name and w not in title for w in _SIDE):
                continue
            # 철거만 하는 공사는 조성 공사의 시공사가 아니다
            if '철거' in name and '조성' not in name and '철거' not in title:
                continue
            cover = self._weight(shared) / total
            back = self._weight(shared) / (self._weight(grams) or 1)
            # 지명·시설 고유어가 하나도 안 겹치면 후보에서 뺀다
            # 고유어가 없는 발주명(예: '광장일대')은 어느 계약인지 가릴 수 없다
            if not distinct & grams:
                continue
            # 시설 종류(파크골프장·정원 등)가 있는 발주는 설계도 같은 종류여야 한다
            if facility and not any(f in name for f in facility):
                continue
            bonus = 0.1 if self.prefer and self.prefer in name else 0
            found.append((cover + back / 2 + bonus, cover, back, date, vendor, name))
        if not found:
            return '미확인', []
        found.sort(reverse=True, key=lambda f: (round(f[0], 2), f[3]))
        score, cover, back, date, vendor, name = found[0]
        if cover < 0.35:
            return '미확인', []
        sure = bool(distinct) and (len(tokens) > 1 or back >= 0.8) and (
            cover >= 0.95 or (cover >= 0.6 and back >= 0.8))
        rivals = [f for f in found[1:] if f[0] >= score - 0.05 and f[4] != vendor]
        if rivals:
            return '추정', [(vendor, name), (rivals[0][4], rivals[0][5])]
        # 해마다 반복되는 사업은 오래된 설계를 확실하다고 하지 않는다
        if order_date and re.search(r'생활환경숲|도시숲|도시공원|정원 조성', title):
            if int(order_date[:4]) - int(date[:4]) > 2:
                return '미확인', []
        return ('확실' if sure else '추정'), [(vendor, name)]


def design_line(level, hits, label='설계사'):
    """텔레그램 HTML 모드용 한 줄."""
    if level == '확실':
        return f'{label}: {html.escape(hits[0][0])}'
    if level == '추정':
        parts = ' 또는 '.join(f'{html.escape(v)} ({html.escape(n[:40])})' for v, n in hits)
        return f'{label}(추정): {parts}'
    return f'{label}: 미확인'
