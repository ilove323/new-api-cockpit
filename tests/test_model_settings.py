"""Real monitoring DB, synthetic catalogues. No upstream model or paid call."""

import json
import os
import secrets
from unittest.mock import patch

from database import MonitorTestCase
from new_api_cockpit import model_settings as settings
from new_api_cockpit.app import app
from new_api_cockpit.features.chat.capabilities import Capabilities
from new_api_cockpit.features.image_studio import service as studio
from new_api_cockpit.integrations.new_api.personal_tokens import TokenError
from new_api_cockpit.platform.identity import Principal, RequestAccess
from test_image_contracts import configuration, route

ENDPOINT = "/cockpit/api/model-settings"
HEADERS = {"X-Cockpit-Settings": "1"}
ACTOR = RequestAccess(Principal(5, role=1, session_id="test"), "opaque")
OTHER = RequestAccess(Principal(6, role=1, session_id="second"), "opaque")
ADMIN = RequestAccess(Principal(7, role=10, session_id="operator"), "opaque")


class ModelPreferences(MonitorTestCase):
    def setUp(self):
        super().setUp()
        self.advertised = []
        self.group = "a"
        self.access = ACTOR
        self.catalog = [{"id": "custom", "protocols": self.advertised}]
        self.tokens = settings.ChatDirectory()
        self.listing = self.enterContext(
            patch.object(
                self.tokens,
                "chat_directory",
                side_effect=lambda *_: (self.catalog, [self.group, None]),
            )
        )
        self.images = self.enterContext(
            patch.object(
                self.tokens,
                "routed_models",
                side_effect=lambda *_: (self.catalog, [self.group], b"old"),
            )
        )
        self.enterContext(
            patch.object(
                studio, "_dependencies", (self.tokens, None, settings.read_image)
            )
        )
        self.routes = self.enterContext(
            patch.object(studio, "_routes", return_value=[route("custom")])
        )
        self.enterContext(
            patch(
                "new_api_cockpit.app.request_identity",
                side_effect=lambda: self.access.principal.as_user(),
            )
        )
        self.enterContext(
            patch("new_api_cockpit.app.feature_access", side_effect=lambda: self.access)
        )
        self.client = app.test_client()

    def call(self, feature="chat", **data):
        return self.client.post(
            ENDPOINT, json={"token_id": 12, "feature": feature, **data}, headers=HEADERS
        )

    def save(self, changes, feature="chat", scope="personal"):
        row = self.call(feature).json["models"][0]
        return self.call(
            feature,
            model=row["id"],
            revision=row["revision"],
            scope=scope,
            settings=changes,
        )

    def entry(self):
        return Capabilities().catalog(self.tokens.list_models(self.access, 12))[0]

    def test_personal_scope_revocation_missing_metadata_and_site_restrictions(self):
        self.assertFalse(self.entry()["chat_enabled"])
        self.assertEqual(
            self.save(
                {"protocol": "responses", "tools": True, "effort": "high"}
            ).status_code,
            200,
        )
        self.assertEqual(self.entry()["policy"]["reasoning"], {"effort": "high"})
        self.group = "other"
        self.assertFalse(self.entry()["chat_enabled"])
        self.group = "a"
        self.access = OTHER
        self.assertFalse(self.entry()["chat_enabled"])
        self.access = ADMIN
        self.assertEqual(
            self.save(
                {"protocol": "anthropic", "tools": False}, scope="site"
            ).status_code,
            200,
        )
        self.access = ACTOR
        self.assertFalse(self.entry()["tools_enabled"])
        self.advertised.append("chat")
        self.assertEqual(self.entry()["protocol"], "chat_completions")
        self.assertEqual(self.save({"protocol": "responses"}).status_code, 400)
        self.assertEqual(self.save({}).status_code, 200)
        self.assertFalse(self.call().json["models"][0]["personal"])
        self.catalog.clear()
        self.assertEqual(self.call().json["models"], [])

    def test_stale_settings_do_not_overwrite_after_edit_or_key_change(self):
        row = self.call().json["models"][0]
        self.assertEqual(self.save({"protocol": "chat_completions"}).status_code, 200)
        body = dict(
            scope="personal", model="custom", settings={}, revision=row["revision"]
        )
        self.assertEqual(self.call(**body).status_code, 409)
        self.catalog = []
        self.assertEqual(self.call(**body).status_code, 403)

    def test_image_automatic_endpoint_manual_supplement_and_route_change(self):
        def images():
            return studio.models(self.access, None, {"token_id": 12})["models"]

        self.assertEqual(images(), [])
        self.assertEqual(
            self.save(
                {"generation": True, "sizes": ["1024x1024"], "edit": "native-mask"},
                "image",
            ).status_code,
            200,
        )
        self.assertEqual(images()[0]["edit"]["local_strategy"], "native-mask")
        self.access = OTHER
        self.assertFalse(images())
        self.access = ACTOR
        self.routes.return_value = [route("custom", base_url_revision="different")]
        self.assertFalse(images()[0]["generation"])
        self.catalog[0]["image_generation"] = True
        self.assertIsNotNone(images()[0]["generation"])
        self.assertIsNone(images()[0]["edit"])
        self.routes.return_value = [route("custom", no_param_override=False)]
        self.assertIsNone(images()[0]["generation"])
        self.assertEqual(self.save({"generation": True}, "image").status_code, 400)

    def test_no_invented_access_and_no_implicit_retries(self):
        self.assertEqual(self.client.post(ENDPOINT, json={}).status_code, 403)
        self.assertEqual(self.call(user_id=1).status_code, 400)
        self.assertEqual(
            self.save({"protocol": "responses"}, scope="site").status_code, 403
        )
        self.assertEqual(
            self.save(
                {"protocol": "responses", "url": "https://example.invalid"}
            ).status_code,
            400,
        )
        self.assertEqual(
            self.save(
                {
                    "generation": True,
                    "response": "url",
                    "allowed_hosts": ["example.org"],
                },
                "image",
            ).status_code,
            400,
        )
        self.listing.reset_mock()
        self.listing.side_effect = TokenError("slow down", 429, retry_after="11")
        resp = self.call()
        self.assertEqual(
            (resp.status_code, resp.headers.get("Retry-After")), (429, "11")
        )
        self.listing.assert_called_once()

    def test_legacy_contract_import_preserves_binding_and_only_exposes_safe_fields(
        self,
    ):
        self.catalog[0]["id"] = "gpt-image-2"
        self.routes.return_value = [route()]
        with self.connect() as conn:
            for _ in range(2):
                self.assertEqual(
                    settings.import_legacy(
                        conn, "image", json.dumps(configuration()).encode()
                    ),
                    1,
                )
                self.assertEqual(
                    settings.import_legacy(
                        conn, "chat", b'{"schema_version":2,"models":{}}'
                    ),
                    0,
                )
        data = self.call("image").json
        self.assertTrue(data["models"][0]["locked"])
        self.assertNotIn("mapped_model", str(data))
        self.assertIsNotNone(
            studio.models(ACTOR, None, {"token_id": 12})["models"][0]["edit"]
        )
        self.assertEqual(self.save({"generation": True}, "image").status_code, 400)

    def test_read_bridge_is_loopback_only_and_excludes_other_users(self):
        channel = "/cockpit/_chat-preferences"
        nonce = secrets.token_hex(32)
        self.save({"protocol": "responses"})
        with patch.dict(
            os.environ, COCKPIT_LOCAL_BRIDGE=nonce, COCKPIT_PROCESS_ROLE="web"
        ):
            payload = {"owner": 5, "scope": settings.scope_for(["a", None])}
            self.assertEqual(self.client.post(channel, json=payload).status_code, 404)
            headers = {"X-Cockpit-Internal": nonce}
            self.assertEqual(
                self.client.post(
                    channel,
                    json=payload,
                    headers=headers,
                    environ_base={"REMOTE_ADDR": "172.20.0.3"},
                ).status_code,
                404,
            )
            self.assertEqual(
                self.client.post(channel, json=payload, headers=headers).json[2][
                    "custom"
                ],
                {"protocol": "responses"},
            )
            payload["owner"] = 6
            self.assertEqual(
                self.client.post(channel, json=payload, headers=headers).json[2], {}
            )
