import json

import os

import tempfile

import unittest

from pathlib import Path

from unittest.mock import patch

from urllib.error import HTTPError



from tools.vision_benchmark import (

    PROMPT, load_openai_key, read_openai_response, request_openai, score_page,

    validate_output,

)





class VisionBenchmarkTests(unittest.TestCase):

    def offer(self, **overrides):

        return {"title": "KAFFE GEVALIA", "amount_ore": 4990, "quantity": 1,

                "unit": "förp", "membership_required": True, "deposit_additional": False,

                "alternatives": [], "uncertainty": "", **overrides}



    def test_scoring_keeps_quantity_and_conditions_distinct(self):

        reference = [{"title": "KAFFE GEVALIA", "price": {

            "amount_ore": 4990, "quantity": 2, "membership_required": True}}]

        result = score_page(reference, [self.offer(quantity=1, membership_required=False)])

        case = result["reference"][0]

        self.assertTrue(case["matched"])

        self.assertFalse(case["amount_quantity_correct"])

        self.assertEqual(case["mismatches"], ["quantity", "membership_required"])



    def test_unrelated_titles_do_not_match_even_with_identical_prices(self):

        result = score_page(

            [{"title": "APELSINER SPANIEN", "price": {"amount_ore": 4990, "quantity": 1}}],

            [self.offer()])

        self.assertFalse(result["reference"][0]["matched"])

        self.assertEqual(len(result["unscored_offers"]), 1)



    def test_alternative_prices_are_checked_and_absent_annotations_not_assumed(self):

        reference = [{"title": "KAFFE GEVALIA", "price": {

            "amount_ore": 4990, "quantity": 1,

            "alternatives": [{"amount_ore": 9000, "quantity": 2}]}}]

        case = score_page(reference, [self.offer()])["reference"][0]

        self.assertEqual(case["mismatches"], ["alternatives"])

        self.assertTrue(case["amount_quantity_correct"])



    def test_invalid_model_output_is_rejected(self):

        validate_output({"offers": [self.offer()]})

        for offer in (self.offer(amount_ore=True), self.offer(quantity=0),

                      self.offer(membership_required="yes"), self.offer(unit="litre"),

                      self.offer(title=""), self.offer(alternatives=[{}]),

                      self.offer(alternatives=[{

                          **{k: self.offer()[k] for k in (

                              "amount_ore", "quantity", "unit",

                              "membership_required", "deposit_additional")},

                          "unexpected": True}])):

            with self.subTest(offer=offer), self.assertRaises(ValueError):

                validate_output({"offers": [offer]})



    def test_openai_key_uses_process_value_then_local_file(self):

        with tempfile.TemporaryDirectory() as directory, patch.dict(os.environ, clear=True):

            dotenv = Path(directory) / ".env"

            dotenv.write_text('UNRELATED=not-a-key\nOPENAI_API_KEY="local-test-key"\n',

                              encoding="utf-8-sig")

            self.assertEqual(load_openai_key(dotenv), "local-test-key")

            with patch.dict(os.environ, {"OPENAI_API_KEY": "process-test-key"}):

                self.assertEqual(load_openai_key(dotenv), "process-test-key")

            dotenv.write_text("OPENAI_API_KEY=\n", encoding="utf-8")

            with self.assertRaisesRegex(ValueError, "Set a valid OPENAI_API_KEY"):

                load_openai_key(dotenv)



    def test_openai_uses_image_and_prompt_and_keeps_key_out_of_payload_and_errors(self):

        with (patch("grocery.vision.load_openai_key", return_value="test-key"),

              patch("grocery.vision.fetch", return_value=(b"{}", "application/json")) as get):

            request_openai("test-vision-model", b"jpeg")

            url, payload = get.call_args.args

            self.assertEqual(url, "https://api.openai.com/v1/responses")

            self.assertEqual(get.call_args.kwargs["api_key"], "test-key")

            self.assertNotIn("test-key", json.dumps(payload))

            self.assertFalse(payload["store"])

            self.assertEqual(payload["input"][0]["content"], [

                {"type": "input_text", "text": PROMPT},

                {"type": "input_image", "detail": "high", "image_url": "data:image/jpeg;base64,anBlZw=="},

            ])

            get.side_effect = HTTPError(url, 401, "test-key", {}, None)

            with self.assertRaisesRegex(RuntimeError, "^OpenAI Responses API returned HTTP 401$"):

                request_openai("test-vision-model", b"jpeg")



    def test_openai_reads_structured_output_and_usage_but_rejects_unusable_results(self):

        offers = {"offers": [self.offer()]}

        response = {

            "status": "completed",

            "output": [{"type": "reasoning"}, {"type": "message", "content": [

                {"type": "output_text", "text": json.dumps(offers)},

            ]}],

            "usage": {"input_tokens": 100, "input_tokens_details": {"cached_tokens": 20},

                      "output_tokens": 40},

        }

        self.assertEqual(read_openai_response(response), (

            offers, {"input_tokens": 100, "cached_input_tokens": 20, "output_tokens": 40}))

        for invalid in (

            {**response, "status": "incomplete"},

            {**response, "output": [{"type": "message", "content": [{"type": "refusal"}]}]},

            {**response, "output": [{"type": "reasoning"}]},

        ):

            with self.subTest(invalid=invalid), self.assertRaises(ValueError):

                read_openai_response(invalid)

