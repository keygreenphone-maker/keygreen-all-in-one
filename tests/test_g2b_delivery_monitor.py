"""
scripts/g2b_delivery_monitor.py 회귀/버그 테스트.

실제 텔레그램 봇 토큰이나 실제 채팅 ID는 절대 사용하지 않는다 - 아래의
모든 토큰/chat_id는 합성 값이며, requests.post는 전부 목(mock) 처리해
네트워크 호출이 발생하지 않는다.

실행: python -m unittest discover -s tests -v
"""

import contextlib
import io
import json
import os
import sys
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "scripts"))

import g2b_delivery_monitor as monitor  # noqa: E402


class FakeResponse:
    """requests.Response를 흉내내는 최소 스텁."""

    def __init__(self, status_code, json_body=None, text=None):
        self.status_code = status_code
        self._json_body = json_body
        self.text = text if text is not None else json.dumps(json_body or {})

    def json(self):
        if self._json_body is None:
            raise ValueError("no json body")
        return self._json_body


class SendTelegramTest(unittest.TestCase):
    """텔레그램 발송 + supergroup 전환(migrate_to_chat_id) 대응."""

    def setUp(self):
        self._orig_token = monitor.TELEGRAM_BOT_TOKEN
        self._orig_chat_id = monitor.TELEGRAM_CHAT_ID
        monitor.TELEGRAM_BOT_TOKEN = "synthetic-test-token"
        monitor.TELEGRAM_CHAT_ID = "-100111222333"

    def tearDown(self):
        monitor.TELEGRAM_BOT_TOKEN = self._orig_token
        monitor.TELEGRAM_CHAT_ID = self._orig_chat_id

    def test_success_on_first_try_does_not_retry(self):
        responses = [FakeResponse(200, {"ok": True})]
        with patch("g2b_delivery_monitor.requests.post", side_effect=responses) as mock_post:
            result = monitor.send_telegram("hello")

        self.assertTrue(result)
        self.assertEqual(mock_post.call_count, 1)

    def test_supergroup_migration_retries_once_with_new_chat_id(self):
        """RED였던 케이스: 실제 실패 사례(그룹 -> 슈퍼그룹 전환)를 그대로 재현."""
        migration_response = FakeResponse(
            400,
            {
                "ok": False,
                "error_code": 400,
                "description": "Bad Request: group chat was upgraded to a supergroup chat",
                "parameters": {"migrate_to_chat_id": -1004357899209},
            },
        )
        success_response = FakeResponse(200, {"ok": True})

        with patch(
            "g2b_delivery_monitor.requests.post",
            side_effect=[migration_response, success_response],
        ) as mock_post:
            result = monitor.send_telegram("잔디보호매트 신규 납품요구 테스트")

        self.assertTrue(result, "새 chat_id로 재시도하면 최종적으로 성공 처리되어야 한다")
        self.assertEqual(mock_post.call_count, 2, "정확히 1회만 재시도해야 한다")

        first_call, second_call = mock_post.call_args_list
        self.assertEqual(first_call.kwargs["data"]["chat_id"], "-100111222333")
        self.assertEqual(second_call.kwargs["data"]["chat_id"], "-1004357899209")

        # chat_id 외의 payload/토큰/URL은 그대로여야 한다.
        self.assertEqual(first_call.args[0], second_call.args[0])
        for key in ("text", "parse_mode", "disable_web_page_preview"):
            self.assertEqual(
                first_call.kwargs["data"][key],
                second_call.kwargs["data"][key],
            )

    def test_supergroup_migration_retry_failure_still_fails(self):
        """재시도까지 실패하면 기존 실패 처리(다음 실행 재시도 정책)를 유지해야 한다."""
        migration_response = FakeResponse(
            400,
            {"ok": False, "parameters": {"migrate_to_chat_id": -1004357899209}},
        )
        still_failing_response = FakeResponse(400, {"ok": False, "description": "still bad"})

        with patch(
            "g2b_delivery_monitor.requests.post",
            side_effect=[migration_response, still_failing_response],
        ) as mock_post:
            result = monitor.send_telegram("hello")

        self.assertFalse(result)
        self.assertEqual(mock_post.call_count, 2)

    def test_non_migration_400_does_not_retry(self):
        """migrate_to_chat_id가 없는 다른 400 오류는 기존처럼 재시도 없이 실패해야 한다."""
        bad_request = FakeResponse(400, {"ok": False, "description": "Bad Request: chat not found"})

        with patch("g2b_delivery_monitor.requests.post", side_effect=[bad_request]) as mock_post:
            result = monitor.send_telegram("hello")

        self.assertFalse(result)
        self.assertEqual(mock_post.call_count, 1)

    def test_non_json_error_body_does_not_retry(self):
        """응답 본문이 JSON이 아니면 migrate_to_chat_id를 읽을 수 없으니 재시도하지 않는다."""
        broken = FakeResponse(400, json_body=None, text="<html>502</html>")

        with patch("g2b_delivery_monitor.requests.post", side_effect=[broken]) as mock_post:
            result = monitor.send_telegram("hello")

        self.assertFalse(result)
        self.assertEqual(mock_post.call_count, 1)

    def test_explicit_chat_id_overrides_group_chat_id(self):
        """chat_id를 명시하면 그룹방(TELEGRAM_CHAT_ID)이 아니라 그 값으로 보내야 한다.

        test_telegram=true 경로가 TELEGRAM_TEST_CHAT_ID(운영자 1:1)를 여기로 넘기므로,
        그룹 ID가 섞여 들어가면 테스트 메시지가 그룹방에 새게 된다."""
        with patch(
            "g2b_delivery_monitor.requests.post",
            side_effect=[FakeResponse(200, {"ok": True})],
        ) as mock_post:
            result = monitor.send_telegram("hello", chat_id="999888777")

        self.assertTrue(result)
        self.assertEqual(mock_post.call_args.kwargs["data"]["chat_id"], "999888777")

    def test_no_chat_id_defaults_to_group_chat_id(self):
        """chat_id를 안 넘기면(기존 정상 알림 경로) 여전히 그룹방으로 보내야 한다."""
        with patch(
            "g2b_delivery_monitor.requests.post",
            side_effect=[FakeResponse(200, {"ok": True})],
        ) as mock_post:
            monitor.send_telegram("hello")

        self.assertEqual(mock_post.call_args.kwargs["data"]["chat_id"], "-100111222333")


class MainTestTelegramModeTest(unittest.TestCase):
    """--test-telegram(main())이 TELEGRAM_TEST_CHAT_ID만 쓰고, 없으면 그룹 ID로
    폴백하지 않은 채 안전하게 실패하는지 검증."""

    def setUp(self):
        self._orig_token = monitor.TELEGRAM_BOT_TOKEN
        self._orig_chat_id = monitor.TELEGRAM_CHAT_ID
        self._orig_test_chat_id = monitor.TELEGRAM_TEST_CHAT_ID
        self._orig_argv = sys.argv
        monitor.TELEGRAM_BOT_TOKEN = "synthetic-test-token"
        monitor.TELEGRAM_CHAT_ID = "-100111222333"  # 그룹방 - 테스트 메시지가 절대 가면 안 됨

    def tearDown(self):
        monitor.TELEGRAM_BOT_TOKEN = self._orig_token
        monitor.TELEGRAM_CHAT_ID = self._orig_chat_id
        monitor.TELEGRAM_TEST_CHAT_ID = self._orig_test_chat_id
        sys.argv = self._orig_argv

    def test_missing_test_chat_id_fails_without_fallback_to_group(self):
        """TELEGRAM_TEST_CHAT_ID가 없으면 그룹 ID로 대체 발송하지 않고 즉시 실패해야 한다."""
        monitor.TELEGRAM_TEST_CHAT_ID = ""
        sys.argv = ["g2b_delivery_monitor.py", "--test-telegram"]

        with patch("g2b_delivery_monitor.requests.post") as mock_post:
            with self.assertRaises(SystemExit) as ctx:
                monitor.main()

        self.assertEqual(ctx.exception.code, 1)
        mock_post.assert_not_called()

    def test_test_telegram_sends_only_to_test_chat_id(self):
        """test_telegram=true는 TELEGRAM_TEST_CHAT_ID로만 보내고 그룹 ID는 쓰면 안 된다."""
        monitor.TELEGRAM_TEST_CHAT_ID = "555444333"  # 운영자 1:1 (그룹 ID와 달라야 함)
        sys.argv = ["g2b_delivery_monitor.py", "--test-telegram"]

        with patch(
            "g2b_delivery_monitor.requests.post",
            side_effect=[FakeResponse(200, {"ok": True})],
        ) as mock_post:
            monitor.main()

        mock_post.assert_called_once()
        sent_chat_id = mock_post.call_args.kwargs["data"]["chat_id"]
        self.assertEqual(sent_chat_id, "555444333")
        self.assertNotEqual(sent_chat_id, monitor.TELEGRAM_CHAT_ID)


class MainTestTelegramPreviewCombinationTest(unittest.TestCase):
    """test_telegram=true + preview=N 조합 회귀 테스트.

    실제 최신 N건을 운영자 1:1(TELEGRAM_TEST_CHAT_ID)에게만 보내야 하고,
    그룹(TELEGRAM_CHAT_ID)으로 새면 안 되며, Firestore/seen_ids는 건드리지
    않아야 한다. 외부 API(fetch_delivery_requests)와 텔레그램 전송은 전부 목 처리한다.
    """

    def setUp(self):
        self._orig_token = monitor.TELEGRAM_BOT_TOKEN
        self._orig_chat_id = monitor.TELEGRAM_CHAT_ID
        self._orig_test_chat_id = monitor.TELEGRAM_TEST_CHAT_ID
        self._orig_service_key = monitor.G2B_SERVICE_KEY
        self._orig_argv = sys.argv
        monitor.TELEGRAM_BOT_TOKEN = "synthetic-test-token"
        monitor.TELEGRAM_CHAT_ID = "-100111222333"  # 그룹방 - 여기로 가면 안 됨
        monitor.TELEGRAM_TEST_CHAT_ID = "555444333"  # 운영자 1:1
        monitor.G2B_SERVICE_KEY = "synthetic-service-key"

    def tearDown(self):
        monitor.TELEGRAM_BOT_TOKEN = self._orig_token
        monitor.TELEGRAM_CHAT_ID = self._orig_chat_id
        monitor.TELEGRAM_TEST_CHAT_ID = self._orig_test_chat_id
        monitor.G2B_SERVICE_KEY = self._orig_service_key
        sys.argv = self._orig_argv

    @staticmethod
    def _item(no, date, pid="23260735"):
        return {
            "cntrctDlvrReqNo": no,
            "cntrctDlvrReqChgOrd": "00",
            "prdctIdntNo": pid,
            "prdctSno": "1",
            "cntrctDlvrReqDate": date,
            "prdctIdntNoNm": "잔디보호매트",
            "corpNm": "키그린(주)",
        }

    def test_sends_latest_n_real_items_to_test_chat_id_only(self):
        items = [
            self._item("20240001", "20240101"),
            self._item("20240002", "20240301"),
            self._item("20240003", "20240201"),
        ]
        sys.argv = ["g2b_delivery_monitor.py", "--test-telegram", "--preview", "2"]

        with patch("g2b_delivery_monitor.fetch_delivery_requests", return_value=items) as mock_fetch, \
             patch(
                 "g2b_delivery_monitor.requests.post",
                 side_effect=[FakeResponse(200, {"ok": True}), FakeResponse(200, {"ok": True})],
             ) as mock_post:
            monitor.main()

        mock_fetch.assert_called_once()
        self.assertEqual(mock_post.call_count, 2)

        chat_ids = {call.kwargs["data"]["chat_id"] for call in mock_post.call_args_list}
        self.assertEqual(chat_ids, {"555444333"})
        self.assertNotIn("-100111222333", chat_ids)

        # 최신순(20240301, 20240201)이 선택되어야 한다 - 가장 오래된 20240101은 제외.
        sent_texts = [call.kwargs["data"]["text"] for call in mock_post.call_args_list]
        self.assertTrue(any("20240002" in t for t in sent_texts))
        self.assertTrue(any("20240003" in t for t in sent_texts))
        self.assertFalse(any("20240001" in t for t in sent_texts))

    def test_does_not_touch_firestore_or_seen_state(self):
        items = [self._item("20240001", "20240101")]
        sys.argv = ["g2b_delivery_monitor.py", "--test-telegram", "--preview", "1"]

        with patch("g2b_delivery_monitor.fetch_delivery_requests", return_value=items), \
             patch("g2b_delivery_monitor.requests.post", side_effect=[FakeResponse(200, {"ok": True})]), \
             patch("g2b_delivery_monitor.load_seen_ids") as mock_load_seen, \
             patch("g2b_delivery_monitor.save_seen_ids") as mock_save_seen:
            monitor.main()

        mock_load_seen.assert_not_called()
        mock_save_seen.assert_not_called()

    def test_missing_test_chat_id_fails_without_fallback_even_with_preview(self):
        """TELEGRAM_TEST_CHAT_ID가 없으면 preview가 있어도 그룹으로 대체하지 않고 즉시 실패해야 한다."""
        monitor.TELEGRAM_TEST_CHAT_ID = ""
        sys.argv = ["g2b_delivery_monitor.py", "--test-telegram", "--preview", "3"]

        with patch("g2b_delivery_monitor.fetch_delivery_requests") as mock_fetch, \
             patch("g2b_delivery_monitor.requests.post") as mock_post:
            with self.assertRaises(SystemExit) as ctx:
                monitor.main()

        self.assertEqual(ctx.exception.code, 1)
        mock_fetch.assert_not_called()
        mock_post.assert_not_called()

    def test_test_telegram_true_without_preview_still_sends_single_fixed_message(self):
        """test_telegram=true 단독(preview 미지정)이면 기존 고정 문구 1건 동작을 유지해야 한다."""
        sys.argv = ["g2b_delivery_monitor.py", "--test-telegram"]

        with patch("g2b_delivery_monitor.fetch_delivery_requests") as mock_fetch, \
             patch(
                 "g2b_delivery_monitor.requests.post",
                 side_effect=[FakeResponse(200, {"ok": True})],
             ) as mock_post:
            monitor.main()

        mock_fetch.assert_not_called()
        mock_post.assert_called_once()
        self.assertEqual(mock_post.call_args.kwargs["data"]["chat_id"], "555444333")

    def test_preview_only_without_test_telegram_still_goes_to_group_chat_id(self):
        """test_telegram=false + preview=N(기존 운영 재발송 경로)은 그룹(TELEGRAM_CHAT_ID)으로 가야 한다."""
        items = [self._item("20240001", "20240101")]
        sys.argv = ["g2b_delivery_monitor.py", "--preview", "1"]

        with patch("g2b_delivery_monitor.fetch_delivery_requests", return_value=items), \
             patch(
                 "g2b_delivery_monitor.requests.post",
                 side_effect=[FakeResponse(200, {"ok": True})],
             ) as mock_post:
            monitor.main()

        self.assertEqual(mock_post.call_args.kwargs["data"]["chat_id"], "-100111222333")


class DedupAndFormattingRegressionTest(unittest.TestCase):
    """텔레그램 수정과 무관한 기존 기능(중복 방지 키, 메시지 포맷)이 안 깨졌는지 확인."""

    def test_get_item_key_includes_all_dedup_fields(self):
        item = {
            "cntrctDlvrReqNo": "20240001",
            "cntrctDlvrReqChgOrd": "00",
            "prdctIdntNo": "23260735",
            "prdctSno": "1",
        }
        self.assertEqual(monitor.get_item_key(item), "20240001-00-23260735-1")

    def test_get_item_key_distinguishes_product_lines_within_same_request(self):
        base = {"cntrctDlvrReqNo": "20240001", "cntrctDlvrReqChgOrd": "00", "prdctIdntNo": "23260735"}
        key1 = monitor.get_item_key({**base, "prdctSno": "1"})
        key2 = monitor.get_item_key({**base, "prdctSno": "2"})
        self.assertNotEqual(key1, key2)

    def test_format_telegram_message_new_item_smoke(self):
        item = {
            "prdctIdntNoNm": "잔디보호매트",
            "dminsttNm": "테스트기관",
            "dminsttRgnNm": "서울",
            "corpNm": "키그린(주)",
            "prdctUnit": "EA",
            "cntrctDlvrReqNm": "테스트 계약",
            "cntrctDlvrReqNo": "20240001",
            "cntrctDlvrReqChgOrd": "00",
            "prdctQty": "10",
            "prdctAmt": "1000000",
            "cntrctDlvrReqDate": "20240101",
        }
        msg = monitor.format_telegram_message(item)
        self.assertIn("잔디보호매트 신규 납품요구", msg)
        self.assertIn("납품요구번호: 20240001", msg)
        self.assertNotIn("[경쟁사]", msg)

    def test_format_telegram_message_competitor_tag(self):
        item = {
            "prdctIdntNoNm": "잔디보호매트",
            "corpNm": "타사(주)",
            "cntrctDlvrReqNo": "20240002",
            "cntrctDlvrReqChgOrd": "00",
        }
        msg = monitor.format_telegram_message(item)
        self.assertIn("[경쟁사]", msg)


class DiscordDeliveryTest(unittest.TestCase):
    url = "https://discord.com/api/webhooks/123456789012345678/synthetic-token"
    channel = "1582318764941115443"

    def setUp(self):
        env = patch.dict(os.environ, {"DISCORD_DELIVERY_WEBHOOK_URL": self.url}, clear=True)
        env.start()
        self.addCleanup(env.stop)
        output = contextlib.redirect_stdout(io.StringIO())
        self.output = output.__enter__()
        self.addCleanup(output.__exit__, None, None, None)
        transport = patch.object(monitor.requests.sessions.Session, "request")
        self.request = transport.start()
        self.addCleanup(transport.stop)

    def responses(self, *post_responses):
        self.request.side_effect = [FakeResponse(200, {"channel_id": self.channel}), *post_responses]

    def run_main(self, *args):
        with patch.object(sys, "argv", ["monitor", *args]):
            monitor.main()

    def test_manual_discord_takes_precedence_and_sends_one_synthetic_message(self):
        self.responses(FakeResponse(200, {"id": "123456789012345679", "channel_id": self.channel}))
        with patch.object(monitor, "send_telegram") as tg, \
             patch.object(monitor, "fetch_delivery_requests") as fetch, \
             patch.dict(sys.modules, {"firebase_admin": None}):
            self.run_main("--test-discord", "--test-telegram", "--preview", "1")
        tg.assert_not_called()
        fetch.assert_not_called()
        get, post = self.request.call_args_list
        self.assertEqual((get.args[:2], post.args[:2]), (("GET", self.url), ("POST", self.url)))
        self.assertFalse(get.kwargs["allow_redirects"])
        self.assertFalse(post.kwargs["allow_redirects"])
        self.assertEqual(post.kwargs["params"], {"wait": "true"})
        self.assertEqual(post.kwargs["json"]["allowed_mentions"], {"parse": []})
        self.assertIn("합성", post.kwargs["json"]["content"])

    def test_invalid_webhook_never_uses_network(self):
        for url in ("", self.url + "?thread_id=123", self.url + "#", self.url + "\n",
                    self.url.replace("https:", "http:"), self.url.replace("discord.com", "discord.com.evil"),
                    self.url.replace("discord.com", "someone@discord.com"),
                    self.url.replace("discord.com", "discord.com:443"), self.url + "/messages"):
            with self.subTest(url=url), patch.dict(os.environ, {"DISCORD_DELIVERY_WEBHOOK_URL": url}):
                with self.assertRaises(SystemExit) as error:
                    self.run_main("--test-discord")
                self.assertEqual(error.exception.code, 1)
        self.request.assert_not_called()

    def test_preflight_mismatch_or_redirect_never_posts(self):
        for response in (FakeResponse(200, {"channel_id": "111"}), FakeResponse(307), FakeResponse(200, [])):
            self.request.reset_mock(side_effect=True)
            self.request.return_value = response
            with self.assertRaises(SystemExit):
                self.run_main("--test-discord")
            self.request.assert_called_once()
            self.assertEqual(self.request.call_args.args[0], "GET")

    def test_bad_confirmation_or_transport_failure_is_not_retried_or_logged(self):
        for response in (FakeResponse(200, {"id": "not-an-id", "channel_id": self.channel}),
                         FakeResponse(200, {"id": "123456789012345679", "channel_id": "111"}),
                         FakeResponse(204), FakeResponse(307), FakeResponse(429, text="sensitive-body"),
                         monitor.requests.Timeout(self.url + " sensitive-body")):
            self.request.reset_mock(side_effect=True)
            self.responses(response)
            with self.assertRaises(SystemExit):
                self.run_main("--test-discord")
            self.assertEqual(self.request.call_count, 2)
        self.assertNotIn(self.url, self.output.getvalue())
        self.assertNotIn("sensitive-body", self.output.getvalue())

    def test_new_item_only_and_discord_failure_does_not_repeat_telegram(self):
        seen_item, new_item = [
            MainTestTelegramPreviewCombinationTest._item(no, "20240101")
            for no in ("SYNTHETIC-SEEN", "SYNTHETIC-NEW")
        ]
        seen = {monitor.get_item_key(seen_item)}
        firebase = Mock()
        db = firebase.firestore.client.return_value
        self.responses(monitor.requests.Timeout("sensitive-body"))
        with patch.dict(sys.modules, {"firebase_admin": firebase}), \
             patch.multiple(monitor, G2B_SERVICE_KEY="fake", FIREBASE_SERVICE_ACCOUNT_JSON="{}",
                            TELEGRAM_BOT_TOKEN="fake", TELEGRAM_CHAT_ID="fake"), \
             patch.object(monitor, "fetch_delivery_requests", return_value=[seen_item, new_item]), \
             patch.object(monitor, "load_seen_ids", side_effect=lambda db: seen.copy()), \
             patch.object(monitor, "save_seen_ids", side_effect=lambda db, ids: seen.update(ids)) as save, \
             patch.object(monitor, "send_telegram", return_value=True) as tg:
            self.run_main()
            self.run_main()
        db.collection.return_value.add.assert_called_once()
        save.assert_called_once()
        self.assertEqual(tg.call_count, 2)  # 신규 1회 + 다음 실행 heartbeat
        self.assertIn("SYNTHETIC-NEW", tg.call_args_list[0].args[0])
        self.assertIn("신규 없음", tg.call_args_list[1].args[0])
        self.assertEqual(self.request.call_count, 2)
        content = self.request.call_args.kwargs["json"]["content"]
        self.assertIn("SYNTHETIC-NEW", content)
        self.assertNotIn("SYNTHETIC-SEEN", content)

    def test_telegram_failure_or_opt_out_does_not_contact_discord(self):
        item = MainTestTelegramPreviewCombinationTest._item("SYNTHETIC", "20240101")
        with patch.dict(sys.modules, {"firebase_admin": Mock()}), \
             patch.multiple(monitor, G2B_SERVICE_KEY="fake", FIREBASE_SERVICE_ACCOUNT_JSON="{}",
                            TELEGRAM_BOT_TOKEN="fake", TELEGRAM_CHAT_ID="fake"), \
             patch.object(monitor, "fetch_delivery_requests", return_value=[item]), \
             patch.object(monitor, "load_seen_ids", side_effect=lambda db: set()), \
             patch.object(monitor, "save_seen_ids"), \
             patch.object(monitor, "send_telegram", side_effect=[False, True]):
            with self.assertRaises(SystemExit):
                self.run_main()
            del os.environ["DISCORD_DELIVERY_WEBHOOK_URL"]
            self.run_main()
        self.request.assert_not_called()


if __name__ == "__main__":
    unittest.main()
