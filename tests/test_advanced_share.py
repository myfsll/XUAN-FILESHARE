"""End-to-end offline FileShare scenarios against real SQLite and mocked Telegram."""
import asyncio
import os
import sqlite3
import tempfile
import unittest
from contextlib import closing
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, patch

from telegram.error import BadRequest, TimedOut, Forbidden, RetryAfter
from telegram.ext import ApplicationHandlerStop

import bot
import codex_fileshare as codec
import rich_text_engine
import set_txt
import share_commands as commands
import share_delivery as delivery
import share_store as store
import sin_batch
import sin_fileshare_db as db
import sin_runtime


class Advanced(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        folder = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.object(db, "DB_PATH", os.path.join(folder, "copy.sqlite")))
        self.enterContext(patch.object(bot, "ADMIN_IDS", {77}))
        self.enterContext(patch.object(bot, "CHANNEL_ID", -1234))
        self.enterContext(patch.object(bot, "BOT_USERNAME", "offline_bot"))
        self.enterContext(patch.object(sin_runtime, "_windows", sin_runtime.OrderedDict()))
        db.init_db()
        db.save_file("old", "doc", "document", "caption", owner_id=42)
        self.msg = NS(message_id=4, chat_id=42, reply_text=AsyncMock(), delete=AsyncMock(), text="")
        self.user = NS(id=42, first_name="A", username="user")
        self.u = NS(effective_message=self.msg, message=self.msg, effective_user=self.user,
                    effective_chat=NS(id=42, type="private"), callback_query=None)
        self.api = NS(send_document=AsyncMock(return_value=NS(message_id=98)), send_message=AsyncMock(),
                      delete_message=AsyncMock(), copy_message=AsyncMock(return_value=NS(message_id=99)))
        self.ctx = NS(user_data={}, bot=self.api, args=[])
        self.channel = bot.CHANNEL_ID

    def sql(self, sql, args=()):
        with db.connection() as c:
            return c.execute(sql, args).fetchall()

    async def start(self, code):
        self.ctx.args = [code]
        self.msg.message_id += 1
        await bot.start(self.u, self.ctx)

    async def cmd(self, text):
        self.msg.text = text
        self.ctx.args = text.split()[1:]
        await commands.command(self.u, self.ctx)

    async def approve(self, uid=42):
        nonce = self.ctx.user_data["share_confirm"][0]
        q = NS(message=self.msg, from_user=NS(id=uid), answer=AsyncMock(), edit_message_text=AsyncMock(),
               data="share:y:" + nonce)
        self.u.callback_query = q
        await commands.confirm(self.u, self.ctx)
        self.u.callback_query = None
        return q

    async def secret(self, text):
        self.msg.text = text
        with self.assertRaises(ApplicationHandlerStop):
            await sin_runtime.guard(self.u, self.ctx)

    def link(self, code="old"):
        return store.resolve(code, self.channel)

    async def test_permanent_reuse_revoke_restore_and_ownership(self):
        await self.start("old")
        await self.start("old")
        self.assertEqual(self.link()["hits"], 2)
        await self.cmd("/revoke old")
        await self.approve(99)
        self.assertEqual(self.link()["revoked"], 0)
        await self.approve()
        await self.start("old")
        self.assertEqual(self.api.send_document.await_count, 2)
        await self.cmd("/restore old")
        await self.approve()
        await self.start("old")
        self.assertEqual(self.link()["hits"], 3)
        self.assertEqual(len(self.sql("SELECT * FROM share_audit")), 2)
        with self.assertRaises(store.Denied):
            store.change("old", 24, 2, "revoke", 1)
        for cmd in commands.REPORTS:
            await self.cmd("/"+cmd)
            self.assertEqual(self.msg.reply_text.await_args.args[0], store.DENIED)

    async def test_expired_after_subscribe(self):
        await self.cmd("/setexpire old 10m")
        await self.approve()
        with patch.object(bot, "subscription_gate", AsyncMock(side_effect=[False, True])):
            await self.start("old")
            self.u.callback_query = NS(answer=AsyncMock(), message=self.msg, from_user=self.user)
            with patch.object(store, "now", return_value=self.link()["expires"]):
                await bot.check_subscription_callback(self.u, self.ctx)
        self.assertEqual(self.msg.reply_text.await_args.args[0], store.EXPIRED)
        self.api.send_document.assert_not_awaited()
        self.assertFalse(self.sql("SELECT * FROM share_sessions"))

    async def test_password_and_cooldown_recheck_membership(self):
        secret = "test-secret-🔥"
        await self.cmd("/setpassword old")
        await self.secret(secret)
        self.assertNotIn(secret, repr(self.ctx.user_data))
        await self.approve()
        await self.start("old")
        await self.secret("incorrect")
        self.api.send_document.assert_not_awaited()
        with patch.object(bot, "subscription_gate", AsyncMock(return_value=False)) as gate:
            await self.secret(secret)
            gate.assert_awaited_once()
        self.api.send_document.assert_not_awaited()
        await self.start("old")
        await self.secret(secret)
        self.api.send_document.assert_awaited_once()
        self.assertNotIn("share_input", self.ctx.user_data)
        await self.start("old")
        for _ in range(4):
            await self.secret("incorrect")
        self.assertNotIn("share_input", self.ctx.user_data)
        db.init_db()
        with self.assertRaises(store.Denied):
            commands.cooldown(42, "old")
        commands.cooldown(43, "old")
        self.assertEqual(self.msg.delete.await_count, 8)
        self.assertNotIn(secret, repr(self.link()))
        self.assertNotIn(str(self.link()["digest"]), commands.info(self.link()))
        await self.cmd("/removepassword old")
        await self.approve()
        self.assertIsNone(self.link()["digest"])

    async def test_concurrent_limit_and_release(self):
        store.change("old",42,0,"setlimit",1)
        def reserve(i):
            try:
                return store.reserve("old", i, "req", 1, self.channel)
            except store.Denied:
                return None
        results = await asyncio.gather(*(asyncio.to_thread(reserve, i) for i in range(1,17)))
        winners = list(filter(bool,results))
        self.assertEqual(len(winners),1)
        store.release(winners[0])
        self.api.send_document.side_effect = [Forbidden("blocked"), NS(message_id=55)]
        for _ in range(3):
            await self.start("old")
        self.assertEqual(self.api.send_document.await_count,2)
        self.assertEqual(self.link()["hits"],1)

    async def test_partial_batch_resume_only_failed_once(self):
        db.save_file("two","second","document",None)
        db.save_batch("B", "b_test", 42, ["old","two"])
        store.change("b_test",42,0,"setlimit",1)
        self.api.send_document.side_effect = [NS(message_id=10), BadRequest("missing"), NS(message_id=11)]
        with patch.object(delivery.asyncio, "sleep", AsyncMock()):
            await self.start("b_test")
            sid = self.sql("SELECT sid FROM share_sessions")[0][0]
            self.assertEqual([e["state"] for e in delivery.items(sid)], ["DELIVERED","FAILED"])
            store.recover()
            await self.cmd("/resume "+sid)
            await self.cmd("/resume "+sid)
            await self.start("b_test")
        self.assertEqual([c.kwargs["document"] for c in self.api.send_document.await_args_list],
                         ["doc","second","second"])
        self.assertEqual(self.link("b_test")["hits"], 1)
        self.assertEqual(db.get_batch("B")["access_count"], 1)
        self.assertEqual(len(self.sql("SELECT * FROM pending_deletions")),2)
        self.assertIn("Berhasil 2", commands.report("filestats",[]))
        self.assertIn("second", db.get_file("two")["file_id"])
        self.assertIn("two",commands.report("topfiles",[]))
        self.assertIn("b_test",commands.report("ownerfiles",["42"]))

    async def test_retry_after_and_timeout(self):
        self.api.send_document.side_effect = [RetryAfter(1), NS(message_id=50), TimedOut()]
        await self.start("old")
        await self.start("old")
        self.assertEqual([tuple(r) for r in self.sql("SELECT state,attempts FROM delivery_events ORDER BY id")],
                         [("DELIVERED",2),("UNKNOWN",1)])
        self.assertIn("UNKNOWN", commands.report("deliveries",[]))
        self.assertEqual(self.link()["hits"],1)

    async def test_interrupted_session_and_provenance(self):
        store.change("old",42,0,"setlimit",1)
        sid = store.reserve("old",42,"req",1,self.channel)
        store.claim(sid,42,"old",1,self.channel,0)
        store.recover()
        await self.cmd("/resume "+sid)
        await self.start("old")
        self.api.send_document.assert_not_awaited()
        self.assertEqual(delivery.items(sid)[0]["state"], "UNKNOWN")
        self.sql("INSERT INTO pending_deletions(chat_id,message_id,due) VALUES(42,12,0)")
        sin_runtime.schedule(-1234,99,0)
        db.init_db()
        await sin_runtime.delete_due(self.api)
        self.api.delete_message.assert_not_awaited()

    async def test_private_media_caption_copy_and_legacy_aliases(self):
        media = NS(file_id="test", file_name="clip", file_size=123)
        self.msg.video = media
        self.msg.forward = AsyncMock(return_value=NS(video=media, caption="🔥",message_id=15,
                                                     caption_entities=[{"type":"custom_emoji"}]))
        with patch.object(bot, "ADMIN_IDS",{42}):
            self.u.effective_chat.type = "group"
            await bot.handle_upload(self.u,self.ctx)
            self.msg.forward.assert_not_awaited()
            self.u.effective_chat.type = "private"
            await bot.handle_upload(self.u,self.ctx)
        code = self.sql("SELECT code FROM shared_files WHERE storage_message_id=15")[0][0]
        self.assertLessEqual(len(code),64)
        await self.start(code)
        self.api.copy_message.assert_awaited_once_with(chat_id=42,from_chat_id=-1234,message_id=15,
                                                       protect_content=False)
        await self.start(codec.build_message_link(15,self.channel))
        await self.start(codec.build_range_link(14,16,self.channel))
        self.assertEqual(self.api.copy_message.await_count,1)
        db.save_file("legacy","v","video",None,42,storage_message_id=19,storage_chat_id=self.channel)
        alias = codec.build_message_link(19,self.channel)
        await self.start(alias)
        store.change("legacy",42,0,"revoke",1)
        await self.start(alias)
        await self.start(codec.build_range_link(20,19,self.channel))
        self.assertEqual(self.api.copy_message.await_count,2)

    def test_utf16_caption_and_message_entities_round_trip(self):
        block = {"text":"{NAME}🔥","entities":[{"type":"custom_emoji","custom_emoji_id":"987",
                  "offset":6,"length":2}], "caption":"{NAME}🔥","caption_entities":[
                  {"type":"bold","offset":0,"length":8}]}
        payload = {"blocks":[block]}
        set_txt.set_native_rich_message("welcome",payload)
        db.init_db()
        result = rich_text_engine.render_rich_message(set_txt.get_native_rich_message("welcome"),
                                                      {"NAME":"A😀"})["blocks"][0]
        self.assertEqual(result["entities"][0]["offset"],3)
        self.assertEqual(result["entities"][0]["custom_emoji_id"],"987")
        self.assertEqual(result["caption_entities"][0]["length"],5)
        self.assertEqual(set_txt.get_native_rich_message("welcome"),payload)

    def test_pre_upgrade_backup_and_repeat_migration(self):
        db.DB_PATH += ".legacy"
        self.sql("CREATE TABLE settings(key TEXT PRIMARY KEY,value TEXT,updated_at TEXT)")
        self.sql("INSERT INTO settings VALUES('txt_rich_welcome',?,CURRENT_TIMESTAMP)", ('{"blocks":[]}',))
        path = db.backup_before_upgrade()
        db.init_db()
        db.init_db()
        with closing(sqlite3.connect(path)) as backup:
            self.assertEqual(backup.execute("SELECT value FROM settings").fetchone()[0],'{"blocks":[]}')
            self.assertFalse(backup.execute("SELECT 1 FROM sqlite_master WHERE name='share_links'").fetchone())
        self.assertIsNone(db.backup_before_upgrade())
        self.assertEqual(set_txt.get_native_rich_message("welcome"),{"blocks":[]})

    async def test_batch_policy_on_migrated_source_and_resume(self):
        db.save_file("stored","v","video",None,42,storage_message_id=28,storage_chat_id=self.channel)
        db.save_batch("B1","b_migrated",42,["stored"])
        sid = store.reserve("b_migrated",42,"test",0,self.channel)
        store.recover()
        await self.cmd("/resume")
        self.assertIn(sid, self.msg.reply_text.await_args.args[0])
        store.change("b_migrated",42,0,"revoke",1)
        await self.cmd("/resume "+sid)
        await self.start(codec.build_message_link(28,self.channel))
        await self.start(codec.build_range_link(27,29,self.channel))
        self.api.copy_message.assert_not_awaited()
        store.change("b_migrated",42,1,"restore",0)
        await self.cmd("/resume "+sid)
        self.api.copy_message.assert_awaited_once()

    async def test_no_replay_after_password_or_duplicate_update(self):
        await self.start("old")
        await bot.start(self.u,self.ctx)
        self.api.send_document.assert_awaited_once()
        await self.cmd("/setpassword old")
        await self.secret("very private")
        await self.approve()
        await self.start("old")
        store.change("old",42,1,"revoke",1)
        await self.secret("very private")
        self.api.send_document.assert_awaited_once()
        self.assertNotIn("share_input",self.ctx.user_data)

    async def test_limits_expiry_and_invalid_values(self):
        for value in ("-1","0","1.5","1e6"):
            await self.cmd("/setlimit old "+value)
            self.assertNotIn("share_confirm",self.ctx.user_data)
        for value in commands.DURATIONS:
            with patch.object(store,"now",return_value=1000):
                await self.cmd("/setexpire old "+value)
                await self.approve()
            seconds = commands.DURATIONS[value]
            self.assertEqual(self.link()["expires"],1000+seconds if seconds else None)
        await self.cmd("/setlimit old 1")
        await self.approve()
        await self.start("old")
        await self.start("old")
        self.api.send_document.assert_awaited_once()
        await self.cmd("/setlimit old unlimited")
        await self.approve()
        await self.start("old")
        self.assertEqual(self.api.send_document.await_count,2)

    async def test_expired_draft_and_unregistered_deletion(self):
        await self.cmd("/setpassword old")
        with patch.object(store, "now", return_value=store.now()+301):
            commands.expire_drafts()
        self.assertNotIn("share_input", self.ctx.user_data)
        sin_runtime.schedule(42, 123, 0)
        await sin_runtime.delete_due(self.api)
        self.api.delete_message.assert_not_awaited()

    async def test_batch_capture_finish_and_delivery(self):
        self.msg.document = NS(file_id="doc", file_size=13, file_name="a.pdf")
        self.msg.forward = AsyncMock(return_value=NS(document=self.msg.document, caption="hello",message_id=31))
        with patch.object(bot, "ADMIN_IDS", {42}):
            await bot.createbatch(self.u, self.ctx)
            await bot.handle_upload(self.u, self.ctx)
            item = self.ctx.user_data["sin_batch_upload"]["codes"][0]
            self.u.callback_query = NS(message=self.msg, from_user=self.user, answer=AsyncMock(),
                                       edit_message_text=AsyncMock(), data="sin_batch_finish")
            await bot.batch_upload_callback(self.u, self.ctx)
            self.u.callback_query = None
        code = self.sql("SELECT token FROM batches")[0][0]
        await self.start(item)
        await self.start(codec.build_message_link(31, self.channel))
        self.api.copy_message.assert_not_awaited()
        await self.start(code)
        self.api.copy_message.assert_awaited_once()
