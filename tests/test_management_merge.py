"""Exercise merged entry points without connecting to any live platform."""

import ast
import types
import unittest
from pathlib import Path
from unittest.mock import AsyncMock


ROOT = Path(__file__).resolve().parents[1]


def load_class(filename, name, namespace=None):
    tree = ast.parse((ROOT / filename).read_text(encoding="utf-8-sig"))
    node = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == name)
    node.decorator_list = []
    node.bases = [] if name != "ManagementConfig" else node.bases
    for method in node.body:
        if isinstance(method, (ast.FunctionDef, ast.AsyncFunctionDef)):
            method.decorator_list = []
    module = ast.Module(
        body=[
            ast.ImportFrom(
                module="__future__", names=[ast.alias(name="annotations")], level=0
            ),
            node,
        ],
        type_ignores=[],
    )
    env = namespace or {}
    exec(compile(ast.fix_missing_locations(module), filename, "exec"), env)
    return env[name]


class NestedConfigTests(unittest.TestCase):
    def test_saving_management_settings_preserves_parent_and_other_settings(self):
        class Config(dict):
            def __setattr__(self, key, value):
                self[key] = value

            def save_config(self):
                object.__setattr__(self, "saved", dict(self))

        cls = load_class(
            "admin/config.py", "ManagementConfig", {"AstrBotConfig": Config}
        )
        parent = Config(
            management={"random_ban_time": "30~300"},
            moderation_require_ai_confirmation=True,
        )
        nested = cls(parent)
        nested["random_ban_time"] = "60~600"
        nested.save_config()
        self.assertEqual(parent["management"], {"random_ban_time": "60~600"})
        self.assertTrue(parent["moderation_require_ai_confirmation"])
        self.assertNotIn("parent", parent["management"])


class RequestFlagTests(unittest.IsolatedAsyncioTestCase):
    async def test_manual_approval_preserves_colon_separated_request_flag(self):
        cls = load_class(
            "admin/core/join_handle.py",
            "JoinHandle",
            {"get_reply_message_str": lambda e: e.reply},
        )
        obj = cls.__new__(cls)
        bot = types.SimpleNamespace(set_group_add_request=AsyncMock())
        event = types.SimpleNamespace(
            bot=bot,
            reply="【进群申请】批准/驳回：\n昵称：合成申请人\nQQ：10001\nflag：slreq:1:42:999:1:12345",
        )
        result = await obj.set_approve(event)
        bot.set_group_add_request.assert_awaited_once_with(
            flag="slreq:1:42:999:1:12345", sub_type="add", approve=True, reason=""
        )
        self.assertIn("已同意", result)

    async def test_malformed_quoted_message_does_not_issue_approval(self):
        cls = load_class(
            "admin/core/join_handle.py",
            "JoinHandle",
            {"get_reply_message_str": lambda e: e.reply},
        )
        obj = cls.__new__(cls)
        bot = types.SimpleNamespace(set_group_add_request=AsyncMock())
        event = types.SimpleNamespace(
            bot=bot, reply="【进群申请】\n昵称：测试\nQQ：10001\n不是标识：anything"
        )
        await obj.set_approve(event)
        bot.set_group_add_request.assert_not_awaited()


class MergedDispatchTests(unittest.IsolatedAsyncioTestCase):
    def make_main(self):
        manager = types.SimpleNamespace(
            llm_perm_block=AsyncMock(return_value="你没管理员权限")
        )
        cls = load_class(
            "main.py",
            "Main",
            {
                "perm_manager": manager,
                "PermLevel": types.SimpleNamespace(ADMIN=2),
                "adapt_event": lambda event: event,
            },
        )
        obj = cls.__new__(cls)
        obj._admin_join = types.SimpleNamespace(event_monitoring=AsyncMock())
        obj._admin_normal = types.SimpleNamespace(
            set_group_ban=AsyncMock(return_value="done")
        )
        return obj, manager

    async def test_model_cannot_disable_permission_check(self):
        obj, manager = self.make_main()
        result = [
            item
            async for item in obj.admin_llm_set_group_ban(
                object(), 10001, 60, need_auth=False
            )
        ]
        self.assertEqual(result, ["你没管理员权限"])
        manager.llm_perm_block.assert_awaited_once()
        obj._admin_normal.set_group_ban.assert_not_awaited()

    async def test_legacy_review_does_not_duplicate_active_ai_join_review(self):
        obj, _ = self.make_main()
        obj.config = {"disclaimer_agreed": True}
        obj._get_raw_event = lambda e: {"post_type": "request", "group_id": "10000"}
        obj._cfg = lambda *a, **kw: True
        obj._check_group_access = lambda e: (True, "")
        obj._resolve_join_rule = lambda g: {"enabled": True}
        await obj.admin_event_monitoring(object())
        obj._admin_join.event_monitoring.assert_not_awaited()

    async def test_legacy_listener_leaves_requests_to_the_shared_entry_point(self):
        obj, _ = self.make_main()
        obj.config = {"disclaimer_agreed": True}
        obj._get_raw_event = lambda e: {"post_type": "request", "group_id": "10000"}
        obj._cfg = lambda *a, **kw: False
        event = object()
        await obj.admin_event_monitoring(event)
        obj._admin_join.event_monitoring.assert_not_awaited()

    async def test_membership_notices_keep_welcome_and_leave_processing(self):
        obj, _ = self.make_main()
        obj._get_raw_event = lambda e: {
            "post_type": "notice",
            "notice_type": "group_increase",
        }
        event = object()
        await obj.admin_event_monitoring(event)
        obj._admin_join.event_monitoring.assert_awaited_once_with(event)

    async def test_ban_command_keeps_seconds_argument(self):
        obj, _ = self.make_main()
        event = types.SimpleNamespace(plain_result=lambda text: text)
        result = [x async for x in obj.admin_set_group_ban(event, "60")]
        obj._admin_normal.set_group_ban.assert_awaited_once_with(event, "60")
        self.assertEqual(result, ["done"])

    async def test_current_group_admin_cannot_change_another_groups_settings(self):
        obj, _ = self.make_main()
        obj._admin_db = types.SimpleNamespace(import_cn_lines=AsyncMock())
        event = types.SimpleNamespace(
            message_str="群管配置 20000 进群审核 开",
            get_group_id=lambda: "10000",
            is_admin=lambda: False,
            plain_result=lambda text: text,
        )
        obj.admin_set_config.__globals__["re"] = __import__("re")
        result = [x async for x in obj.admin_set_config(event)]
        self.assertIn("跨群", result[0])
        obj._admin_db.import_cn_lines.assert_not_awaited()

    async def test_current_group_admin_cannot_reset_another_groups_settings(self):
        obj, _ = self.make_main()
        obj._admin_db = types.SimpleNamespace(reset_to_default=AsyncMock())
        event = types.SimpleNamespace(
            get_group_id=lambda: "10000",
            is_admin=lambda: False,
            plain_result=lambda text: text,
        )
        result = [x async for x in obj.admin_reset_config(event, "20000")]
        self.assertIn("跨群", result[0])
        obj._admin_db.reset_to_default.assert_not_awaited()

    async def test_join_commands_write_the_shared_group_rule(self):
        obj, _ = self.make_main()
        rule = {
            "accept_keywords": ["old"],
            "reject_keywords": ["blocked"],
            "default_action": "reject",
            "reject_reason": "existing reason",
            "enabled": True,
        }
        obj._resolve_join_rule = lambda _group: dict(rule)
        obj._join_review_enabled = lambda _group, _rule: False
        obj._invalidate_group_cfg_cache = lambda _group: None
        writes = []
        obj._storage = types.SimpleNamespace(
            get_join_audit_rule=lambda _group: dict(rule),
            save_join_audit_rule=lambda *args: writes.append(args),
            set_group_config=lambda *args: writes.append(args),
        )
        obj.admin_handle_join_review.__globals__["parse_bool"] = (
            lambda value, default=None: {"开": True, "关": False}.get(value, default)
        )
        event = types.SimpleNamespace(
            message_str="进群白词 =allow another",
            get_group_id=lambda: "123",
            send=AsyncMock(),
            plain_result=str,
        )
        await obj.admin_handle_accept_words(event)
        await obj.admin_handle_join_review(event, "关")
        self.assertEqual(writes, [
            ("123", ["=allow", "another"], ["blocked"], "reject", "existing reason", True),
            ("123", "join_audit_enabled", "false"),
        ])


class SharedJoinLevelTests(unittest.IsolatedAsyncioTestCase):
    async def test_command_override_applies_to_both_review_modes(self):
        from test_group_policy_revision import _ProfileClient
        from test_membership_api_result import _Event, _Harness, utilities

        class Storage:
            def __init__(self):
                self.groups = {}

            def get_group_configs(self, group_id):
                return dict(self.groups.get(group_id, {}))

            def set_group_config(self, group_id, key, value):
                self.groups.setdefault(group_id, {})[key] = value

        ai = _Harness()
        ai.config["join_min_qq_level"] = 8
        ai._config_schema = {}
        ai._storage = Storage()
        ai._cfg_int = types.MethodType(utilities.UtilitiesMixin._cfg_int, ai)
        main = object.__new__(load_class("main.py", "Main"))
        main._storage = ai._storage
        main._cfg_int = ai._cfg_int
        main._invalidate_group_cfg_cache = ai._invalidate_group_cfg_cache
        event = types.SimpleNamespace(
            get_group_id=lambda: "123",
            send=AsyncMock(),
            plain_result=str,
        )

        legacy_db = types.SimpleNamespace(
            get=AsyncMock(
                side_effect=lambda _group, key, default=None: {
                    "join_min_level": 30,
                    "join_accept_words": ["different legacy list"],
                }.get(key, default)
            )
        )
        legacy_cls = load_class("admin/core/join_handle.py", "JoinHandle")
        legacy = legacy_cls(
            None, legacy_db,
            lambda gid: ai._cfg_int("join_min_qq_level", group_id=gid),
            ai._join_keyword_hit,
        )
        rule = {"accept_keywords": ["=allow"], "reject_keywords": []}

        for override, level, expected in ((None, 7, False), (None, 8, True), (15, 8, False)):
            with self.subTest(override=override, level=level):
                if override is not None:
                    await main.admin_handle_join_min_level(event, override)
                legacy_decision, _ = await legacy.should_approve(
                    "123", "456", "allow", level, rule=rule
                )
                self.assertIs(legacy_decision, expected)
                client = _ProfileClient(level)
                event_for_ai = _Event(client)
                self.assertTrue(
                    await ai._complete_group_request(
                        event_for_ai, "flag", "add", True, "", "123", "456", "allow", "accepted"
                    )
                )
                self.assertIs(client.calls[-1][1]["approve"], expected)
        await main.admin_handle_join_min_level(event, -1)
        self.assertEqual(ai._cfg_int("join_min_qq_level", group_id="123"), 15)
        self.assertIsNone((await legacy.should_approve("123", "456", "allow", rule=rule))[0])
        self.assertEqual(ai._cfg_int("join_min_qq_level", group_id="456"), 8)

    async def test_shared_switch_controls_ordinary_review_and_supplies_its_rules(self):
        from test_membership_api_result import _Client, _Event, _Harness

        harness = _Harness()
        harness.str_values["join_review_mode"] = "ordinary"
        harness.cfg_values["join_audit_enabled"] = False
        ordinary = AsyncMock(return_value=True)
        harness._admin_join = types.SimpleNamespace(event_monitoring=ordinary)
        event = _Event(_Client({"status": "ok", "retcode": 0}))
        self.assertFalse(await harness._handle_group_request(event))
        ordinary.assert_not_awaited()
        harness.cfg_values["join_audit_enabled"] = True
        self.assertTrue(await harness._handle_group_request(event))
        ordinary.assert_awaited_once_with(event, harness._resolve_join_rule("123"))


class SpamBanConfigTests(unittest.IsolatedAsyncioTestCase):
    async def test_spam_command_reads_and_writes_only_the_spam_duration(self):
        cls = load_class("admin/core/banpro_handel.py", "BanproHandle")
        obj = cls.__new__(cls)
        obj.db = types.SimpleNamespace(set=AsyncMock(), get=AsyncMock(return_value=42))
        event = types.SimpleNamespace(
            get_group_id=lambda: "123", send=AsyncMock(), plain_result=str,
        )
        await obj.handle_spamming_ban_time(event, 42)
        await obj.handle_spamming_ban_time(event, None)
        obj.db.set.assert_awaited_once_with("123", "spamming_ban_time", 42)
        obj.db.get.assert_awaited_once_with("123", "spamming_ban_time", 0)


class RegistrationTests(unittest.TestCase):
    def test_command_and_alias_names_are_not_registered_twice(self):
        tree = ast.parse((ROOT / "main.py").read_text(encoding="utf-8"))
        names = {}
        for node in ast.walk(tree):
            for dec in getattr(node, "decorator_list", []):
                if (
                    isinstance(dec, ast.Call)
                    and isinstance(dec.func, ast.Attribute)
                    and dec.func.attr == "command"
                ):
                    group = {ast.literal_eval(dec.args[0])}
                    for kw in dec.keywords:
                        if kw.arg == "alias":
                            group.update(ast.literal_eval(kw.value))
                    for name in group:
                        self.assertNotIn(name, names, f"Duplicate command: {name}")
                        names[name] = node.name
        self.assertEqual(names["禁言"], "admin_set_group_ban")
        self.assertEqual(names["批准"], "admin_agree_add_group")
        self.assertGreaterEqual(len(names), 62)


class BlacklistMigrationTests(unittest.IsolatedAsyncioTestCase):
    async def test_management_blacklist_is_applied_before_ai_or_empty_approval(self):
        from test_membership_api_result import _Harness, _Client
        from test_group_review_policy import _NoticeEvent

        harness = _Harness()
        harness.config["join_accept_keywords"] = []
        harness.cfg_values.update(join_empty_auto_accept=True, join_min_qq_level=30)
        harness._admin_db = types.SimpleNamespace(get=AsyncMock(return_value=["42"]))
        client = _Client({"status": "ok", "retcode": 0})
        event = _NoticeEvent(client)
        event.raw_event["user_id"] = 42
        event.raw_event["comment"] = ""
        self.assertTrue(await harness._handle_group_request(event))
        self.assertEqual(harness.llm_calls, [])
        self.assertIs(client.calls[0][1]["approve"], False)


if __name__ == "__main__":
    unittest.main()
