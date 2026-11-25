import json
import unittest
from unittest.mock import patch
from uuid import UUID

from bridge import (
    BridgeError,
    BridgeMetrics,
    HubHTTPError,
    LocalBridge,
    request_json,
    sign_request,
    signing_message,
    validate_hub_url,
    validate_worker_url,
)


class FakeKeyring:
    def __init__(self):
        self.values = {}

    def get_password(self, service, username):
        return self.values.get((service, username))

    def set_password(self, service, username, value):
        self.values[(service, username)] = value


class BridgeMetricsTests(unittest.TestCase):
    def _bridge(self):
        bridge = LocalBridge.__new__(LocalBridge)
        bridge.metrics = BridgeMetrics()
        return bridge

    def test_idle_poll_updates_only_aggregate_counters(self):
        bridge = self._bridge()
        bridge.pull_one = lambda: None

        self.assertFalse(bridge.run_once())

        self.assertEqual(
            bridge.metrics_snapshot(),
            {
                "poll_attempts": 1,
                "idle_polls": 1,
                "jobs_completed": 0,
                "handler_failures": 0,
                "transport_failures": 0,
                "shutdowns": 0,
            },
        )

    def test_successful_job_counts_completion_without_retaining_job_data(self):
        bridge = self._bridge()
        bridge.pull_one = lambda: {
            "job_id": "private-job-id",
            "telegram_user_id": 123456789,
            "payload": {"message": "private message"},
        }
        bridge.process_job = lambda _job: "private reply"
        completed = []
        bridge.complete = lambda job, reply: completed.append((job["job_id"], reply))

        self.assertTrue(bridge.run_once())

        self.assertEqual(completed, [("private-job-id", "private reply")])
        self.assertEqual(
            bridge.metrics_snapshot(),
            {
                "poll_attempts": 1,
                "idle_polls": 0,
                "jobs_completed": 1,
                "handler_failures": 0,
                "transport_failures": 0,
                "shutdowns": 0,
            },
        )
        self.assertEqual(set(bridge.metrics_snapshot()), {
            "poll_attempts",
            "idle_polls",
            "jobs_completed",
            "handler_failures",
            "transport_failures",
            "shutdowns",
        })

    def test_transport_and_unexpected_handler_failures_are_counted_and_propagated(self):
        bridge = self._bridge()
        bridge.pull_one = lambda: (_ for _ in ()).throw(BridgeError("private endpoint detail"))

        with self.assertRaisesRegex(BridgeError, "private endpoint detail"):
            bridge.run_once()

        self.assertEqual(bridge.metrics_snapshot()["transport_failures"], 1)
        self.assertEqual(bridge.metrics_snapshot()["jobs_completed"], 0)

        bridge = self._bridge()
        bridge.pull_one = lambda: {"job_id": "private-job"}
        bridge.process_job = lambda _job: (_ for _ in ()).throw(RuntimeError("private handler detail"))

        with self.assertRaisesRegex(RuntimeError, "private handler detail"):
            bridge.run_once()

        self.assertEqual(bridge.metrics_snapshot()["handler_failures"], 1)
        self.assertEqual(bridge.metrics_snapshot()["transport_failures"], 0)
        self.assertEqual(bridge.metrics_snapshot()["jobs_completed"], 0)

    def test_metrics_log_is_allowlisted_and_never_contains_job_or_message_data(self):
        bridge = self._bridge()
        bridge.metrics.poll_attempts = 4
        bridge.metrics.idle_polls = 2
        bridge.metrics.jobs_completed = 1
        bridge.metrics.handler_failures = 3
        bridge.metrics.transport_failures = 2
        bridge.metrics.shutdowns = 0

        with patch("bridge.LOGGER.info") as info:
            bridge._log_metrics(force=True)

        args, kwargs = info.call_args
        message = args[0]
        self.assertIn("bridge_metrics", message)
        self.assertEqual(
            kwargs["extra"],
            {
                "event": "bridge_metrics",
                "poll_attempts": 4,
                "idle_polls": 2,
                "jobs_completed": 1,
                "handler_failures": 3,
                "transport_failures": 2,
                "shutdowns": 0,
            },
        )
        rendered = message % args[1:]
        self.assertNotIn("private-job-id", rendered)
        self.assertNotIn("private message", rendered)
        self.assertNotIn("123456789", rendered)


class UrlPolicyTests(unittest.TestCase):
    def test_accepts_worker_https_origin(self):
        self.assertEqual(
            validate_worker_url("https://mr-siavash-el-ir-bot.mrsiavashirbot.workers.dev"),
            "https://mr-siavash-el-ir-bot.mrsiavashirbot.workers.dev",
        )

    def test_rejects_non_https_or_path_worker_url(self):
        for value in (
            "http://mr-siavash-el-ir-bot.mrsiavashirbot.workers.dev",
            "https://worker.example",
            "https://mr-siavash-el-ir-bot.mrsiavashirbot.workers.dev/api",
            "https://user:pass@worker.example",
            "https://worker.example/?token=x",
        ):
            with self.subTest(value=value), self.assertRaises(BridgeError):
                validate_worker_url(value)

    def test_accepts_only_loopback_hub(self):
        self.assertEqual(validate_hub_url("http://127.0.0.1:8000"), "http://127.0.0.1:8000")

    def test_rejects_remote_hub_addresses(self):
        for value in (
            "https://hub.example.com",
            "http://localhost:8000",
            "http://192.168.1.20:8000",
            "http://0.0.0.0:8000",
            "http://127.0.0.1:8080",
            "http://127.0.0.1:8000/private",
            "http://user:pass@127.0.0.1:8000",
        ):
            with self.subTest(value=value), self.assertRaises(BridgeError):
                validate_hub_url(value)


class RequestSigningTests(unittest.TestCase):
    def test_signing_message_binds_timestamp_nonce_method_path_and_body(self):
        body = b'{"job":1}'
        message = signing_message("1794400000", "nonce-value", "POST", "/bridge/pull", body)
        self.assertIn(b"1794400000\nnonce-value\nPOST\n/bridge/pull\n", message)
        self.assertTrue(message.endswith(__import__("hashlib").sha256(body).hexdigest().encode()))

    def test_signature_changes_when_path_or_body_changes(self):
        secret = "test-secret-that-is-longer-than-thirty-two-characters"
        first = sign_request(secret, "1794400000", "nonce-value", "POST", "/bridge/pull", b"{}")
        changed_path = sign_request(secret, "1794400000", "nonce-value", "POST", "/bridge/complete", b"{}")
        changed_body = sign_request(secret, "1794400000", "nonce-value", "POST", "/bridge/pull", b'{"x":1}')
        self.assertNotEqual(first, changed_path)
        self.assertNotEqual(first, changed_body)


class OwnerBoundaryTests(unittest.TestCase):
    def test_bridge_rejects_job_for_another_telegram_identity(self):
        bridge = LocalBridge.__new__(LocalBridge)
        bridge.config = type("Config", (), {"telegram_owner_id": 123456789})()
        reply = bridge.process_job({
            "telegram_user_id": 999999999,
            "chat_id": 999999999,
            "payload": {"command": "status"},
        })
        self.assertIn("عدم تطابق", reply)


class BridgeCompletionReplyTests(unittest.TestCase):
    def _bridge(self, calls):
        bridge = LocalBridge.__new__(LocalBridge)
        bridge._signed_worker_post = lambda path, payload: calls.append((path, payload))
        return bridge

    def test_completion_caps_reply_at_worker_utf16_limit_without_splitting_emoji(self):
        calls = []
        bridge = self._bridge(calls)
        job = {"job_id": "job-1", "lease_token": "a" * 64}

        bridge.complete(job, "😀" * 2000 + "tail")

        self.assertEqual(len(calls), 1)
        path, payload = calls[0]
        self.assertEqual(path, "/bridge/complete")
        self.assertEqual(payload["job_id"], "job-1")
        self.assertEqual(payload["lease_token"], "a" * 64)
        self.assertEqual(payload["reply"], "😀" * 1950)
        self.assertEqual(len(payload["reply"].encode("utf-16-le")) // 2, 3900)

    def test_completion_keeps_boundary_codepoint_whole(self):
        calls = []
        bridge = self._bridge(calls)

        bridge.complete(
            {"job_id": "job-2", "lease_token": "b" * 64},
            "x" * 3899 + "😀",
        )

        self.assertEqual(calls[0][1]["reply"], "x" * 3899)
        self.assertEqual(len(calls[0][1]["reply"].encode("utf-16-le")) // 2, 3899)

    def test_completion_rejects_empty_or_invalid_unicode_without_network_call(self):
        for reply in ("   ", "\ud800"):
            calls = []
            bridge = self._bridge(calls)
            with self.subTest(reply=repr(reply)), self.assertRaises(BridgeError):
                bridge.complete(
                    {"job_id": "job-3", "lease_token": "c" * 64},
                    reply,
                )
            self.assertEqual(calls, [])


class CredentialStoreTests(unittest.TestCase):
    def test_hub_credentials_are_written_to_keyring_and_read_back(self):
        keyring = FakeKeyring()
        bridge = LocalBridge.__new__(LocalBridge)
        bridge.config = type("Config", (), {
            "client_id": "3a1c9d72-6f84-4b35-9e21-7d0c8a6f4b52",
            "telegram_owner_id": 123456789,
        })()
        bridge.keyring = keyring
        session = {
            "access_token": "access-secret",
            "refresh_token": "refresh-secret",
            "access_expires_at": 1794400900,
            "scopes": ["status:read"],
            "untrusted_extra": "must-not-be-stored",
        }
        bridge._save_hub_session(session)
        loaded = bridge._load_hub_session()
        self.assertEqual(loaded["access_token"], "access-secret")
        self.assertEqual(loaded["refresh_token"], "refresh-secret")
        stored = next(iter(keyring.values.values()))
        self.assertNotIn("untrusted_extra", stored)
        self.assertEqual(json.loads(stored)["scopes"], ["status:read"])


class TaskSubmissionTests(unittest.TestCase):
    def _bridge(self, scopes):
        bridge = LocalBridge.__new__(LocalBridge)
        bridge.config = type("Config", (), {"telegram_owner_id": 123456789})()
        bridge._session = lambda correlation_id=None: {"access_token": "access-secret", "scopes": scopes}
        return bridge

    def _job(self, **overrides):
        payload = {
            "command": "task",
            "task_type": "analysis.summarize",
            "description": "Summarize the project status",
            "idempotency_key": "telegram-update-12345",
        }
        payload.update(overrides)
        return {
            "job_id": "c9d78b6a-18c8-4e76-a8b1-49f09a9ec1e2",
            "telegram_user_id": 123456789,
            "chat_id": 123456789,
            "payload": payload,
        }

    def test_task_submission_uses_hub_policy_endpoint_and_idempotency(self):
        bridge = self._bridge(["status:read", "tasks:create"])
        calls = []

        def hub_request(
            path, method="GET", payload=None, access_token=None, extra_headers=None, request_id=None, correlation_id=None
        ):
            calls.append((path, method, payload, access_token, extra_headers, {"correlation_id": correlation_id}))
            return {
                "task_id": "c9d78b6a-18c8-4e76-a8b1-49f09a9ec1e2",
                "status": "waiting_approval",
                "risk_class": "high",
            }

        bridge._hub_request = hub_request
        reply = bridge.process_job(self._job())
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0][0], "/integrations/telegram/tasks")
        self.assertEqual(calls[0][1], "POST")
        self.assertEqual(calls[0][2], {
            "task_type": "analysis.summarize",
            "description": "Summarize the project status",
        })
        self.assertEqual(calls[0][3], "access-secret")
        self.assertEqual(calls[0][4], {"Idempotency-Key": "telegram-update-12345"})
        self.assertEqual(
            calls[0][5]["correlation_id"],
            "c9d78b6a-18c8-4e76-a8b1-49f09a9ec1e2",
        )
        self.assertIn("تأیید مالک", reply)
        self.assertNotIn("access-secret", reply)

    def test_task_submission_requires_explicit_scope(self):
        bridge = self._bridge(["status:read"])
        calls = []
        bridge._hub_request = lambda *args, **kwargs: calls.append((args, kwargs))
        reply = bridge.process_job(self._job())
        self.assertIn("tasks:create", reply)
        self.assertEqual(calls, [])

    def test_task_submission_rejects_invalid_payload_before_hub_request(self):
        bridge = self._bridge(["tasks:create"])
        calls = []
        bridge._hub_request = lambda *args, **kwargs: calls.append((args, kwargs))
        reply = bridge.process_job(self._job(idempotency_key="short"))
        self.assertIn("شناسه یکتای درخواست", reply)
        self.assertEqual(calls, [])


class TaskResultTests(unittest.TestCase):
    def _bridge(self, scopes):
        bridge = LocalBridge.__new__(LocalBridge)
        bridge.config = type("Config", (), {"telegram_owner_id": 123456789})()
        bridge._session = lambda correlation_id=None: {"access_token": "access-secret", "scopes": scopes}
        return bridge

    def _job(self, task_id):
        return {
            "job_id": "c9d78b6a-18c8-4e76-a8b1-49f09a9ec1e2",
            "telegram_user_id": 123456789,
            "chat_id": 123456789,
            "payload": {"command": "task_result", "task_id": task_id},
        }

    def test_task_result_requires_scope_and_reads_only_the_owned_result_endpoint(self):
        task_id = "c9d78b6a-18c8-4e76-a8b1-49f09a9ec1e2"
        bridge = self._bridge(["tasks:result"])
        calls = []

        def hub_request(
            path, method="GET", payload=None, access_token=None, extra_headers=None, request_id=None, correlation_id=None
        ):
            calls.append((path, method, access_token))
            return {"result": {"message": "completed"}, "error_code": None, "attempt_count": 1}

        bridge._hub_request = hub_request
        reply = bridge.process_job(self._job(task_id))
        self.assertEqual(calls, [(
            f"/integrations/telegram/tasks/{task_id}/result", "GET", "access-secret"
        )])
        self.assertIn("completed", reply)
        self.assertNotIn("access-secret", reply)

    def test_task_result_denies_missing_scope_and_invalid_ids(self):
        task_id = "c9d78b6a-18c8-4e76-a8b1-49f09a9ec1e2"
        denied_bridge = self._bridge(["status:read"])
        calls = []
        denied_bridge._hub_request = lambda *args, **kwargs: calls.append((args, kwargs))
        denied = denied_bridge.process_job(self._job(task_id))

        scoped_bridge = self._bridge(["tasks:result"])
        scoped_bridge._hub_request = lambda *args, **kwargs: calls.append((args, kwargs))
        invalid = scoped_bridge.process_job(self._job("../../private"))

        self.assertIn("tasks:result", denied)
        self.assertIn("شناسه کار معتبر نیست", invalid)
        self.assertEqual(calls, [])



class HubRequestCorrelationTests(unittest.TestCase):
    def test_hub_request_sends_a_fresh_canonical_uuid_request_id(self):
        bridge = LocalBridge.__new__(LocalBridge)
        bridge.config = type("Config", (), {
            "hub_base_url": "http://127.0.0.1:8000",
            "telegram_owner_id": 123456789,
        })()
        calls = []

        def capture(url, method, body, headers, **kwargs):
            calls.append((url, method, body, headers, kwargs))
            return {"ok": True}

        with patch("bridge.request_json", side_effect=capture):
            first = bridge._hub_request(
                "/integrations/telegram/tasks/c9d78b6a-18c8-4e76-a8b1-49f09a9ec1e2/result",
                extra_headers={"X-Request-ID": "caller-controlled"},
            )
            second = bridge._hub_request("/integrations/telegram/status")

        self.assertEqual(first, {"ok": True})
        self.assertEqual(second, {"ok": True})
        self.assertEqual(len(calls), 2)
        first_id = calls[0][3]["X-Request-ID"]
        second_id = calls[1][3]["X-Request-ID"]
        self.assertEqual(str(UUID(first_id)), first_id)
        self.assertNotEqual(first_id, "caller-controlled")
        self.assertEqual(str(UUID(second_id)), second_id)
        self.assertNotEqual(first_id, second_id)
        self.assertEqual(
            calls[0][0],
            "http://127.0.0.1:8000/integrations/telegram/tasks/"
            "c9d78b6a-18c8-4e76-a8b1-49f09a9ec1e2/result",
        )
        self.assertEqual(calls[0][1], "GET")
        self.assertEqual(calls[0][4]["request_id"], first_id)
        self.assertEqual(
            calls[0][4]["route_template"],
            "/integrations/telegram/tasks/{task_id}/result",
        )


class HubRequestLoggingTests(unittest.TestCase):
    def test_request_log_uses_safe_route_template_and_outcome_fields(self):
        class FakeResponse:
            status = 201

            def __enter__(self):
                return self

            def __exit__(self, *_args):
                return False

            def read(self, _limit):
                return b'{"accepted":true}'

        class FakeOpener:
            def open(self, _request, timeout):
                self.timeout = timeout
                return FakeResponse()

        request_id = "c9d78b6a-18c8-4e76-a8b1-49f09a9ec1e2"
        opener = FakeOpener()
        with patch("bridge.build_opener", return_value=opener), self.assertLogs(
            "mr_siavash_bridge", level="INFO"
        ) as captured:
            result = request_json(
                "http://127.0.0.1:8000/integrations/telegram/tasks/"
                "c9d78b6a-18c8-4e76-a8b1-49f09a9ec1e2/result",
                "GET",
                headers={"X-Request-ID": request_id},
                request_id=request_id,
                route_template="/integrations/telegram/tasks/{task_id}/result",
            )

        self.assertEqual(result, {"accepted": True})
        self.assertIn(f"request_id={request_id}", captured.output[0])
        self.assertIn("method=GET", captured.output[0])
        self.assertIn("status_code=201", captured.output[0])
        self.assertIn("outcome=success", captured.output[0])
        self.assertIn(
            "route_template=/integrations/telegram/tasks/{task_id}/result",
            captured.output[0],
        )
        self.assertNotIn(
            "c9d78b6a-18c8-4e76-a8b1-49f09a9ec1e2/result",
            captured.output[0],
        )


class HubUnauthorizedRecoveryTests(unittest.TestCase):
    def _bridge(self):
        bridge = LocalBridge.__new__(LocalBridge)
        bridge.config = type("Config", (), {
            "client_id": "3a1c9d72-6f84-4b35-9e21-7d0c8a6f4b52",
            "telegram_owner_id": 123456789,
        })()
        bridge.keyring = FakeKeyring()
        return bridge

    def test_401_refresh_retries_once_with_original_request_id(self):
        bridge = self._bridge()
        session = {
            "access_token": "expired-access",
            "refresh_token": "refresh-secret",
            "access_expires_at": 1794400900,
            "scopes": ["tasks:create"],
        }
        calls = []

        def hub_request(
            path, method="GET", payload=None, access_token=None,
            extra_headers=None, request_id=None, correlation_id=None,
        ):
            calls.append((path, method, access_token, request_id, extra_headers))
            if path == "/integrations/telegram/refresh":
                return {
                    "access_token": "renewed-access",
                    "expires_in": 900,
                    "scopes": ["tasks:create"],
                }
            if access_token == "expired-access":
                raise HubHTTPError(401)
            return {"accepted": True}

        bridge._hub_request = hub_request
        result = bridge._hub_authenticated_request(
            "/integrations/telegram/tasks",
            session,
            "POST",
            {"task_type": "analysis.summarize", "description": "safe"},
            {"Idempotency-Key": "telegram-update-12345"},
        )

        self.assertEqual(result, {"accepted": True})
        self.assertEqual(len(calls), 3)
        original_id = calls[0][3]
        refresh_id = calls[1][3]
        retry_id = calls[2][3]
        self.assertEqual(original_id, retry_id)
        self.assertNotEqual(original_id, refresh_id)
        self.assertEqual(calls[0][2], "expired-access")
        self.assertEqual(calls[1][0], "/integrations/telegram/refresh")
        self.assertIsNone(calls[1][2])
        self.assertEqual(calls[2][2], "renewed-access")
        self.assertEqual(calls[0][4], {"Idempotency-Key": "telegram-update-12345"})
        self.assertEqual(calls[2][4], {"Idempotency-Key": "telegram-update-12345"})
        self.assertEqual(session["access_token"], "renewed-access")

    def test_second_401_is_not_retried_again(self):
        bridge = self._bridge()
        session = {
            "access_token": "expired-access",
            "refresh_token": "refresh-secret",
            "access_expires_at": 1794400900,
            "scopes": ["tasks:read"],
        }
        calls = []

        def hub_request(path, method="GET", payload=None, access_token=None,
                        extra_headers=None, request_id=None):
            calls.append((path, request_id))
            if path == "/integrations/telegram/refresh":
                return {"access_token": "renewed-access", "expires_in": 900}
            raise HubHTTPError(401)

        bridge._hub_request = hub_request
        with self.assertRaises(HubHTTPError):
            bridge._hub_authenticated_request("/integrations/telegram/status", session)

        self.assertEqual(len(calls), 3)
        self.assertEqual(calls[0][1], calls[2][1])
        self.assertNotEqual(calls[0][1], calls[1][1])


if __name__ == "__main__":
    unittest.main()


class BridgeJobCorrelationPropagationTests(unittest.TestCase):
    def test_only_canonical_worker_job_uuid_is_accepted_as_correlation_id(self):
        from bridge import canonical_bridge_correlation_id

        canonical = "c9d78b6a-18c8-4e76-a8b1-49f09a9ec1e2"
        self.assertEqual(canonical_bridge_correlation_id(canonical), canonical)
        self.assertIsNone(canonical_bridge_correlation_id(canonical.upper()))
        self.assertIsNone(canonical_bridge_correlation_id("not-a-uuid"))
        self.assertIsNone(
            canonical_bridge_correlation_id("00000000-0000-0000-0000-000000000000")
        )

    def test_job_correlation_is_propagated_to_hub_for_task_operations(self):
        bridge = TaskSubmissionTests()._bridge(["status:read", "tasks:create"])
        calls = []

        def hub_request(
            path, method="GET", payload=None, access_token=None,
            extra_headers=None, request_id=None, correlation_id=None,
        ):
            calls.append((path, request_id, correlation_id))
            return {
                "task_id": "c9d78b6a-18c8-4e76-a8b1-49f09a9ec1e2",
                "status": "queued",
            }

        bridge._hub_request = hub_request
        bridge.process_job(TaskSubmissionTests()._job())
        self.assertEqual(len(calls), 1)
        self.assertEqual(
            calls[0][2], "c9d78b6a-18c8-4e76-a8b1-49f09a9ec1e2"
        )

    def test_authenticated_401_refresh_reuses_same_job_correlation(self):
        bridge = LocalBridge.__new__(LocalBridge)
        bridge.config = type("Config", (), {"telegram_owner_id": 123456789})()
        bridge._refresh_session = lambda session, correlation_id=None: session.update(
            access_token="new-access"
        )
        calls = []

        def hub_request(
            path, method="GET", payload=None, access_token=None,
            extra_headers=None, request_id=None, correlation_id=None,
        ):
            calls.append((path, access_token, request_id, correlation_id))
            if len(calls) == 1:
                raise HubHTTPError(401)
            return {"ok": True}

        bridge._hub_request = hub_request
        correlation_id = "c9d78b6a-18c8-4e76-a8b1-49f09a9ec1e2"
        bridge._hub_authenticated_request(
            "/integrations/telegram/status",
            {"access_token": "expired-access", "refresh_token": "refresh-secret"},
            correlation_id=correlation_id,
        )
        self.assertEqual(len(calls), 2)
        self.assertEqual(calls[0][2], calls[1][2])
        self.assertEqual(calls[0][3], correlation_id)
        self.assertEqual(calls[1][3], correlation_id)

    def test_reserved_auth_and_trace_headers_cannot_be_overridden(self):
        bridge = LocalBridge.__new__(LocalBridge)
        bridge.config = type("Config", (), {
            "hub_base_url": "http://127.0.0.1:8000",
            "telegram_owner_id": 123456789,
        })()
        calls = []

        def capture(url, method, body, headers, **kwargs):
            calls.append(headers)
            return {"ok": True}

        correlation_id = "c9d78b6a-18c8-4e76-a8b1-49f09a9ec1e2"
        with patch("bridge.request_json", side_effect=capture):
            bridge._hub_request(
                "/integrations/telegram/status",
                access_token="trusted-access",
                extra_headers={
                    "Authorization": "Bearer attacker",
                    "X-Telegram-User-Id": "999999999",
                    "X-Request-ID": "caller-controlled",
                    "X-Correlation-ID": "caller-controlled",
                    "Idempotency-Key": "valid-idempotency-key",
                },
                correlation_id=correlation_id,
            )
        self.assertEqual(calls[0]["Authorization"], "Bearer trusted-access")
        self.assertEqual(calls[0]["X-Telegram-User-Id"], "123456789")
        self.assertNotEqual(calls[0]["X-Request-ID"], "caller-controlled")
        self.assertEqual(calls[0]["X-Correlation-ID"], correlation_id)
        self.assertEqual(calls[0]["Idempotency-Key"], "valid-idempotency-key")

    def test_job_with_invalid_correlation_id_is_rejected_before_hub_access(self):
        bridge = TaskSubmissionTests()._bridge(["status:read", "tasks:create"])
        calls = []
        bridge._hub_request = lambda *args, **kwargs: calls.append((args, kwargs))
        job = TaskSubmissionTests()._job()
        job["job_id"] = "caller-supplied-invalid"
        reply = bridge.process_job(job)
        self.assertIn("شناسه هم‌بستگی نامعتبر", reply)
        self.assertEqual(calls, [])
