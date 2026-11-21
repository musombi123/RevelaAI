"""Regression tests for the USECT-ZERO scoped brain credential contract."""
import os
import unittest
from unittest.mock import patch

import ai.usect_zero_tools as zero_tools
from services.usect_zero_client import CoreReply


class USECTZeroCredentialTests(unittest.TestCase):
    @patch("ai.usect_zero_tools.is_enabled", return_value=True)
    @patch("ai.usect_zero_tools.request_core")
    def test_first_party_tools_use_the_shared_gateway_credential_and_bounded_scope(self, request_core, _enabled):
        request_core.return_value = CoreReply(
            status_code=200,
            payload={"status": "ok", "write_ready": True},
        )
        with patch.dict(
            os.environ,
            {"REVELAAI_CORE_SERVICE_TOKEN": "revelaai-shared-service-test-key"},
            clear=True,
        ):
            result = zero_tools.execute_tool("diagnostics", {})

        self.assertEqual(result["status"], "success")
        self.assertEqual(request_core.call_args.kwargs["gateway_scope"], "scan:read")
        self.assertIsNone(request_core.call_args.kwargs["api_key"])
        self.assertFalse(request_core.call_args.kwargs["admin"])

    @patch("ai.usect_zero_tools.is_enabled", return_value=True)
    @patch("ai.usect_zero_tools.request_core")
    def test_missing_shared_gateway_credential_fails_closed(self, request_core, _enabled):
        with patch.dict(os.environ, {}, clear=True):
            result = zero_tools.execute_tool("diagnostics", {})

        self.assertEqual(result["status"], "unavailable")
        self.assertFalse(result["executed"])
        self.assertEqual(result["error_code"], "revelaai_core_service_token_missing")
        request_core.assert_not_called()

    @patch("ai.usect_zero_tools.is_enabled", return_value=True)
    @patch("ai.usect_zero_tools.request_core")
    def test_scope_is_selected_from_the_fixed_catalogue_not_user_input(self, request_core, _enabled):
        request_core.return_value = CoreReply(
            status_code=200,
            payload={"status": "ok"},
        )
        with patch.dict(
            os.environ,
            {"REVELAAI_CORE_SERVICE_TOKEN": "revelaai-shared-service-test-key"},
            clear=True,
        ):
            result = zero_tools.execute_tool("assemble", {"target": "esp32-sensor"})

        self.assertEqual(result["status"], "success")
        self.assertEqual(request_core.call_args.kwargs["gateway_scope"], "assemble:propose")
        self.assertNotIn("admin", request_core.call_args.kwargs)


if __name__ == "__main__":
    unittest.main()
