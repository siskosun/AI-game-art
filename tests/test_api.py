import asyncio
import base64
import io
import tempfile
import unittest

from fastapi.testclient import TestClient
from PIL import Image

from gameart.api import BodyLimitMiddleware, create_app

HEADERS = {"X-AIGA-Request": "1"}


class ApiTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.app = create_app(self.tmp.name, worker=False)
        self.client = TestClient(self.app)
        self.addCleanup(self.client.close)

    def test_same_origin_and_request_marker_protect_writes(self):
        self.assertEqual(self.client.post("/api/projects", json={"name": "x"}).status_code, 403)
        response = self.client.post("/api/projects", headers={**HEADERS, "Origin": "https://malicious.example"},
                                    json={"name": "x"})
        self.assertEqual(response.status_code, 403)
        self.assertEqual(self.client.get("/api/projects").json(), [])
        self.assertEqual(self.client.post("/api/projects", headers=HEADERS, json={"name": "x"}).status_code, 201)

    def test_remote_host_requires_token_and_token_applies_to_images_too(self):
        with TestClient(self.app, base_url="https://unconfigured.example") as client:
            self.assertEqual(client.get("/api/projects").status_code, 403)
        protected = TestClient(create_app(self.tmp.name, token="test-only-token", worker=False),
                               base_url="https://studio.example")
        self.addCleanup(protected.close)
        self.assertEqual(protected.get("/api/projects").status_code, 401)
        self.assertEqual(protected.get("/api/objects/" + "a"*64).status_code, 401)
        self.assertEqual(protected.get("/api/projects", headers={"Authorization": "Bearer test-only-token"}).status_code, 200)
        self.assertTrue(protected.get("/health").json()["token_required"])

    def test_upload_rejects_active_formats_and_bad_base64(self):
        for payload in ("not base64", base64.b64encode(b"<svg onload='bad()'/>").decode()):
            response = self.client.post("/api/objects", json={"data_base64": payload}, headers=HEADERS)
            self.assertEqual(response.status_code, 400)
        image = Image.new("RGBA", (32, 32), (30, 50, 70, 200))
        stream = io.BytesIO()
        image.save(stream, "PNG")
        response = self.client.post("/api/objects", json={"data_base64": base64.b64encode(stream.getvalue()).decode()},
                                    headers=HEADERS)
        self.assertEqual(response.status_code, 201)
        result = response.json()
        self.assertEqual(self.client.get(result["image_url"]).content, stream.getvalue())

    def test_validation_does_not_echo_payloads_and_inputs_are_strict(self):
        response = self.client.post("/api/projects", json={"name": "", "api_key": "sensitive-test-string"}, headers=HEADERS)
        self.assertEqual(response.status_code, 422)
        self.assertNotIn("sensitive-test-string", response.text)
        self.assertEqual(response.json()["code"], "validation")
        self.assertEqual(self.client.get("/api/assets/missing").status_code, 404)

    def test_demo_and_external_packet_http_contract(self):
        response = self.client.post("/api/demo", headers=HEADERS)
        self.assertEqual(response.status_code, 200)
        project = self.client.get("/api/projects/" + response.json()["id"]).json()
        self.assertEqual(len(project["assets"]), 6)
        self.assertEqual(project["project"]["approved_count"], 0)
        asset = self.client.get("/api/assets/" + project["assets"][0]["id"]).json()
        attempt = asset["attempts"][0]
        self.assertTrue(attempt["qa"]["passed"])
        packet = self.client.get("/api/attempts/" + attempt["id"] + "/packet")
        self.assertEqual(packet.status_code, 200)
        self.assertEqual(packet.headers["content-type"], "application/zip")
        import zipfile
        with zipfile.ZipFile(io.BytesIO(packet.content)) as archive:
            self.assertIn("brief.json", archive.namelist())

    def test_bounded_stream_rejects_without_content_length(self):
        called = []

        async def app(scope, receive, send):
            called.append(True)

        chunks = iter([{"type": "http.request", "body": b"1234", "more_body": True},
                       {"type": "http.request", "body": b"5678", "more_body": False}])
        sent = []

        async def receive():
            return next(chunks)

        async def send(message):
            sent.append(message)

        asyncio.run(BodyLimitMiddleware(app, limit=6)({"type": "http", "method": "POST"}, receive, send))
        self.assertFalse(called)
        self.assertEqual(sent[0]["status"], 413)


if __name__ == "__main__":
    unittest.main()
