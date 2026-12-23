import datetime as dt
import json
import os
import sys
import threading
import unittest
from unittest.mock import MagicMock, Mock, patch

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'scripts'))
import g2b_delivery_monitor as monitor
import g2b_contract_enrichment as contracts

PROJECT = '솔빛공원 2공구 조성'
AGENCY = '솔빛시 공원과'
ITEM = {
    'prdctIdntNo': monitor.PRODUCT_IDS[0], 'prdctSno': '1',
    'cntrctDlvrReqNo': 'SYNTHETIC', 'cntrctDlvrReqChgOrd': '00',
    'cntrctDlvrReqNm': PROJECT + '공사 - 관급자재 잔디보호매트',
    'dminsttNm': AGENCY, 'corpNm': '가상 납품업체',
    'IntlCntrctDlvrReqDate': '20261210', 'cntrctDlvrReqDate': '20261215',
}
UNKNOWN = '설계사: 미확인\n시공사: 미확인\n출처: 미확인'


def row(role, **overrides):
    design = role == 'design'
    return {
        ('cntrctNm' if design else 'cnstwkNm'): PROJECT + ('공사 실시설계 용역' if design else '공사'),
        'cntrctDate': '2026-12-01', 'bsnsDivNm': '기술용역' if design else '공사',
        'dminsttList': f'[1^12345^{AGENCY}]',
        'corpList': '[1^공동^x^다른 업체][2^대표^x^설계 & <파트너>]' if design else '[1^대표^x^가상 시공사]',
        'untyCntrctNo': 'R26DESIGN1' if design else 'R26WORKS01',
        **overrides,
    }


def response(items, *, total=None, code='00'):
    result = MagicMock(status_code=200)
    result.__enter__.return_value = result
    body = {'items': items, 'totalCount': len(items) if total is None else total}
    result.iter_content.return_value = [json.dumps({'response': {
        'header': {'resultCode': code}, 'body': body,
    }}).encode()]
    return result


class ContractEnrichmentTest(unittest.TestCase):
    def setUp(self):
        transport = patch.object(contracts.requests.Session, 'get', side_effect=self.get)
        self.get_mock = transport.start()
        self.addCleanup(transport.stop)

    def get(self, url, *, params, **kwargs):
        start, end = [dt.datetime.strptime(params[k], '%Y%m%d').date()
                      for k in ('inqryBgnDate', 'inqryEndDate')]
        if start <= dt.date(2026, 12, 1) <= end:
            role = 'design' if url.endswith('/getCntrctInfoListServcPPSSrch') else 'works'
            return response([row(role)])
        return response([])

    def test_looks_before_original_order_and_returns_both_roles(self):
        lookup = contracts.ContractEnricher('synthetic%2Bkey')
        footer = lookup.footer(ITEM)
        self.assertEqual(footer, '설계사: 설계 &amp; &lt;파트너&gt;\n시공사: 가상 시공사\n'
                         '출처: 설계 — 나라장터 계약번호 R26DESIGN1 / 시공 — 나라장터 계약번호 R26WORKS01')
        self.assertTrue(self.get_mock.called)
        for call in self.get_mock.call_args_list:
            self.assertIn(call.args[0], [
                'https://apis.data.go.kr/1230000/ao/CntrctInfoService/getCntrctInfoListServcPPSSrch',
                'https://apis.data.go.kr/1230000/ao/CntrctInfoService/getCntrctInfoListCnstwkPPSSrch',
            ])
            self.assertFalse(call.kwargs['allow_redirects'])
            p = call.kwargs['params']
            self.assertEqual(p['serviceKey'], 'synthetic+key')
            self.assertEqual(p['inqryDiv'], '1')
            self.assertEqual(p.get('cntrctNm') or p.get('cnstwkNm'), PROJECT)
            self.assertIn('cntrctNm' if call.args[0].endswith(contracts._OPERATIONS['design'])
                          else 'cnstwkNm', p)
            self.assertLessEqual(p['inqryEndDate'], '20261210' if call.args[0].endswith(
                contracts._OPERATIONS['design']) else '20261215')
            start, end = [dt.datetime.strptime(p[k], '%Y%m%d').date()
                          for k in ('inqryBgnDate', 'inqryEndDate')]
            self.assertEqual((end - start).days, contracts._WINDOW_DAYS - 1)
        calls = self.get_mock.call_count
        self.assertEqual(lookup.footer({**ITEM, 'cntrctDlvrReqChgOrd': '01'}), footer)
        self.assertEqual(self.get_mock.call_count, calls)

    def test_strips_trailing_material_name_and_leading_tag(self):
        for name in (PROJECT + '공사-잔디보호매트', '[관급자재]' + PROJECT + '공사(조경)-잔디보호매트'):
            with self.subTest(name=name):
                footer = contracts.ContractEnricher('fake').footer({**ITEM, 'cntrctDlvrReqNm': name})
                self.assertIn('시공사: 가상 시공사', footer)
                self.assertIn('설계 — 나라장터 계약번호 R26DESIGN1', footer)

    def test_missing_key_uses_no_transport(self):
        self.assertEqual(contracts.ContractEnricher('').footer(ITEM), UNKNOWN)
        self.get_mock.assert_not_called()

    def test_only_listed_public_contract_vendor_needs_no_representative_marker(self):
        self.assertEqual(contracts._evidence(row('works', corpList='[1^^x^가상 시공사]')),
                         ('가상 시공사', '나라장터 계약번호 R26WORKS01'))

    def test_confirmed_contract_can_follow_original_material_order(self):
        project = '가상천 지방정원 조성사업(가상교 일원)'
        def get(url, *, params, **kwargs):
            if (url.endswith(contracts._OPERATIONS['works'])
                    and params['inqryBgnDate'] <= '20260508' <= params['inqryEndDate']):
                return response([row('works', cnstwkNm=project, cntrctDate='20260508')])
            return response([])
        self.get_mock.side_effect = get
        item = {**ITEM, 'cntrctDlvrReqNm': project + ' 관급자재 구입',
                'IntlCntrctDlvrReqDate': '20260421', 'cntrctDlvrReqDate': '20261217'}
        self.assertIn('시공사: 가상 시공사', contracts.ContractEnricher('fake').footer(item))

    def test_rejects_other_segments_agencies_and_non_role_contracts(self):
        def get(url, **kwargs):
            if url.endswith(contracts._OPERATIONS['design']):
                return response([
                    row('design', cntrctNm=PROJECT + '공사 감리 용역'),
                    row('design', cntrctNm=PROJECT + '공사 실시설계 용역', bsnsDivNm='일반용역'),
                    row('design', cntrctNm=PROJECT.replace('2공구', '12공구') + '공사 실시설계 용역'),
                ])
            return response([
                row('works', cnstwkNm=PROJECT + '공사 관급자재 구매'),
                row('works', cnstwkNm=PROJECT + '공사 자재납품공사'),
                row('works', bsnsDivNm='물품'),
                row('works', dminsttList='[1^12345^솔빛시 도로과]'),
            ]) if kwargs['params']['inqryEndDate'] == '20261210' else response([])

        self.get_mock.side_effect = get
        self.assertEqual(contracts.ContractEnricher('fake').footer(ITEM), UNKNOWN)

    def test_keeps_verified_role_when_other_role_is_ambiguous(self):
        def get(url, **kwargs):
            if url.endswith(contracts._OPERATIONS['works']):
                return response([row('works'), row('works', untyCntrctNo='ANOTHER')])
            return self.get(url, **kwargs)

        self.get_mock.side_effect = get
        footer = contracts.ContractEnricher('fake').footer(ITEM)
        self.assertEqual(footer.splitlines()[1:], ['시공사: 미확인', '출처: 설계 — 나라장터 계약번호 R26DESIGN1'])

    def test_uses_complete_pagination_and_wrapped_single_rows(self):
        fillers = [row('design', cntrctNm=f'다른 사업 {i} 실시설계 용역') for i in range(contracts._PAGE_SIZE)]

        def get(url, *, params, **kwargs):
            if url.endswith(contracts._OPERATIONS['design']) and params['inqryEndDate'] == '20261203':
                total = contracts._PAGE_SIZE + 1
                if params['pageNo'] == '1':
                    return response(fillers, total=total)
                return response({'item': row('design')}, total=total)
            return response([])

        self.get_mock.side_effect = get
        self.assertIn('나라장터 계약번호 R26DESIGN1', contracts.ContractEnricher('fake').footer(ITEM))
        self.assertEqual(sum(c.kwargs['params']['pageNo'] == '2' for c in self.get_mock.call_args_list), 1)

    def test_partial_result_errors_redirects_and_bad_json_are_unknown(self):
        oversized = response([row('design')], total=contracts._PAGE_SIZE * contracts._MAX_PAGES + 1)
        inconsistent = response([row('design')], total=2)
        api_error = response([row('design')], code='30')
        redirect = response([row('design')])
        redirect.status_code = 302
        invalid = response([])
        invalid.iter_content.return_value = [b'<html>']
        too_large = response([])
        too_large.iter_content.return_value = [b'x' * (contracts._MAX_BYTES + 1)]
        for reply in (oversized, inconsistent, api_error, redirect, invalid, too_large,
                      contracts.requests.Timeout('synthetic-key embedded in exception')):
            with self.subTest(reply=reply):
                self.get_mock.reset_mock(side_effect=True, return_value=True)
                if isinstance(reply, Exception):
                    self.get_mock.side_effect = reply
                else:
                    self.get_mock.return_value = reply
                self.assertEqual(contracts.ContractEnricher('fake').footer(ITEM), UNKNOWN)
                self.assertEqual(self.get_mock.call_count, 2)

    def test_request_cap_is_shared_across_projects_and_roles(self):
        self.get_mock.side_effect = lambda *a, **k: response([])
        with patch.object(contracts, '_MAX_REQUESTS', 2):
            lookup = contracts.ContractEnricher('fake')
            self.assertEqual(lookup.footer(ITEM), UNKNOWN)
            self.assertEqual(lookup.footer({**ITEM, 'dminsttNm': '다른 수요기관'}), UNKNOWN)
        self.assertEqual(self.get_mock.call_count, 2)

    def test_deadline_does_not_wait_for_stalled_request_or_start_another(self):
        started, release, finished = (threading.Event() for _ in range(3))
        calls = []

        def stall(session, *args, **kwargs):
            try:
                calls.append((session.trust_env, threading.current_thread().daemon))
                started.set()
                release.wait(5)
                return response([])
            finally:
                finished.set()

        with patch.object(contracts, '_MAX_SECONDS', 0.2), \
             patch.object(contracts.requests.Session, 'get', new=stall):
            lookup = contracts.ContractEnricher('fake')
            try:
                self.assertEqual(lookup.footer(ITEM), UNKNOWN)
                self.assertTrue(started.is_set())
                self.assertFalse(finished.is_set())
                self.assertEqual(lookup.footer({**ITEM, 'dminsttNm': '다른 수요기관'}), UNKNOWN)
                self.assertEqual(calls, [(False, True)])
            finally:
                release.set()
                finished.wait(1)

    def test_preview_is_not_enriched_even_with_separate_contract_key(self):
        with patch.object(sys, 'argv', ['monitor', '--test-telegram', '--preview', '1']), \
             patch.dict(os.environ, {'G2B_CONTRACT_SERVICE_KEY': 'synthetic'}), \
             patch.multiple(monitor, G2B_SERVICE_KEY='delivery-key', TELEGRAM_BOT_TOKEN='synthetic',
                            TELEGRAM_TEST_CHAT_ID='test-only'), \
             patch.object(monitor, 'fetch_delivery_requests', return_value=[ITEM]), \
             patch.object(monitor, 'send_telegram', return_value=True) as telegram:
            monitor.main()
        self.get_mock.assert_not_called()
        telegram.assert_called_once_with(monitor.format_telegram_message(ITEM), chat_id='test-only')

    def test_production_appends_once_per_new_and_changed_notice_only_to_telegram(self):
        items = [ITEM, {**ITEM, 'cntrctDlvrReqChgOrd': '01'}, {**ITEM, 'prdctSno': '2'}]
        firebase = Mock()
        seen = {monitor.get_item_key(items[-1])}
        with patch.dict(sys.modules, {'firebase_admin': firebase}), \
             patch.object(sys, 'argv', ['monitor']), \
             patch.dict(os.environ, {'G2B_CONTRACT_SERVICE_KEY': 'synthetic',
                                     'DISCORD_DELIVERY_WEBHOOK_URL': 'synthetic'}), \
             patch.multiple(monitor, G2B_SERVICE_KEY='delivery-key', FIREBASE_SERVICE_ACCOUNT_JSON='{}',
                            TELEGRAM_BOT_TOKEN='synthetic', TELEGRAM_CHAT_ID='synthetic'), \
             patch.object(monitor, 'fetch_delivery_requests', return_value=items), \
             patch.object(monitor, 'load_seen_ids', side_effect=lambda db: seen.copy()), \
             patch.object(monitor, 'save_seen_ids', side_effect=lambda db, ids: seen.update(ids)) as save, \
             patch.object(monitor, 'send_telegram', return_value=True) as telegram, \
             patch.object(monitor, 'send_discord_delivery') as discord:
            monitor.main()
            calls = self.get_mock.call_count
            monitor.main()
        self.assertEqual(telegram.call_count, 3)  # two order events, then heartbeat
        for call, item in zip(telegram.call_args_list, items[:2]):
            original = monitor.format_telegram_message(item)
            self.assertTrue(call.args[0].startswith(original + '\n설계사: '))
            self.assertTrue(call.args[0].endswith('나라장터 계약번호 R26WORKS01'))
        self.assertNotIn('설계사:', telegram.call_args.args[0])
        self.assertEqual([c.args[1] for c in discord.call_args_list],
                         [monitor._discord_order_content(monitor.format_telegram_message(i)) for i in items[:2]])
        self.assertEqual(firebase.firestore.client.return_value.collection.return_value.add.call_count, 2)
        self.assertEqual(seen, {monitor.get_item_key(i) for i in items})
        save.assert_called_once()
        self.assertEqual(calls, 5)  # design 2 + works 3 windows; cached for the change notice
        self.assertEqual(self.get_mock.call_count, calls)
