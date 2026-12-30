"""XUAN Cashback Wallet: persistent wallet, immutable ledger and admin/user commands."""
import html
import logging
from datetime import datetime, timedelta, timezone
from telegram import InlineKeyboardMarkup
from premium_emoji import PremiumInlineKeyboardButton as InlineKeyboardButton
from telegram.ext import CommandHandler, CallbackQueryHandler, MessageHandler, filters
import sin_fileshare_db as db

log = logging.getLogger("xuan-cashback")
PREFIX = "xcash:"
DEFAULTS = {"enabled":"OFF","use_enabled":"ON","kind":"PERCENTAGE","rate":"0","fixed":"0",
            "minimum_purchase":"0","maximum_per_order":"0","minimum_balance":"0","expiry_days":"0"}

def init_db():
    with db.connection() as c:
        c.execute("""CREATE TABLE IF NOT EXISTS cashback_wallets(
            user_id INTEGER PRIMARY KEY, balance INTEGER NOT NULL DEFAULT 0 CHECK(balance>=0),
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)""")
        c.execute("""CREATE TABLE IF NOT EXISTS cashback_ledger(
            transaction_id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER NOT NULL,
            order_id TEXT, kind TEXT NOT NULL, amount INTEGER NOT NULL CHECK(amount>=0),
            balance_before INTEGER NOT NULL, balance_after INTEGER NOT NULL,
            description TEXT NOT NULL DEFAULT '', admin_id INTEGER,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)""")
        c.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_cashback_earned_order ON cashback_ledger(order_id) WHERE order_id IS NOT NULL AND kind='EARNED'")
        c.execute("CREATE INDEX IF NOT EXISTS idx_cashback_user_history ON cashback_ledger(user_id,transaction_id DESC)")
        c.execute("""CREATE TABLE IF NOT EXISTS cashback_reservations(
            order_id TEXT PRIMARY KEY, user_id INTEGER NOT NULL, amount INTEGER NOT NULL,
            state TEXT NOT NULL DEFAULT 'RESERVED', created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)""")
        for k,v in DEFAULTS.items():
            c.execute("INSERT OR IGNORE INTO settings(key,value) VALUES(?,?)",("cashback_"+k,v))

def setting(k):
    return db.get_setting("cashback_"+k, DEFAULTS[k])

def configure(k,v):
    if k not in DEFAULTS: raise ValueError("Pengaturan tidak dikenal.")
    db.set_setting("cashback_"+k,str(v))

def _wallet(c, uid):
    c.execute("INSERT OR IGNORE INTO cashback_wallets(user_id) VALUES(?)",(int(uid),))
    return c.execute("SELECT balance FROM cashback_wallets WHERE user_id=?",(int(uid),)).fetchone()["balance"]

def balance(uid):
    with db.connection() as c: return int(_wallet(c,uid))

def stats():
    with db.connection() as c:
        return dict(c.execute("""SELECT
          COALESCE(SUM(CASE WHEN kind='EARNED' THEN amount ELSE 0 END),0) earned,
          COALESCE(SUM(CASE WHEN kind='USED' THEN amount ELSE 0 END),0) used,
          COALESCE(SUM(CASE WHEN kind='ADMIN_ADD' THEN amount ELSE 0 END),0) added,
          COALESCE(SUM(CASE WHEN kind='ADMIN_DEDUCT' THEN amount ELSE 0 END),0) deducted,
          COUNT(DISTINCT user_id) users FROM cashback_ledger""").fetchone())

def history(uid, limit=12):
    with db.connection() as c:
        return [dict(r) for r in c.execute("SELECT * FROM cashback_ledger WHERE user_id=? ORDER BY transaction_id DESC LIMIT ?",(int(uid),int(limit))).fetchall()]

def admin_history(limit=15):
    with db.connection() as c:
        return [dict(r) for r in c.execute("SELECT * FROM cashback_ledger ORDER BY transaction_id DESC LIMIT ?",(int(limit),)).fetchall()]

def manual_change(admin_id, uid, amount, kind, reason):
    amount=int(amount); uid=int(uid); reason=str(reason).strip()
    if uid<=0 or amount<=0 or amount>1_000_000_000: raise ValueError("User ID dan nominal harus positif dan valid.")
    if kind not in {"ADMIN_ADD","ADMIN_DEDUCT"}: raise ValueError("Jenis perubahan tidak valid.")
    if not reason: raise ValueError("Alasan perubahan wajib diisi.")
    with db.connection() as c:
        before=int(_wallet(c,uid))
        if kind=="ADMIN_DEDUCT" and before<amount: raise ValueError("Saldo pengguna tidak mencukupi.")
        after=before+amount if kind=="ADMIN_ADD" else before-amount
        c.execute("UPDATE cashback_wallets SET balance=?,updated_at=CURRENT_TIMESTAMP WHERE user_id=?",(after,uid))
        c.execute("""INSERT INTO cashback_ledger(user_id,kind,amount,balance_before,balance_after,description,admin_id)
                     VALUES(?,?,?,?,?,?,?)""",(uid,kind,amount,before,after,reason,int(admin_id)))
    return before,after

def calculate_earned(base_amount):
    if setting("enabled")!="ON": return 0
    base=int(base_amount)
    if base<int(setting("minimum_purchase")): return 0
    if setting("kind")=="FIXED": value=int(setting("fixed"))
    else: value=(base*int(setting("rate")))//100
    cap=int(setting("maximum_per_order"))
    if cap>0: value=min(value,cap)
    return max(0,value)

def apply_earned(order_id):
    """Called only from a successful verified payment transition; order ID makes it idempotent."""
    import sin_district
    order=sin_district.get_order(order_id)
    if not order or order["status"] not in {"paid","preparing","delivering","delivery_failed","completed"}:
        return 0,None
    amount=calculate_earned(int(order["total"]))
    if amount<=0: return 0,balance(order["user_id"])
    uid=int(order["user_id"])
    with db.connection() as c:
        exists=c.execute("SELECT 1 FROM cashback_ledger WHERE order_id=? AND kind='EARNED'",(str(order_id),)).fetchone()
        if exists: return 0,int(_wallet(c,uid))
        before=int(_wallet(c,uid)); after=before+amount
        c.execute("UPDATE cashback_wallets SET balance=?,updated_at=CURRENT_TIMESTAMP WHERE user_id=?",(after,uid))
        c.execute("""INSERT INTO cashback_ledger(user_id,order_id,kind,amount,balance_before,balance_after,description)
                     VALUES(?,?,'EARNED',?,?,?,?)""",(uid,str(order_id),amount,before,after,"Cashback transaksi VIP terverifikasi"))
    return amount,after

def reserve(order_id, uid, amount):
    amount=int(amount)
    if amount<=0: return 0
    if setting("enabled")!="ON" or setting("use_enabled")!="ON": raise ValueError("Penggunaan cashback sedang tidak tersedia.")
    with db.connection() as c:
        if c.execute("SELECT 1 FROM cashback_reservations WHERE order_id=?",(str(order_id),)).fetchone():
            raise ValueError("Reservasi cashback untuk order ini sudah ada.")
        current=int(_wallet(c,uid))
        if current<int(setting("minimum_balance")) or current<amount: raise ValueError("Saldo cashback tidak mencukupi.")
        c.execute("UPDATE cashback_wallets SET balance=balance-?,updated_at=CURRENT_TIMESTAMP WHERE user_id=? AND balance>=?",(amount,int(uid),amount))
        if c.execute("SELECT changes()").fetchone()[0]!=1: raise ValueError("Saldo cashback berubah. Silakan ulangi checkout.")
        c.execute("INSERT INTO cashback_reservations(order_id,user_id,amount) VALUES(?,?,?)",(str(order_id),int(uid),amount))
    return amount

def finalize_reservation(order_id):
    with db.connection() as c:
        r=c.execute("SELECT * FROM cashback_reservations WHERE order_id=? AND state='RESERVED'",(str(order_id),)).fetchone()
        if not r: return None
        before=int(_wallet(c,r["user_id"])); after=before
        c.execute("INSERT INTO cashback_ledger(user_id,order_id,kind,amount,balance_before,balance_after,description) VALUES(?,?,'USED',?,?,?,?)",
                  (r["user_id"],str(order_id),r["amount"],before,after,"Cashback digunakan pada pembayaran VIP"))
        c.execute("UPDATE cashback_reservations SET state='USED' WHERE order_id=?",(str(order_id),))
        return int(r["amount"]),after

def release_reservation(order_id, reason="Order gagal atau kedaluwarsa"):
    with db.connection() as c:
        r=c.execute("SELECT * FROM cashback_reservations WHERE order_id=? AND state='RESERVED'",(str(order_id),)).fetchone()
        if not r: return False
        before=int(_wallet(c,r["user_id"])); after=before+int(r["amount"])
        c.execute("UPDATE cashback_wallets SET balance=?,updated_at=CURRENT_TIMESTAMP WHERE user_id=?",(after,r["user_id"]))
        c.execute("INSERT INTO cashback_ledger(user_id,order_id,kind,amount,balance_before,balance_after,description) VALUES(?,?,'REFUND_REVERSAL',?,?,?,?)",
                  (r["user_id"],str(order_id),r["amount"],before,after,reason))
        c.execute("UPDATE cashback_reservations SET state='RELEASED' WHERE order_id=?",(str(order_id),))
        return True

def _admin(update):
    import bot
    return bool(update.effective_user and update.effective_user.id in bot.ADMIN_IDS)

def _private(update):
    return bool(update.effective_chat and update.effective_chat.type=="private")

def _money(n): return "Rp"+format(int(n),",").replace(",", ".")

async def mycashback(update,context):
    u=update.effective_user; amount=balance(u.id)
    name=html.escape(" ".join(x for x in [u.first_name,u.last_name] if x) or "Pengguna")
    await update.effective_message.reply_text(
      f"👛 <b>XUAN CASHBACK WALLET</b>\n\n👤 Pemilik: {name}\n🆔 User ID: <code>{u.id}</code>\n\n💰 Saldo Cashback: <b>{_money(amount)}</b>\n\n📌 Saldo ini merupakan uang virtual yang hanya dapat digunakan untuk potongan pembelian VIP berikutnya.\n\n🔐 Tidak dapat dicairkan atau ditransfer.",
      parse_mode="HTML")

async def cashback_info(update,context):
    status="AKTIF" if setting("enabled")=="ON" else "NONAKTIF"
    kind=setting("kind")
    rate=f"{setting('rate')}%" if kind=="PERCENTAGE" else _money(setting("fixed"))
    text=f"👛 <b>XUAN CASHBACK WALLET</b>\nStatus: <b>{status}</b>\nJenis: {html.escape(kind)}\nNilai: {rate}\nMinimal pembelian: {_money(setting('minimum_purchase'))}\nMaksimal cashback: {_money(setting('maximum_per_order')) if int(setting('maximum_per_order')) else 'Tidak dibatasi'}\n\nCashback adalah saldo virtual non-tunai untuk potongan pembelian VIP di dalam bot. Tidak dapat dicairkan atau ditransfer."
    await update.effective_message.reply_text(text,parse_mode="HTML")

async def cashback_history_user(update,context):
    rows=history(update.effective_user.id)
    lines=["📜 <b>RIWAYAT CASHBACK</b>"]
    for r in rows:
        lines.append(f"#{r['transaction_id']} • {html.escape(r['kind'])} • {_money(r['amount'])} • {_money(r['balance_after'])}\n<code>{html.escape(r['created_at'])}</code>")
    await update.effective_message.reply_text("\n\n".join(lines) if rows else "Belum ada riwayat cashback.",parse_mode="HTML")

async def settings_cmd(update,context):
    if not _admin(update): return
    labels=[f"{k}: {setting(k)}" for k in DEFAULTS]
    await update.effective_message.reply_text("<b>👛 CASHBACK SETTINGS</b>\n"+"\n".join(labels)+"\n\n/setcashback <PERSEN> | /cashbackon | /cashbackoff",parse_mode="HTML")

async def enable_cmd(update,context):
    if _admin(update): configure("enabled","ON"); await update.effective_message.reply_text("Cashback berhasil diaktifkan.")

async def disable_cmd(update,context):
    if _admin(update): configure("enabled","OFF"); await update.effective_message.reply_text("Cashback berhasil dinonaktifkan.")

async def setrate_cmd(update,context):
    if not _admin(update): return
    if len(context.args)!=1 or not context.args[0].isdigit() or not 0<=int(context.args[0])<=100:
        await update.effective_message.reply_text("Format: /setcashback <PERSENTASE 0-100>"); return
    configure("kind","PERCENTAGE"); configure("rate",int(context.args[0]))
    await update.effective_message.reply_text(f"Cashback persentase diatur menjadi {int(context.args[0])}%.")

async def add_cmd(update,context):
    if not _admin(update): return
    if len(context.args)<3:
        await update.effective_message.reply_text("Format: /addcashback <USER_ID> <NOMINAL> <ALASAN>"); return
    try:
        before,after=manual_change(update.effective_user.id,int(context.args[0]),int(context.args[1]),"ADMIN_ADD"," ".join(context.args[2:]))
        await update.effective_message.reply_text(f"Cashback ditambahkan. Saldo: {_money(before)} → {_money(after)}.")
        try: await context.bot.send_message(int(context.args[0]),f"🎉 CASHBACK RECEIVED!\nKamu mendapatkan cashback {_money(int(context.args[1]))}.\nSaldo wallet sekarang: {_money(after)}.")
        except Exception: log.info("Could not notify cashback recipient",exc_info=True)
    except (ValueError,TypeError) as e: await update.effective_message.reply_text(html.escape(str(e)))

async def deduct_cmd(update,context):
    if not _admin(update): return
    if len(context.args)<3:
        await update.effective_message.reply_text("Format: /deductcashback <USER_ID> <NOMINAL> <ALASAN>"); return
    try:
        before,after=manual_change(update.effective_user.id,int(context.args[0]),int(context.args[1]),"ADMIN_DEDUCT"," ".join(context.args[2:]))
        await update.effective_message.reply_text(f"Saldo dikurangi. Saldo: {_money(before)} → {_money(after)}.")
    except (ValueError,TypeError) as e: await update.effective_message.reply_text(html.escape(str(e)))

async def user_cmd(update,context):
    if not _admin(update): return
    if len(context.args)!=1 or not context.args[0].isdigit():
        await update.effective_message.reply_text("Format: /cashbackuser <USER_ID>"); return
    await update.effective_message.reply_text(f"User {context.args[0]}: {_money(balance(int(context.args[0])))}")

async def stats_cmd(update,context):
    if not _admin(update): return
    s=stats()
    await update.effective_message.reply_text(f"<b>📊 CASHBACK STATISTICS</b>\nTotal diberikan: {_money(s['earned'])}\nTotal digunakan: {_money(s['used'])}\nAdmin add: {_money(s['added'])}\nAdmin deduct: {_money(s['deducted'])}\nPengguna wallet: {s['users']}",parse_mode="HTML")

async def admin_history_cmd(update,context):
    if not _admin(update): return
    rows=admin_history()
    lines=["<b>📜 CASHBACK HISTORY</b>"]
    for r in rows: lines.append(f"#{r['transaction_id']} user <code>{r['user_id']}</code> {r['kind']} {_money(r['amount'])} | {html.escape(r['created_at'])}")
    await update.effective_message.reply_text("\n".join(lines),parse_mode="HTML")

async def panel_callback(update,context):
    q=update.callback_query
    if not q or not q.data.startswith(PREFIX): return
    if not _admin(update) or not _private(update) or q.message.chat_id!=q.from_user.id:
        await q.answer("Admin private chat only.",show_alert=True); return
    await q.answer()
    action=q.data[len(PREFIX):]
    if action=="settings":
        await settings_cmd(update,context)
    elif action=="enable": await enable_cmd(update,context)
    elif action=="disable": await disable_cmd(update,context)
    elif action=="stats": await stats_cmd(update,context)
    elif action=="history": await admin_history_cmd(update,context)
    elif action=="rate":
        context.user_data["cashback_rate_input"]=True
        await q.message.reply_text("Kirim persentase cashback 0–100.")
    elif action in {"add","deduct","user"}:
        context.user_data["cashback_admin_input"]=action
        await q.message.reply_text("Kirim format: USER_ID NOMINAL ALASAN (untuk USER: USER_ID saja).")
    elif action=="back":
        await q.edit_message_text("BOT CONFIGURATION",reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("BACK",callback_data="xap:config")]]))

async def input_handler(update,context):
    if not _admin(update) or not _private(update): return
    if context.user_data.pop("cashback_rate_input",False):
        context.args=(update.effective_message.text or "").strip().split()
        await setrate_cmd(update,context); return
    action=context.user_data.pop("cashback_admin_input",None)
    if action:
        parts=(update.effective_message.text or "").strip().split(maxsplit=2)
        try:
            if action=="user":
                await update.effective_message.reply_text(f"Saldo user {parts[0]}: {_money(balance(int(parts[0])))}")
            elif len(parts)>=3:
                before,after=manual_change(update.effective_user.id,int(parts[0]),int(parts[1]),"ADMIN_ADD" if action=="add" else "ADMIN_DEDUCT",parts[2])
                await update.effective_message.reply_text(f"Saldo berubah: {_money(before)} → {_money(after)}")
            else: raise ValueError("Format tidak valid.")
        except Exception as e: await update.effective_message.reply_text(html.escape(str(e)))

def panel_keyboard():
    rows=[
      [InlineKeyboardButton("👛 CASHBACK SETTINGS",callback_data=PREFIX+"settings")],
      [InlineKeyboardButton("🟢 ENABLE CASHBACK",callback_data=PREFIX+"enable"),InlineKeyboardButton("🔴 DISABLE CASHBACK",callback_data=PREFIX+"disable")],
      [InlineKeyboardButton("📊 SET CASHBACK RATE",callback_data=PREFIX+"rate")],
      [InlineKeyboardButton("💰 ADD USER CASHBACK",callback_data=PREFIX+"add"),InlineKeyboardButton("➖ DEDUCT USER CASHBACK",callback_data=PREFIX+"deduct")],
      [InlineKeyboardButton("👤 USER CASHBACK BALANCE",callback_data=PREFIX+"user")],
      [InlineKeyboardButton("📜 CASHBACK HISTORY",callback_data=PREFIX+"history")],
      [InlineKeyboardButton("📈 CASHBACK STATISTICS",callback_data=PREFIX+"stats")],
      [InlineKeyboardButton("🔙 BACK TO BOT CONFIGURATION",callback_data=PREFIX+"back")]]
    return InlineKeyboardMarkup(rows)

async def open_panel(update,context):
    if not _admin(update) or not _private(update): return
    await update.effective_message.reply_text("👛 <b>CASHBACK MANAGEMENT</b>\nPilih pengaturan:",reply_markup=panel_keyboard(),parse_mode="HTML")

def register(app):
    init_db()
    app.add_handler(CommandHandler("mycashback",mycashback))
    app.add_handler(CommandHandler("cashback",cashback_info))
    app.add_handler(CommandHandler("cashbackhistory",cashback_history_user))
    app.add_handler(CommandHandler("cashbacksettings",settings_cmd))
    app.add_handler(CommandHandler("cashbackon",enable_cmd))
    app.add_handler(CommandHandler("cashbackoff",disable_cmd))
    app.add_handler(CommandHandler("setcashback",setrate_cmd))
    app.add_handler(CommandHandler("addcashback",add_cmd))
    app.add_handler(CommandHandler("deductcashback",deduct_cmd))
    app.add_handler(CommandHandler("cashbackuser",user_cmd))
    app.add_handler(CommandHandler("cashbackstats",stats_cmd))
    app.add_handler(CallbackQueryHandler(panel_callback,pattern=r"^xcash:"))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND,input_handler),group=3)
