"""The configurable AI provider registry and the dialects it speaks."""

import json
import os
import sys
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import ai_providers  # noqa: E402
from ai_providers import (  # noqa: E402
    ANTHROPIC,
    GEMINI,
    OPENAI,
    OPENAI_COMPATIBLE,
    AiProvider,
    AiSession,
    ProviderConfigError,
    load_providers,
    parse_providers,
    selected_provider,
    serialize_providers,
    slugify,
    validate,
)
from config import config  # noqa: E402


def _settings(**overrides):
    """Patch the config table with a provider registry and nothing else."""
    return patch.object(config, "_db_config", dict(overrides))


class RegistryTests(unittest.TestCase):
    def test_round_trips_through_json(self):
        providers = [
            AiProvider(id="a", name="A", api_type=OPENAI, api_key="k", model="m"),
            AiProvider(id="b", name="B", api_type=OPENAI_COMPATIBLE,
                       api_key="k2", base_url="https://x.test/v1", model="m2"),
        ]
        restored = parse_providers(serialize_providers(providers))
        self.assertEqual(providers, restored)

    def test_a_single_broken_record_does_not_lose_the_rest(self):
        """Settings has to stay openable so the bad record can be fixed."""
        raw = json.dumps([
            {"id": "good", "name": "Good", "api_type": OPENAI, "model": "m"},
            {"id": "bad", "name": "Bad", "api_type": "telepathy", "model": "m"},
            "not even an object",
        ])
        self.assertEqual([p.id for p in parse_providers(raw)], ["good"])

    def test_unreadable_json_is_ignored_rather_than_raised(self):
        self.assertEqual(parse_providers("{not json"), [])

    def test_duplicate_ids_keep_the_first(self):
        raw = json.dumps([
            {"id": "x", "name": "First", "api_type": OPENAI, "model": "m"},
            {"id": "x", "name": "Second", "api_type": GEMINI, "model": "m"},
        ])
        self.assertEqual([p.name for p in parse_providers(raw)], ["First"])

    def test_ids_are_derived_from_the_name_when_absent(self):
        self.assertEqual(slugify("My Local Ollama!"), "my-local-ollama")
        self.assertEqual(
            parse_providers(json.dumps([
                {"name": "My Local Ollama", "api_type": OPENAI, "model": "m"},
            ]))[0].id,
            "my-local-ollama",
        )


class LegacyMigrationTests(unittest.TestCase):
    """Issue #38: an existing install must not have to be reconfigured."""

    def test_old_settings_become_provider_records(self):
        with _settings(
            llm_provider="openrouter",
            openai_api_key="sk-old", openai_model="gpt-4o-mini",
            gemini_api_key="", gemini_model="gemini-2.5-flash",
            openrouter_api_key="sk-or", openrouter_model="openai/gpt-4o-mini",
        ):
            providers = {p.id: p for p in load_providers(config)}

        self.assertEqual(set(providers), {"openai", "openrouter"})
        self.assertEqual(providers["openai"].api_type, OPENAI)
        self.assertEqual(providers["openai"].model, "gpt-4o-mini")
        # OpenRouter is not special any more: it is one OpenAI-compatible
        # endpoint among many, distinguished only by its base URL.
        self.assertEqual(providers["openrouter"].api_type, OPENAI_COMPATIBLE)
        self.assertEqual(
            providers["openrouter"].base_url, "https://openrouter.ai/api/v1")

    def test_the_old_choice_is_still_the_selected_one(self):
        with _settings(
            llm_provider="openrouter",
            openrouter_api_key="sk-or", openrouter_model="openai/gpt-4o-mini",
        ):
            self.assertEqual(selected_provider(config).id, "openrouter")

    def test_a_stored_registry_wins_over_the_old_settings(self):
        raw = serialize_providers([
            AiProvider(id="mine", name="Mine", api_type=GEMINI,
                       api_key="k", model="gemini-2.5-flash"),
        ])
        with _settings(ai_providers=raw, llm_provider="openai",
                       openai_api_key="sk-old", openai_model="gpt-4o-mini"):
            self.assertEqual([p.id for p in load_providers(config)], ["mine"])

    def test_a_selection_pointing_nowhere_falls_back_rather_than_failing(self):
        raw = serialize_providers([
            AiProvider(id="kept", name="Kept", api_type=OPENAI,
                       api_key="k", model="m"),
        ])
        with _settings(ai_providers=raw, ai_extraction_provider="deleted-one"):
            self.assertEqual(selected_provider(config).id, "kept")


class ModelChoiceTests(unittest.TestCase):
    RAW = serialize_providers([
        AiProvider(id="gemini", name="Gemini", api_type=GEMINI, api_key="k", model="gemini-x"),
        AiProvider(id="openrouter", name="OpenRouter", api_type=OPENAI_COMPATIBLE, api_key="k",
                   base_url="https://openrouter.ai/api/v1", model="openai/gpt-4o-mini"),
    ])

    def test_uses_the_provider_model_unless_overridden(self):
        with _settings(ai_providers=self.RAW, ai_extraction_provider="openrouter"):
            provider, model, key = ai_providers.model_choice(config)
        self.assertEqual((provider.id, model, key), ("openrouter", "openai/gpt-4o-mini", None))
        with _settings(ai_providers=self.RAW, ai_extraction_provider="openrouter",
                       ai_extraction_model="google/gemini-3.8-flash"):
            provider, model, key = ai_providers.model_choice(config)
        self.assertEqual((model, key), ("google/gemini-3.8-flash", "ai_extraction_model"))

    def test_a_default_session_uses_the_override(self):
        with _settings(ai_providers=self.RAW, ai_extraction_provider="openrouter",
                       ai_extraction_model="cheap/model"):
            session = AiSession()
        self.assertEqual((session.provider.id, session.model), ("openrouter", "cheap/model"))


class ValidationTests(unittest.TestCase):
    def test_openai_compatible_needs_a_base_url(self):
        provider = AiProvider(id="x", name="X", api_type=OPENAI_COMPATIBLE,
                              api_key="k", model="m")
        with self.assertRaises(ProviderConfigError) as ctx:
            validate(provider)
        self.assertIn("base URL", str(ctx.exception))

    def test_a_local_openai_compatible_server_needs_no_key(self):
        """Ollama, LM Studio and vLLM do not issue API keys."""
        validate(AiProvider(id="x", name="X", api_type=OPENAI_COMPATIBLE,
                            base_url="http://localhost:11434/v1", model="llama3"))

    def test_hosted_providers_need_a_key(self):
        with self.assertRaises(ProviderConfigError):
            validate(AiProvider(id="x", name="X", api_type=OPENAI, model="m"))

    def test_a_model_name_is_always_required(self):
        with self.assertRaises(ProviderConfigError):
            validate(AiProvider(id="x", name="X", api_type=OPENAI, api_key="k"))

    def test_a_session_tolerates_a_missing_key(self):
        """So a half-configured instance still boots and says so in health."""
        AiSession(AiProvider(id="x", name="X", api_type=OPENAI, model="m"))


class DialectTests(unittest.TestCase):
    """Each API type asks for structured JSON the way that API expects."""

    def _session(self, provider, client):
        session = AiSession(provider)
        session._client = client
        return session

    def test_openai_uses_the_responses_api_text_format(self):
        client = Mock()
        client.responses.create.return_value = SimpleNamespace(output_text='{"ok": 1}')
        session = self._session(
            AiProvider(id="o", name="O", api_type=OPENAI, api_key="k", model="gpt-x"),
            client)

        result = session.complete_json(
            "sys", "user", schema_name="recipe", json_schema={"type": "object"})

        self.assertEqual(result, '{"ok": 1}')
        client.responses.create.assert_called_once_with(
            model="gpt-x",
            input=[
                {"role": "system", "content": "sys"},
                {"role": "user", "content": "user"},
            ],
            text={"format": {
                "type": "json_schema", "name": "recipe",
                "strict": True, "schema": {"type": "object"},
            }},
        )

    def test_openai_compatible_uses_chat_completions_with_response_format(self):
        client = Mock()
        client.chat.completions.create.return_value = SimpleNamespace(
            choices=[SimpleNamespace(message=SimpleNamespace(content='{"ok": 1}'))])
        session = self._session(
            AiProvider(id="or", name="OpenRouter", api_type=OPENAI_COMPATIBLE,
                       api_key="k", base_url="https://openrouter.ai/api/v1",
                       model="openai/gpt-4o-mini"),
            client)

        result = session.complete_json(
            "system prompt", "recipe input",
            schema_name="recipe", json_schema={"type": "object"})

        self.assertEqual(result, '{"ok": 1}')
        client.chat.completions.create.assert_called_once_with(
            model="openai/gpt-4o-mini",
            messages=[
                {"role": "system", "content": "system prompt"},
                {"role": "user", "content": "recipe input"},
            ],
            response_format={"type": "json_schema", "json_schema": {
                "name": "recipe", "strict": True, "schema": {"type": "object"},
            }},
        )

    def test_anthropic_reads_json_back_out_of_a_forced_tool_call(self):
        """Claude has no JSON-schema response format; a forced tool is the way."""
        client = Mock()
        client.messages.create.return_value = SimpleNamespace(content=[
            SimpleNamespace(type="tool_use", input={"ok": 1}),
        ])
        session = self._session(
            AiProvider(id="c", name="Claude", api_type=ANTHROPIC,
                       api_key="k", model="claude-sonnet-4-5"),
            client)

        result = session.complete_json(
            "sys", "user", schema_name="recipe", json_schema={"type": "object"})

        self.assertEqual(json.loads(result), {"ok": 1})
        kwargs = client.messages.create.call_args.kwargs
        self.assertEqual(kwargs["system"], "sys")
        self.assertEqual(kwargs["tool_choice"], {"type": "tool", "name": "recipe"})
        self.assertEqual(kwargs["tools"][0]["input_schema"], {"type": "object"})

    def test_anthropic_falls_back_to_text_when_no_tool_was_called(self):
        client = Mock()
        client.messages.create.return_value = SimpleNamespace(content=[
            SimpleNamespace(type="text", text='```json\n{"ok": 2}\n```'),
        ])
        session = self._session(
            AiProvider(id="c", name="Claude", api_type=ANTHROPIC,
                       api_key="k", model="claude-sonnet-4-5"),
            client)
        self.assertEqual(
            json.loads(session.complete_json("sys", "user")), {"ok": 2})

    def test_max_tokens_reaches_each_text_dialect(self):
        openai, compat, claude = Mock(), Mock(), Mock()
        openai.responses.create.return_value = SimpleNamespace(output_text='{"ok": 1}')
        compat.chat.completions.create.return_value = SimpleNamespace(
            choices=[SimpleNamespace(message=SimpleNamespace(content='{"ok": 1}'))])
        claude.messages.create.return_value = SimpleNamespace(content=[
            SimpleNamespace(type="tool_use", input={"ok": 1})])
        sessions = [
            (AiProvider(id="o", name="O", api_type=OPENAI, api_key="k", model="gpt-x"), openai),
            (AiProvider(id="r", name="R", api_type=OPENAI_COMPATIBLE, api_key="k",
                        base_url="https://example.test/v1", model="m"), compat),
            (AiProvider(id="c", name="C", api_type=ANTHROPIC, api_key="k", model="claude-x"), claude),
        ]
        for provider, client in sessions:
            self._session(provider, client).complete_json("sys", "user", max_tokens=300)
        self.assertEqual(openai.responses.create.call_args.kwargs["max_output_tokens"], 300)
        self.assertEqual(compat.chat.completions.create.call_args.kwargs["max_tokens"], 300)
        self.assertEqual(claude.messages.create.call_args.kwargs["max_tokens"], 300)

    def test_only_gemini_can_be_handed_a_whole_video(self):
        gemini = AiSession(AiProvider(id="g", name="G", api_type=GEMINI,
                                      api_key="k", model="gemini-2.5-flash"))
        openai = AiSession(AiProvider(id="o", name="O", api_type=OPENAI,
                                      api_key="k", model="gpt-x"))
        self.assertTrue(gemini.supports_video_upload)
        self.assertFalse(openai.supports_video_upload)
        with self.assertRaises(ProviderConfigError):
            openai.complete_json_with_video("prompt", "/tmp/nope.mp4")


_ECHO_TOOLS = [{
    "name": "echo",
    "description": "Echo x back.",
    "input_schema": {
        "type": "object",
        "properties": {"x": {"type": "string"}},
        "required": ["x"],
        "additionalProperties": False,
    },
}]


def _echo_handlers(seen):
    def _echo(args):
        seen.append(args)
        return {"seen": args.get("x")}
    return {"echo": _echo}


def _anthropic_tool_turn():
    return SimpleNamespace(content=[
        SimpleNamespace(type="tool_use", id="t1", name="echo", input={"x": "1"}),
    ])


def _openai_tool_turn():
    return SimpleNamespace(output=[
        SimpleNamespace(type="reasoning", id="r1"),
        SimpleNamespace(type="function_call", name="echo",
                        arguments='{"x": "1"}', call_id="c1"),
    ])


def _compatible_tool_turn():
    return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(
        content=None,
        tool_calls=[SimpleNamespace(
            id="c1", function=SimpleNamespace(name="echo", arguments='{"x": "1"}'))],
    ))])


def _gemini_tool_turn():
    return SimpleNamespace(
        function_calls=[SimpleNamespace(name="echo", args={"x": "1"}, id="f1")],
        candidates=[SimpleNamespace(content="MODEL_TURN")],
    )


class ToolLoopTests(unittest.TestCase):
    """run_tools: each dialect hands tool results back the way its API expects."""

    PROVIDERS = {
        ANTHROPIC: AiProvider(id="c", name="Claude", api_type=ANTHROPIC,
                              api_key="k", model="claude-sonnet-4-5"),
        OPENAI: AiProvider(id="o", name="O", api_type=OPENAI, api_key="k", model="gpt-x"),
        OPENAI_COMPATIBLE: AiProvider(id="or", name="OR", api_type=OPENAI_COMPATIBLE,
                                      api_key="k", base_url="https://gw.test/v1",
                                      model="some/model"),
        GEMINI: AiProvider(id="g", name="G", api_type=GEMINI,
                           api_key="k", model="gemini-2.5-flash"),
    }

    def _session(self, api_type):
        session = AiSession(self.PROVIDERS[api_type])
        session._client = Mock()
        return session

    def test_anthropic_returns_tool_results_as_a_user_turn(self):
        session = self._session(ANTHROPIC)
        create = session._client.messages.create
        create.side_effect = [
            _anthropic_tool_turn(),
            SimpleNamespace(content=[SimpleNamespace(type="text", text="done")]),
        ]
        seen = []

        records = session.run_tools("sys", "user", _ECHO_TOOLS, _echo_handlers(seen))

        self.assertEqual(records, [{"tool": "echo", "args": {"x": "1"}, "result": {"seen": "1"}}])
        self.assertEqual(create.call_count, 2)
        first = create.call_args_list[0].kwargs
        self.assertEqual(first["tools"], _ECHO_TOOLS)
        self.assertEqual(first["system"], "sys")
        self.assertNotIn("tool_choice", first)
        history = create.call_args_list[1].kwargs["messages"]
        self.assertEqual(history[1]["role"], "assistant")
        self.assertEqual(history[2]["role"], "user")
        self.assertEqual(history[2]["content"][0]["type"], "tool_result")
        self.assertEqual(history[2]["content"][0]["tool_use_id"], "t1")
        self.assertEqual(json.loads(history[2]["content"][0]["content"]), {"seen": "1"})

    def test_openai_sends_back_every_output_item_and_the_call_output(self):
        session = self._session(OPENAI)
        create = session._client.responses.create
        first_turn = _openai_tool_turn()
        create.side_effect = [first_turn, SimpleNamespace(output=[SimpleNamespace(type="message")])]
        seen = []

        records = session.run_tools("sys", "user", _ECHO_TOOLS, _echo_handlers(seen))

        self.assertEqual(seen, [{"x": "1"}])
        self.assertEqual(len(records), 1)
        spec = create.call_args_list[0].kwargs["tools"][0]
        self.assertEqual(spec["type"], "function")
        self.assertEqual(spec["name"], "echo")
        self.assertTrue(spec["strict"])
        self.assertEqual(spec["parameters"], _ECHO_TOOLS[0]["input_schema"])
        history = create.call_args_list[1].kwargs["input"]
        self.assertIn(first_turn.output[0], history)  # the reasoning item
        self.assertIn(first_turn.output[1], history)
        self.assertEqual(history[-1]["type"], "function_call_output")
        self.assertEqual(history[-1]["call_id"], "c1")
        self.assertEqual(json.loads(history[-1]["output"]), {"seen": "1"})

    def test_openai_compatible_uses_tool_messages(self):
        session = self._session(OPENAI_COMPATIBLE)
        create = session._client.chat.completions.create
        create.side_effect = [
            _compatible_tool_turn(),
            SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(
                content="done", tool_calls=None))]),
        ]
        seen = []

        records = session.run_tools("sys", "user", _ECHO_TOOLS, _echo_handlers(seen))

        self.assertEqual(len(records), 1)
        spec = create.call_args_list[0].kwargs["tools"][0]
        self.assertEqual(spec["type"], "function")
        self.assertEqual(spec["function"]["name"], "echo")
        history = create.call_args_list[1].kwargs["messages"]
        self.assertEqual(history[2]["role"], "assistant")
        self.assertEqual(history[2]["tool_calls"][0]["id"], "c1")
        self.assertEqual(history[3]["role"], "tool")
        self.assertEqual(history[3]["tool_call_id"], "c1")
        self.assertEqual(json.loads(history[3]["content"]), {"seen": "1"})

    def test_gemini_disables_automatic_calls_and_replies_with_function_responses(self):
        session = self._session(GEMINI)
        generate = session._client.models.generate_content
        generate.side_effect = [
            _gemini_tool_turn(),
            SimpleNamespace(function_calls=None, text="done"),
        ]
        seen = []

        records = session.run_tools("sys", "user", _ECHO_TOOLS, _echo_handlers(seen))

        self.assertEqual(len(records), 1)
        cfg = generate.call_args_list[0].kwargs["config"]
        self.assertTrue(cfg.automatic_function_calling.disable)
        self.assertIsNone(cfg.response_schema)
        self.assertEqual(cfg.system_instruction, "sys")
        declaration = cfg.tools[0].function_declarations[0]
        self.assertEqual(declaration.name, "echo")
        self.assertNotIn("additionalProperties", declaration.parameters_json_schema)
        history = generate.call_args_list[1].kwargs["contents"]
        self.assertEqual(history[1], "MODEL_TURN")
        response = history[2].parts[0].function_response
        self.assertEqual(response.id, "f1")
        self.assertEqual(response.name, "echo")
        self.assertEqual(response.response, {"seen": "1"})

    def test_every_dialect_stops_at_the_turn_cap(self):
        turns = {
            ANTHROPIC: ("messages.create", _anthropic_tool_turn),
            OPENAI: ("responses.create", _openai_tool_turn),
            OPENAI_COMPATIBLE: ("chat.completions.create", _compatible_tool_turn),
            GEMINI: ("models.generate_content", _gemini_tool_turn),
        }
        for api_type, (path, turn) in turns.items():
            with self.subTest(api_type=api_type):
                session = self._session(api_type)
                method = session._client
                for part in path.split("."):
                    method = getattr(method, part)
                method.side_effect = lambda **kwargs: turn()

                records = session.run_tools(
                    "sys", "user", _ECHO_TOOLS, _echo_handlers([]), max_turns=2)

                self.assertEqual(method.call_count, 2)
                self.assertEqual(len(records), 2)

    def test_an_unknown_tool_or_a_failing_handler_becomes_an_error_result(self):
        session = self._session(ANTHROPIC)
        session._client.messages.create.side_effect = [
            SimpleNamespace(content=[
                SimpleNamespace(type="tool_use", id="t1", name="nope", input={}),
                SimpleNamespace(type="tool_use", id="t2", name="echo", input={"x": "1"}),
            ]),
            SimpleNamespace(content=[]),
        ]

        def _boom(args):
            raise KeyError("secret detail")

        records = session.run_tools("sys", "user", _ECHO_TOOLS, {"echo": _boom})

        self.assertEqual(records[0]["result"], {"error": "unknown tool"})
        self.assertEqual(records[1]["result"], {"error": "KeyError"})

    def test_a_transient_error_retries_the_same_turn(self):
        session = self._session(ANTHROPIC)
        create = session._client.messages.create
        create.side_effect = [
            Exception("503 overloaded"),
            _anthropic_tool_turn(),
            SimpleNamespace(content=[]),
        ]
        with patch("llm_resilience.time.sleep"):
            records = session.run_tools("sys", "user", _ECHO_TOOLS, _echo_handlers([]))
        self.assertEqual(create.call_count, 3)
        self.assertEqual(len(records), 1)


    def test_a_tool_turn_never_falls_back_or_persists_a_model(self):
        failures = {
            ANTHROPIC: "messages.create",
            OPENAI: "responses.create",
            OPENAI_COMPATIBLE: "chat.completions.create",
            GEMINI: "models.generate_content",
        }
        for api_type, path in failures.items():
            for message in ("400 'tools' is not supported with this model",
                            "400 Item with id 'rs_abc' not found"):
                with self.subTest(api_type=api_type, message=message):
                    session = self._session(api_type)
                    model = session.model
                    method = session._client
                    for part in path.split("."):
                        method = getattr(method, part)
                    method.side_effect = Exception(message)
                    with patch.object(session, "_remember_model") as remember:
                        with self.assertRaises(Exception):
                            session.run_tools("sys", "user", _ECHO_TOOLS, _echo_handlers([]))
                    self.assertEqual(method.call_count, 1)
                    self.assertEqual(session.model, model)
                    remember.assert_not_called()

    def test_openai_answers_parallel_calls_in_order(self):
        session = self._session(OPENAI)
        create = session._client.responses.create
        create.side_effect = [
            SimpleNamespace(output=[
                SimpleNamespace(type="function_call", name="echo", arguments='{"x": "a"}', call_id="c1"),
                SimpleNamespace(type="function_call", name="echo", arguments='{"x": "b"}', call_id="c2"),
            ]),
            SimpleNamespace(output=[SimpleNamespace(type="message")]),
        ]
        records = session.run_tools("sys", "user", _ECHO_TOOLS, _echo_handlers([]))

        self.assertEqual([r["args"] for r in records], [{"x": "a"}, {"x": "b"}])
        outputs = [item for item in create.call_args_list[1].kwargs["input"]
                   if isinstance(item, dict) and item.get("type") == "function_call_output"]
        self.assertEqual([o["call_id"] for o in outputs], ["c1", "c2"])
        self.assertEqual([json.loads(o["output"]) for o in outputs], [{"seen": "a"}, {"seen": "b"}])

    def test_openai_compatible_answers_parallel_calls_in_order(self):
        session = self._session(OPENAI_COMPATIBLE)
        create = session._client.chat.completions.create
        create.side_effect = [
            SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(
                content=None,
                tool_calls=[
                    SimpleNamespace(id="c1", function=SimpleNamespace(name="echo", arguments='{"x": "a"}')),
                    SimpleNamespace(id="c2", function=SimpleNamespace(name="echo", arguments='{"x": "b"}')),
                ],
            ))]),
            SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(
                content="done", tool_calls=None))]),
        ]
        records = session.run_tools("sys", "user", _ECHO_TOOLS, _echo_handlers([]))

        self.assertEqual(len(records), 2)
        history = create.call_args_list[1].kwargs["messages"]
        self.assertEqual([c["id"] for c in history[2]["tool_calls"]], ["c1", "c2"])
        self.assertEqual([(m["role"], m["tool_call_id"]) for m in history[3:]],
                         [("tool", "c1"), ("tool", "c2")])
        self.assertEqual(json.loads(history[4]["content"]), {"seen": "b"})

    def test_gemini_answers_parallel_calls_with_their_ids(self):
        session = self._session(GEMINI)
        generate = session._client.models.generate_content
        generate.side_effect = [
            SimpleNamespace(
                function_calls=[SimpleNamespace(name="echo", args={"x": "a"}, id="f1"),
                                SimpleNamespace(name="echo", args={"x": "b"}, id="f2")],
                candidates=[SimpleNamespace(content="MODEL_TURN")],
            ),
            SimpleNamespace(function_calls=None, text="done"),
        ]
        records = session.run_tools("sys", "user", _ECHO_TOOLS, _echo_handlers([]))

        self.assertEqual(len(records), 2)
        parts = generate.call_args_list[1].kwargs["contents"][2].parts
        self.assertEqual([p.function_response.id for p in parts], ["f1", "f2"])
        self.assertEqual([p.function_response.response for p in parts],
                         [{"seen": "a"}, {"seen": "b"}])

    def test_anthropic_marks_error_results(self):
        session = self._session(ANTHROPIC)
        create = session._client.messages.create
        create.side_effect = [
            SimpleNamespace(content=[
                SimpleNamespace(type="tool_use", id="t1", name="nope", input={}),
                SimpleNamespace(type="tool_use", id="t2", name="echo", input={"x": "1"}),
            ]),
            SimpleNamespace(content=[]),
        ]
        session.run_tools("sys", "user", _ECHO_TOOLS, _echo_handlers([]))

        results = create.call_args_list[1].kwargs["messages"][2]["content"]
        self.assertTrue(results[0]["is_error"])
        self.assertNotIn("is_error", results[1])

    def test_anthropic_does_not_run_a_tool_use_cut_off_at_max_tokens(self):
        session = self._session(ANTHROPIC)
        create = session._client.messages.create
        create.return_value = SimpleNamespace(stop_reason="max_tokens", content=[
            SimpleNamespace(type="tool_use", id="t1", name="echo", input={"x": "1"}),
        ])
        seen = []
        records = session.run_tools("sys", "user", _ECHO_TOOLS, _echo_handlers(seen))

        self.assertEqual(create.call_count, 1)
        self.assertEqual((seen, records), ([], []))

    def test_records_stay_bounded_past_the_call_cap(self):
        session = self._session(ANTHROPIC)
        create = session._client.messages.create
        create.side_effect = [
            SimpleNamespace(content=[
                SimpleNamespace(type="tool_use", id=f"t{i}", name="echo", input={"x": str(i)})
                for i in range(50)
            ]),
            SimpleNamespace(content=[]),
        ]
        seen = []
        with self.assertLogs("ai_providers", level="INFO") as logs:
            records = session.run_tools(
                "sys", "user", _ECHO_TOOLS, _echo_handlers(seen), max_calls=40)

        self.assertEqual(len(seen), 40)
        self.assertEqual(len(records), 41)
        self.assertEqual(records[-1]["result"], {"error": "limit reached", "dropped": 10})
        self.assertEqual(len(logs.output), 41)
        results = create.call_args_list[1].kwargs["messages"][2]["content"]
        self.assertEqual(len(results), 50)
        self.assertEqual(json.loads(results[-1]["content"]), {"error": "limit reached"})

    def test_recorded_args_and_names_are_trimmed_text(self):
        session = self._session(ANTHROPIC)
        session._client.messages.create.side_effect = [
            SimpleNamespace(content=[
                SimpleNamespace(type="tool_use", id="t1", name="echo", input={
                    "x": {"deep": ["y" * 500] * 50}, "n": 3, "none": None,
                    **{f"k{i}": "v" for i in range(20)},
                }),
                SimpleNamespace(type="tool_use", id="t2", name="z" * 5000, input={}),
            ]),
            SimpleNamespace(content=[]),
        ]
        seen = []
        records = session.run_tools("sys", "user", _ECHO_TOOLS, _echo_handlers(seen))

        args = records[0]["args"]
        self.assertEqual(seen, [args])
        self.assertLessEqual(len(args), ai_providers._TOOL_ARG_KEYS)
        self.assertTrue(all(isinstance(v, str) for v in args.values()))
        self.assertEqual(len(args["x"]), ai_providers._TOOL_ARG_CHARS)
        self.assertEqual((args["n"], args["none"]), ("3", ""))
        self.assertEqual(len(records[1]["tool"]), ai_providers._TOOL_NAME_CHARS)
        self.assertEqual(records[1]["result"], {"error": "unknown tool"})


class ModelFallbackTests(unittest.TestCase):
    def test_a_working_model_is_written_back_to_its_own_provider(self):
        """Self-healing has to survive several providers sharing a dialect."""
        providers = [
            AiProvider(id="one", name="One", api_type=OPENAI, api_key="k",
                       model="gpt-retired"),
            AiProvider(id="two", name="Two", api_type=OPENAI, api_key="k",
                       model="gpt-untouched"),
        ]
        written = {}

        def _record(key, value):
            written[key] = value
            return True

        client = Mock()
        client.responses.create.side_effect = [
            Exception("404 model_not_found"),
            SimpleNamespace(output_text='{"ok": 1}'),
        ]

        session = AiSession(providers[0])
        session._client = client
        with patch.object(config, "_db_config",
                          {"ai_providers": serialize_providers(providers)}), \
             patch("config.set_config_value", _record), \
             patch.object(config, "reload", lambda: None):
            session.complete_json("sys", "user")

        saved = {p["id"]: p["model"] for p in json.loads(written["ai_providers"])}
        self.assertEqual(saved["one"], session.model)
        self.assertNotEqual(saved["one"], "gpt-retired")
        self.assertEqual(saved["two"], "gpt-untouched")


class ChefUsesTheConfiguredProviderTests(unittest.TestCase):
    def test_chef_speaks_whatever_dialect_the_provider_uses(self):
        from chef import Chef

        client = Mock()
        client.chat.completions.create.return_value = SimpleNamespace(
            choices=[SimpleNamespace(message=SimpleNamespace(content='{"ok": true}'))])
        registry = serialize_providers([
            AiProvider(id="gw", name="Gateway", api_type=OPENAI_COMPATIBLE,
                       api_key="k", base_url="https://gateway.test/v1",
                       model="some/model"),
        ])

        with patch.object(config, "_db_config", {"ai_providers": registry}):
            chef = Chef(source_url="https://example.com/recipe",
                        description="", transcription="")
            chef.session._client = client
            result = chef._call_llm("system prompt", "recipe input",
                                    schema_name="recipe",
                                    json_schema={"type": "object"})

        self.assertEqual(result, '{"ok": true}')
        self.assertEqual(
            client.chat.completions.create.call_args.kwargs["model"], "some/model")


if __name__ == "__main__":
    unittest.main()
