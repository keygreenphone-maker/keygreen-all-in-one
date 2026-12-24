import datetime as dt
import pathlib
import sys
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / 'scripts'))
from design_contract_sync import parse_row, request_args, week_starts
from design_match import Matcher, design_line, same_agency

ROWS = [
    ['2023-11-27', '학야리 파크골프장 조성사업 실시설계용역', '강원특별자치도 고성군', '반석'],
    ['2026-12-15', '파크골프장 조성공사 실시설계 용역', '전남광주통합특별시 여수시', '중원'],
    ['2025-10-17', '영암 현충공원 조성사업 기본 및 실시설계 용역', '전라남도 영암군', '라온'],
    ['2023-06-12', '증포동 둘레길 조성공사 실시설계용역', '경기도 이천시', '비젼'],
]


class MatchTest(unittest.TestCase):
    def setUp(self):
        self.m = Matcher(ROWS)

    def test_sure_match(self):
        level, hits = self.m.find('학야리 파크골프장 조성사업 관급자재(잔디보호매트)', '강원특별자치도 고성군', '2026-12-15')
        self.assertEqual((level, hits[0][0]), ('확실', '반석'))

    def test_other_region_generic_title_is_unknown(self):
        self.assertEqual(self.m.find('대마 파크골프장 조성사업', '전남광주통합특별시 영광군', '2026-12-18')[0], '미확인')

    def test_renamed_province_is_same_agency(self):
        self.assertTrue(same_agency('전남광주통합특별시 영암군', '전라남도 영암군'))
        self.assertFalse(same_agency('강원특별자치도 고성군', '경상남도 고성군'))

    def test_different_facility_is_not_a_match(self):
        self.assertEqual(self.m.find('증포동 체육공원 조성사업', '경기도 이천시', '2026-12-15')[0], '미확인')

    def test_design_after_order_is_ignored(self):
        self.assertEqual(self.m.find('학야리 파크골프장 조성사업', '강원특별자치도 고성군', '2023-01-01')[0], '미확인')

    def test_side_contracts_are_ignored(self):
        m = Matcher([['2026-01-01', '숙등 파크 일원 도로정비공사 실시설계용역', '부산광역시 북구', '가'],
                     ['2026-01-01', '숙등 파크 신축공사 설계의도구현 용역', '부산광역시 북구', '나']])
        self.assertEqual(m.find('숙등 파크 신축공사(조경)', '부산광역시 북구', '2026-12-22')[0], '미확인')

    def test_parking_mentioned_in_park_design_is_kept(self):
        m = Matcher(ROWS + [['2026-10-02', '북삼인평공원 실시설계(지하주차장, 공원) 용역', '경상북도 칠곡군', '경호']])
        self.assertEqual(m.find('북삼 인평공원 조성사업', '경상북도 칠곡군', '2026-12-21')[1][0][0], '경호')

    def test_demolition_only_contract_is_not_the_contractor(self):
        m = Matcher(ROWS + [['2026-01-01', '북삼인평공원 철거공사', '경상북도 칠곡군', '철거']])
        self.assertEqual(m.find('북삼 인평공원 조성사업', '경상북도 칠곡군', '2026-12-21')[0], '미확인')

    def test_demolition_and_construction_contract_is_kept(self):
        m = Matcher(ROWS + [['2026-01-01', '일산호수공원 철거 및 녹지광장 조성공사', '경기도 고양시', '대림']])
        self.assertNotEqual(m.find('일산호수공원 녹지광장 잔디보호매트 구매 설치', '경기도 고양시', '2026-12-14')[0], '미확인')

    def test_maintenance_purchase_has_no_project(self):
        m = Matcher(ROWS + [['2026-01-01', '기업도시 수변공원 화장실 설치 실시설계용역', '강원특별자치도 원주시', '한울']])
        self.assertEqual(m.find('기업도시 공원관리용 잔디보호매트 구입', '강원특별자치도 원주시', '2026-12-18'), ('미확인', []))

    def test_title_without_a_place_name_is_unknown(self):
        m = Matcher(ROWS + [['2026-01-01', '의정부지 역사유적광장 일대 가을꽃 식재 공사', '서울특별시 중부공원여가센터', '정원사']])
        self.assertEqual(m.find('광장일대 잔디보호매트 조달구매', '서울특별시 중부공원여가센터', '2026-12-18'), ('미확인', []))

    def test_line_escapes_html(self):
        self.assertEqual(design_line('확실', [('A&B', 'x')]), '설계사: A&amp;B')
        self.assertEqual(design_line('미확인', []), '설계사: 미확인')


class SyncTest(unittest.TestCase):
    def test_parse_row_takes_lead_company(self):
        row = parse_row({
            'cntrctNm': '공원 실시설계', 'cntrctCnclsDate': '2026-12-08',
            'dminsttList': '[1^1^경기도 이천시^지방자치단체^^^]',
            'corpList': '[1^도급업체^공동^가^x^k],[2^주계약업체^공동^나^y^k]'})
        self.assertEqual(row, ['2026-12-08', '공원 실시설계', '경기도 이천시', '나, 가'])

    def test_works_rows_keep_landscape_names_only(self):
        item = {'cnstwkNm': '숙등 공원 조경공사', 'cntrctCnclsDate': '2026-12-08',
                'dminsttList': '[1^1^부산광역시 북구^x^^^]', 'corpList': '[1^주계약업체^단독^가^y^k]'}
        self.assertEqual(parse_row(item, 'works')[3], '가')
        self.assertIsNone(parse_row({**item, 'cnstwkNm': '공원 전기공사'}, 'works'))

    def test_contractor_line_prefers_landscape_contract(self):
        base = Matcher(ROWS)
        m = Matcher([['2026-01-01', '숙등 파크 신축 건축공사', '부산광역시 북구', '건축사'],
                     ['2026-01-01', '숙등 파크 신축 조경공사', '부산광역시 북구', '조경사']],
                    weights=base, prefer='조경')
        level, hits = m.find('숙등 파크 신축공사(조경)', '부산광역시 북구', '2026-12-22')
        self.assertEqual(hits[0][0], '조경사')
        self.assertTrue(design_line(level, hits, '시공사').startswith('시공사'))

    def test_week_starts_skips_stored_history_only(self):
        recent, missing = week_starts(dt.date(2026, 12, 23), {'2026-12-21', '2026-11-09'})
        self.assertEqual(recent[0], dt.date(2026, 12, 21))
        self.assertNotIn(dt.date(2026, 11, 9), missing)


class ProxyRequestTest(unittest.TestCase):
    URL = 'https://apis.data.go.kr/1230000/ao/CntrctInfoService/getCntrctInfoListCnstwkPPSSrch'

    def test_goes_through_proxy_when_both_secrets_are_set(self):
        url, params, headers = request_args(self.URL, {'pageNo': '1', 'numOfRows': '999'},
                                            {'G2B_PROXY_URL': 'https://p/api/g2b-proxy', 'PROXY_SECRET': 's'})
        self.assertEqual(url, 'https://p/api/g2b-proxy')
        self.assertEqual(params['op'], 'getCntrctInfoListCnstwkPPSSrch')
        self.assertEqual(headers, {'x-proxy-key': 's'})

    def test_calls_directly_without_secrets(self):
        url, params, headers = request_args(self.URL, {'pageNo': '1'}, {'G2B_PROXY_URL': ''})
        self.assertEqual((url, params, headers), (self.URL, {'pageNo': '1'}, {}))


if __name__ == '__main__':
    unittest.main()
