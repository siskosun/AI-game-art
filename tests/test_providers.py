"""Behavioral adapter contracts. Every network request is mocked; no paid calls."""

import base64
import hashlib
import io
import json
import os
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

import httpx
from PIL import Image

from gameart.providers import GenerationRequest, ReferenceImage, get_provider, provider_status
from gameart.providers.base import ProviderError, bounded_response
from gameart.providers.comfyui import ComfyUIProvider
from gameart.providers.openai import OpenAIProvider
from gameart.providers.procedural import RECIPES, ProceduralProvider


def png_bytes(color=(30, 140, 120, 255)):
    buffer = io.BytesIO()
    Image.new("RGBA", (32, 32), color).save(buffer, "PNG")
    return buffer.getvalue()


class ProviderTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.request = GenerationRequest("attempt-001", "Forest courier lantern", "blurry", 128, 128,
                                         self.root / "out", [], options={"recipe": "lantern"})
        self.env = patch.dict(os.environ, {}, clear=True)
        self.env.start()
        self.calls = []

    def tearDown(self):
        self.env.stop()
        self.temp.cleanup()

    def reference(self, index=0, role="style"):
        path = self.root / f"reference-{index}.png"
        data = png_bytes((30 + index, 140, 120, 255))
        path.write_bytes(data)
        return ReferenceImage(path, role, f"reference {index}", hashlib.sha256(data).hexdigest())

    def client(self, handler):
        def record(request):
            self.calls.append(request)
            return handler(request)
        client = httpx.Client(transport=httpx.MockTransport(record))
        self.addCleanup(client.close)
        return client

    def configure_openai(self):
        os.environ["OPENAI_API_KEY"] = "test-key-never-real"
        os.environ["OPENAI_IMAGE_MODEL"] = "test-image-model"

    def configure_comfy(self, refs=False):
        workflow = {
            "1": {"class_type": "CLIPTextEncode", "inputs": {"text": "__PROMPT__"}},
            "2": {"class_type": "CLIPTextEncode", "inputs": {"text": "__NEGATIVE_PROMPT__"}},
            "3": {"class_type": "EmptyLatentImage", "inputs": {"width": "__WIDTH__", "height": "__HEIGHT__", "batch_size": 1}},
            "4": {"class_type": "KSampler", "inputs": {"seed": "__SEED__", "positive": ["1", 0], "negative": ["2", 0], "latent_image": ["3", 0]}},
            "8": {"class_type": "SaveImage", "inputs": {"images": ["4", 0]}},
        }
        if refs:
            workflow["5"] = {"class_type": "LoadImage", "inputs": {"image": "__REF_0__"}}
            workflow["4"]["inputs"]["image"] = ["5", 0]
        path = self.root / "workflow.json"
        path.write_text(json.dumps(workflow), encoding="utf-8")
        os.environ["AIGA_COMFYUI_URL"] = "http://127.0.0.1:8188"
        os.environ["AIGA_COMFYUI_WORKFLOW"] = str(path)
        return path

    def test_all_procedural_recipes_have_visible_transparent_pixels_and_repeatable_bytes(self):
        provider = ProceduralProvider()
        hashes = set()
        for recipe in RECIPES:
            with self.subTest(recipe=recipe):
                request = replace(self.request, options={"recipe": recipe})
                first, second = provider.generate(request), provider.generate(request)
                self.assertEqual(first.status, "succeeded")
                self.assertEqual(first.output_path.read_bytes(), second.output_path.read_bytes())
                self.assertFalse(first.metadata["model_called"])
                self.assertEqual(first.actual_cost, 0.0)
                with Image.open(first.output_path) as image:
                    self.assertEqual(image.size, (128, 128))
                    self.assertEqual(image.getchannel("A").getextrema(), (0, 255))
                    self.assertIsNotNone(image.getbbox())
                hashes.add(first.metadata["source_sha256"])
        self.assertEqual(len(hashes), len(RECIPES))

    def test_procedural_refuses_to_ignore_reference_images(self):
        result = ProceduralProvider().generate(replace(self.request, references=[self.reference()]))
        self.assertEqual(result.status, "failed")
        self.assertIn("cannot condition", result.error)

    def test_procedural_rejects_unknown_recipe(self):
        result = ProceduralProvider().generate(replace(self.request, options={"recipe": "make-a-whole-game"}))
        self.assertEqual(result.status, "failed")

    def test_procedural_palette_and_canvas_are_applied(self):
        result = ProceduralProvider().generate(replace(self.request, width=200, height=80, options={"recipe": "gem", "transparent": False, "pixel_art": True, "palette": ["#558855", "#ddbb77", "#fff5df", "#24382a"]}))
        self.assertEqual(result.status, "succeeded")
        with Image.open(result.output_path) as image:
            self.assertEqual(image.size, (200, 80))
            self.assertEqual(image.getchannel("A").getextrema(), (255, 255))

    def test_external_packet_includes_frozen_reference_bytes_and_roles(self):
        reference = self.reference()
        result = get_provider("external").generate(replace(self.request, references=[reference]))
        self.assertEqual(result.status, "awaiting_input")
        brief = json.loads((self.request.output_dir / "generation-brief.json").read_text())
        self.assertEqual(brief["references"][0]["role"], "style")
        self.assertEqual((self.request.output_dir / brief["references"][0]["file"]).read_bytes(), reference.path.read_bytes())
        self.assertFalse(result.metadata["model_called"])

    def test_corrupt_reference_is_rejected_before_network(self):
        self.configure_openai()
        reference = self.reference()
        reference.path.write_bytes(png_bytes((20, 0, 0, 255)))
        adapter = OpenAIProvider(client=self.client(lambda _: self.fail("No request expected")))
        result = adapter.generate(replace(self.request, references=[reference]))
        self.assertEqual(result.status, "failed")
        self.assertIn("SHA-256", result.error)
        self.assertEqual(result.actual_cost, 0.0)
        self.assertEqual(self.calls, [])

    def test_openai_real_generation_contract_and_unknown_cost(self):
        self.configure_openai()
        pixels = png_bytes()
        def handler(request):
            self.assertEqual(request.url.path, "/v1/images/generations")
            payload = json.loads(request.content)
            self.assertEqual(payload["n"], 1)
            self.assertEqual(payload["size"], "1024x1024")
            self.assertEqual(payload["background"], "transparent")
            self.assertIn("Avoid: blurry", payload["prompt"])
            self.assertEqual(payload["model"], "test-image-model")
            self.assertNotIn("seed", payload)
            return httpx.Response(200, headers={"x-request-id": "req-123"}, json={"data": [{"b64_json": base64.b64encode(pixels).decode()}], "usage": {"input_tokens": 4, "output_tokens": 8, "secret": "discard"}})
        result = OpenAIProvider(client=self.client(handler)).generate(self.request)
        self.assertEqual(result.status, "succeeded")
        self.assertEqual(result.output_path.read_bytes(), pixels)
        self.assertIsNone(result.actual_cost)
        self.assertEqual(result.metadata["usage"], {"input_tokens": 4, "output_tokens": 8})
        self.assertNotIn("test-key", json.dumps(result.metadata))

    def test_openai_edits_uploads_every_actual_reference(self):
        self.configure_openai()
        refs = [self.reference(), self.reference(1, "identity")]
        def handler(request):
            self.assertEqual(request.url.path, "/v1/images/edits")
            self.assertIn("multipart/form-data", request.headers["content-type"])
            self.assertEqual(request.content.count(b'name="image[]"'), 2)
            for ref in refs:
                self.assertIn(ref.path.read_bytes(), request.content)
            self.assertIn(b"1. style", request.content)
            self.assertIn(b"2. identity", request.content)
            return httpx.Response(200, json={"data": [{"b64_json": base64.b64encode(png_bytes()).decode()}]})
        result = OpenAIProvider(client=self.client(handler)).generate(replace(self.request, references=refs))
        self.assertEqual(result.status, "succeeded")
        self.assertEqual(len(result.metadata["references"]), 2)

    def test_openai_requires_explicit_model_and_does_not_silently_accept_seed(self):
        os.environ["OPENAI_API_KEY"] = "fake"
        adapter = OpenAIProvider(client=self.client(lambda _: self.fail("No request expected")))
        self.assertEqual(adapter.generate(self.request).status, "failed")
        os.environ["OPENAI_IMAGE_MODEL"] = "test-model"
        self.assertEqual(adapter.generate(replace(self.request, seed=4)).status, "failed")
        self.assertEqual(self.calls, [])

    def test_openai_timeout_is_unknown_and_never_retried(self):
        self.configure_openai()
        def handler(request):
            raise httpx.ReadTimeout("may have submitted; do not repeat", request=request)
        result = OpenAIProvider(client=self.client(handler)).generate(self.request)
        self.assertEqual(result.status, "unknown")
        self.assertEqual(len(self.calls), 1)

    def test_openai_connect_failure_is_known_before_submission(self):
        self.configure_openai()
        def handler(request):
            raise httpx.ConnectTimeout("connect failed", request=request)
        result = OpenAIProvider(client=self.client(handler)).generate(self.request)
        self.assertEqual(result.status, "failed")
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(result.actual_cost, 0.0)

    def test_openai_status_errors_are_sanitized_and_uncertainty_is_preserved(self):
        self.configure_openai()
        for status, expected in [(400, "failed"), (401, "failed"), (429, "failed"), (503, "unknown"), (408, "unknown"), (302, "unknown"), (409, "unknown")]:
            with self.subTest(status=status):
                result = OpenAIProvider(client=self.client(lambda _, code=status: httpx.Response(code, text="test-key-never-real secret"))).generate(self.request)
                self.assertEqual(result.status, expected)
                self.assertNotIn("secret", result.error)
                self.assertNotIn("test-key", result.error)
                self.assertEqual(result.actual_cost, 0.0 if expected == "failed" else None)

    def test_openai_malformed_success_or_url_does_not_trigger_new_request(self):
        self.configure_openai()
        for data in [{"data": [{"b64_json": "%%%"}]}, {"data": [{"url": "http://127.0.0.1/secrets"}]}, {"data": []}]:
            with self.subTest(data=data):
                previous = len(self.calls)
                result = OpenAIProvider(client=self.client(lambda _: httpx.Response(200, json=data))).generate(self.request)
                self.assertEqual(result.status, "unknown")
                self.assertEqual(len(self.calls), previous + 1)

    def test_provider_response_is_bounded(self):
        client = self.client(lambda _: httpx.Response(200, content=b"a" * 20))
        with self.assertRaises(ProviderError):
            bounded_response(client, "GET", "https://provider.example/result", limit=8)

    def test_remote_http_cannot_carry_credentials(self):
        self.configure_openai()
        os.environ["OPENAI_BASE_URL"] = "http://remote.example/v1"
        result = OpenAIProvider(client=self.client(lambda _: self.fail("No request expected"))).generate(self.request)
        self.assertEqual(result.status, "failed")
        self.assertEqual(self.calls, [])

    def test_comfy_submission_uploads_reference_and_binds_typed_values(self):
        self.configure_comfy(refs=True)
        reference = self.reference()
        def handler(request):
            if request.url.path == "/upload/image":
                self.assertIn(reference.path.read_bytes(), request.content)
                return httpx.Response(200, json={"name": "uploaded.png", "subfolder": "inputs", "type": "input"})
            self.assertEqual(request.url.path, "/prompt")
            payload = json.loads(request.content)
            self.assertEqual(payload["prompt"]["5"]["inputs"]["image"], "inputs/uploaded.png")
            self.assertEqual(payload["prompt"]["3"]["inputs"]["width"], 128)
            self.assertIsInstance(payload["prompt"]["4"]["inputs"]["seed"], int)
            self.assertEqual(payload["extra_data"]["ai_game_art"]["attempt_id"], self.request.attempt_id)
            return httpx.Response(200, json={"prompt_id": "job-001", "number": 5})
        result = ComfyUIProvider(client=self.client(handler)).generate(replace(self.request, references=[reference]))
        self.assertEqual(result.status, "pending")
        self.assertEqual(result.job_id, "job-001")
        self.assertEqual(len(self.calls), 2)

    def test_comfy_missing_reference_binding_fails_before_upload(self):
        self.configure_comfy(refs=False)
        adapter = ComfyUIProvider(client=self.client(lambda _: self.fail("No request expected")))
        result = adapter.generate(replace(self.request, references=[self.reference()]))
        self.assertEqual(result.status, "failed")
        self.assertIn("__REF_0__", result.error)
        self.assertEqual(self.calls, [])

    def test_comfy_disconnected_reference_is_rejected(self):
        path = self.configure_comfy(refs=True)
        workflow = json.loads(path.read_text())
        del workflow["4"]["inputs"]["image"]
        path.write_text(json.dumps(workflow))
        result = ComfyUIProvider(client=self.client(lambda _: self.fail("No request expected"))).generate(replace(self.request, references=[self.reference()]))
        self.assertEqual(result.status, "failed")
        self.assertIn("not connected", result.error)

    def test_comfy_failed_upload_never_submits_generation(self):
        self.configure_comfy(refs=True)
        def handler(request):
            self.assertEqual(request.url.path, "/upload/image")
            raise httpx.ReadTimeout("upload uncertain", request=request)
        result = ComfyUIProvider(client=self.client(handler)).generate(replace(self.request, references=[self.reference()]))
        self.assertEqual(result.status, "failed")
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(result.actual_cost, 0.0)

    def test_comfy_submit_timeout_is_unknown_without_retry(self):
        self.configure_comfy()
        def handler(request):
            raise httpx.ReadTimeout("lost receipt", request=request)
        result = ComfyUIProvider(client=self.client(handler)).generate(self.request)
        self.assertEqual(result.status, "unknown")
        self.assertEqual(len(self.calls), 1)

    def test_comfy_completed_history_downloads_exact_bytes_via_fixed_view_endpoint(self):
        self.configure_comfy()
        pixels = png_bytes()
        def handler(request):
            self.assertEqual(request.method, "GET")
            if request.url.path == "/history/job-001":
                return httpx.Response(200, json={"job-001": {"status": {"status_str": "success", "completed": True}, "outputs": {"8": {"images": [{"filename": "result.png", "subfolder": "", "type": "output"}]}}}})
            self.assertEqual(request.url.path, "/view")
            self.assertEqual(request.url.params["filename"], "result.png")
            return httpx.Response(200, content=pixels)
        result = ComfyUIProvider(client=self.client(handler)).poll("job-001", self.request)
        self.assertEqual(result.status, "succeeded")
        self.assertEqual(result.output_path.read_bytes(), pixels)
        self.assertEqual(result.job_id, "job-001")
        self.assertIsNone(result.actual_cost)

    def test_comfy_history_missing_distinguishes_queued_from_lost(self):
        self.configure_comfy()
        for queued in [True, False]:
            with self.subTest(queued=queued):
                def handler(request):
                    self.assertEqual(request.method, "GET")
                    if request.url.path.startswith("/history"):
                        return httpx.Response(200, json={})
                    return httpx.Response(200, json={"queue_running": [], "queue_pending": [[1, "job-001", {}, {}]] if queued else []})
                result = ComfyUIProvider(client=self.client(handler)).poll("job-001", self.request)
                self.assertEqual(result.status, "pending" if queued else "unknown")

    def test_comfy_poll_errors_never_release_known_job_identity(self):
        self.configure_comfy()
        result = ComfyUIProvider(client=self.client(lambda _: httpx.Response(503))).poll("job-001", self.request)
        self.assertEqual(result.status, "unknown")
        self.assertEqual(result.job_id, "job-001")
        self.assertEqual(len(self.calls), 1)

    def test_comfy_rejects_output_traversal_without_fetch(self):
        self.configure_comfy()
        result = ComfyUIProvider(client=self.client(lambda _: httpx.Response(200, json={"job-001": {"outputs": {"8": {"images": [{"filename": "secret.png", "subfolder": "../outside", "type": "output"}]}}}}))).poll("job-001", self.request)
        self.assertEqual(result.status, "unknown")
        self.assertEqual(len(self.calls), 1)

    def test_comfy_canvas_workflow_is_not_treated_as_api_workflow(self):
        path = self.configure_comfy()
        path.write_text(json.dumps({"nodes": [], "links": []}))
        result = ComfyUIProvider(client=self.client(lambda _: self.fail("No request expected"))).generate(self.request)
        self.assertEqual(result.status, "failed")

    def test_registry_does_not_expose_secrets_or_claim_remote_reachability(self):
        self.configure_openai()
        statuses = provider_status()
        self.assertNotIn("test-key", json.dumps(statuses))
        self.assertEqual([p["id"] for p in statuses], ["procedural", "external", "openai", "comfyui"])
        self.assertFalse(next(p for p in statuses if p["id"] == "comfyui")["available"])
        with self.assertRaises(ProviderError):
            get_provider("unconfigured-custom-api")


if __name__ == "__main__":
    unittest.main()
