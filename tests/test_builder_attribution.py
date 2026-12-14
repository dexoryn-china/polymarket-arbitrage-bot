"""Unit tests for opt-in Polymarket BuilderConfig attribution in CLOBClient."""

from __future__ import annotations

import os
import sys
import types
import unittest
from pathlib import Path
from unittest.mock import patch

_ROOT = Path(__file__).resolve().parent.parent
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

if "httpx" not in sys.modules:
    try:
        import httpx  # noqa: F401
    except ImportError:
        _httpx = types.ModuleType("httpx")

        class _StubAsyncClient:
            def __init__(self, *args, **kwargs):
                pass

            async def aclose(self) -> None:
                pass

        _httpx.AsyncClient = _StubAsyncClient  # type: ignore[attr-defined]
        sys.modules["httpx"] = _httpx

if "tenacity" not in sys.modules:
    try:
        import tenacity  # noqa: F401
    except ImportError:
        _tenacity = types.ModuleType("tenacity")
        _tenacity.retry = lambda *a, **kw: (lambda fn: fn)  # type: ignore[attr-defined]
        _tenacity.stop_after_attempt = lambda *a, **kw: None  # type: ignore[attr-defined]
        _tenacity.wait_exponential = lambda *a, **kw: None  # type: ignore[attr-defined]
        sys.modules["tenacity"] = _tenacity

if "structlog" not in sys.modules:
    try:
        import structlog  # noqa: F401
    except ImportError:
        _obs = types.ModuleType("src.observability")
        _obs.__path__ = [str(_ROOT / "src" / "observability")]
        _log_mod = types.ModuleType("src.observability.logger")

        class _NoopLogger:
            def info(self, *args, **kwargs) -> None:
                pass

            def warning(self, *args, **kwargs) -> None:
                pass

            def error(self, *args, **kwargs) -> None:
                pass

        _log_mod.get_logger = lambda name=None: _NoopLogger()  # type: ignore[attr-defined]
        sys.modules.setdefault("src.observability", _obs)
        sys.modules["src.observability.logger"] = _log_mod

from src.connectors import polymarket_clob  # noqa: E402


def _build_stub_modules(
    calls: list[dict],
    support_builder_config: bool = True,
    with_builder_sdk: bool = True,
) -> dict[str, object]:
    modules: dict[str, object] = {}

    clob_mod = types.ModuleType("py_clob_client")
    client_mod = types.ModuleType("py_clob_client.client")

    if support_builder_config:
        class ClobClient:
            def __init__(self, host: str, key: str, chain_id: int, creds: dict, builder_config=None):
                calls.append({
                    "host": host,
                    "key": key,
                    "chain_id": chain_id,
                    "creds": creds,
                    "builder_config": builder_config,
                })
    else:
        class ClobClient:
            def __init__(self, host: str, key: str, chain_id: int, creds: dict):
                calls.append({
                    "host": host,
                    "key": key,
                    "chain_id": chain_id,
                    "creds": creds,
                })

    client_mod.ClobClient = ClobClient  # type: ignore[attr-defined]
    modules["py_clob_client"] = clob_mod
    modules["py_clob_client.client"] = client_mod

    if with_builder_sdk:
        sdk_mod = types.ModuleType("py_builder_signing_sdk")
        cfg_mod = types.ModuleType("py_builder_signing_sdk.config")
        sdk_types_mod = types.ModuleType("py_builder_signing_sdk.sdk_types")

        class BuilderApiKeyCreds:
            def __init__(self, key: str, secret: str, passphrase: str):
                self.key = key
                self.secret = secret
                self.passphrase = passphrase

        class RemoteBuilderConfig:
            def __init__(self, url: str, token: str | None = None):
                self.url = url
                self.token = token

        class BuilderConfig:
            def __init__(self, local_builder_creds=None, remote_builder_config=None):
                self.local_builder_creds = local_builder_creds
                self.remote_builder_config = remote_builder_config

        cfg_mod.BuilderConfig = BuilderConfig  # type: ignore[attr-defined]
        sdk_types_mod.BuilderApiKeyCreds = BuilderApiKeyCreds  # type: ignore[attr-defined]
        sdk_types_mod.RemoteBuilderConfig = RemoteBuilderConfig  # type: ignore[attr-defined]
        modules["py_builder_signing_sdk"] = sdk_mod
        modules["py_builder_signing_sdk.config"] = cfg_mod
        modules["py_builder_signing_sdk.sdk_types"] = sdk_types_mod
    else:
        modules["py_builder_signing_sdk"] = None
        modules["py_builder_signing_sdk.config"] = None
        modules["py_builder_signing_sdk.sdk_types"] = None

    return modules


class BuilderAttributionTests(unittest.TestCase):
    _BASE_ENV = {
        "POLYMARKET_API_KEY": "api_k",
        "POLYMARKET_API_SECRET": "api_s",
        "POLYMARKET_API_PASSPHRASE": "api_p",
        "POLYMARKET_PRIVATE_KEY": "0x" + "1" * 64,
    }

    def _init_client(
        self,
        extra_env: dict[str, str],
        support_builder_config: bool = True,
        with_builder_sdk: bool = True,
    ) -> list[dict]:
        calls: list[dict] = []
        modules = _build_stub_modules(
            calls,
            support_builder_config=support_builder_config,
            with_builder_sdk=with_builder_sdk,
        )
        env = {**self._BASE_ENV, **extra_env}
        client = polymarket_clob.CLOBClient()
        with patch.dict(os.environ, env, clear=True), patch.dict(sys.modules, modules):
            client._ensure_signing_client()
        return calls

    def test_default_disabled_passes_no_builder_config(self) -> None:
        calls = self._init_client({})
        self.assertEqual(len(calls), 1)
        self.assertIsNone(calls[0]["builder_config"])

    def test_remote_signer_configures_remote_builder_config(self) -> None:
        calls = self._init_client({
            "POLY_BUILDER_SIGNING_URL": "https://signer.example.com/sign",
            "POLY_BUILDER_SIGNING_TOKEN": "tok_123",
        })
        cfg = calls[0]["builder_config"]
        self.assertIsNotNone(cfg)
        self.assertEqual(cfg.remote_builder_config.url, "https://signer.example.com/sign")
        self.assertEqual(cfg.remote_builder_config.token, "tok_123")

    def test_local_creds_configure_local_builder_config(self) -> None:
        calls = self._init_client({
            "POLY_BUILDER_API_KEY": "bk",
            "POLY_BUILDER_SECRET": "bs",
            "POLY_BUILDER_PASSPHRASE": "bp",
        })
        cfg = calls[0]["builder_config"]
        self.assertIsNotNone(cfg)
        self.assertEqual(cfg.local_builder_creds.key, "bk")
        self.assertEqual(cfg.local_builder_creds.secret, "bs")
        self.assertEqual(cfg.local_builder_creds.passphrase, "bp")

    def test_legacy_clob_client_signature_omits_builder_config(self) -> None:
        calls = self._init_client(
            {"POLY_BUILDER_SIGNING_URL": "https://signer.example.com/sign"},
            support_builder_config=False,
        )
        self.assertNotIn("builder_config", calls[0])

    def test_missing_builder_sdk_degrades_gracefully(self) -> None:
        calls = self._init_client(
            {"POLY_BUILDER_SIGNING_URL": "https://signer.example.com/sign"},
            support_builder_config=True,
            with_builder_sdk=False,
        )
        self.assertIsNone(calls[0]["builder_config"])


if __name__ == "__main__":
    unittest.main()
