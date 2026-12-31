"""XUAN Cashback Wallet service and Telegram handlers."""
import html
import logging
from telegram import InlineKeyboardMarkup
from keyboard_layout import build_keyboard
from premium_emoji import PremiumInlineKeyboardButton as InlineKeyboardButton
from telegram.ext import CommandHandler, CallbackQueryHandler, MessageHandler, filters
import sin_fileshare_db as db
from telegram_tables import build_table

log=logging.getLogger("xuan-cashback")
PREFIX="xcash:"
DEFAULTS={"enabled":"OFF","use_enabled":"ON","kind":"PERCENTAGE","rate":"0","fixed":"0",
"minimum_purchase":"0","maximum_per_order":"0","minimum_balance":"0"}

def init_db():
    db.init_db()
    with db.connection() as c:
        c.execute("""CREATE TABLE IF NOT EXISTS cashback_wallets(
            user_id INTEGER PRIMARY KEY,balance INTEGER NOT NULL DEFAULT 0 CHECK(balance>=0),
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)""")
        c.execute("""CREATE TABLE IF NOT EXISTS cashback_ledger(
            transaction_id INTEGER PRIMARY KEY AUTOINCREMENT,user_id INTEGER NOT NULL,order_id TEXT,
            kind TEXT NOT NULL,amount INTEGER NOT NULL CHECK(amount>=0),balance_before INTEGER NOT NULL,
            balance_after INTEGER NOT NULL,description TEXT NOT NULL DEFAULT '',admin_id INTEGER,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)""")
        c.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_cashback_earned_order ON cashback_ledger(order_id) WHERE order_id IS NOT NULL AND kind='EARNED'")
        c.execute("CREATE INDEX IF NOT EXISTS idx_cashback_user_history ON cashback_ledger(user_id,transaction_id DESC)")
        c.execute("""CREATE TABLE IF NOT EXISTS cashback_notifications(
            order_id TEXT NOT NULL,kind TEXT NOT NULL,status TEXT NOT NULL DEFAULT 'PENDING',
            updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,PRIMARY KEY(order_id,kind))""")
        c.execute("""CREATE TABLE IF NOT EXISTS cashback_reservations(
            order_id TEXT PRIMARY KEY,user_id INTEGER NOT NULL,amount INTEGER NOT NULL,
            balance_before INTEGER NOT NULL DEFAULT 0,balance_after INTEGER NOT NULL DEFAULT 0,
            state TEXT NOT NULL DEFAULT 'RESERVED',created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)""")
        cols={x["name"] for x in c.execute("PRAGMA table_info(cashback_reservations)")}
        for col in ("balance_before","balance_after"):
            if col not in cols:c.execute(f"ALTER TABLE cashback_reservations ADD COLUMN {col} INTEGER NOT NULL DEFAULT 0")
        # Rows created by older releases already deducted the wallet at checkout.
        # Keep that behavior only for those legacy reservations during settlement/release.
        if "reservation_mode" not in cols:
            c.execute("ALTER TABLE cashback_reservations ADD COLUMN reservation_mode TEXT NOT NULL DEFAULT 'LEGACY_DEDUCTED'")
        c.execute("""CREATE UNIQUE INDEX IF NOT EXISTS idx_cashback_used_order
                     ON cashback_ledger(order_id) WHERE order_id IS NOT NULL AND kind='USED'""")
        # One-time safe migration: old releases deducted at checkout. Restore only
        # legacy RESERVED orders that are not already PAID; mark them deferred so
        # they remain reserved without reducing the wallet and cannot be restored twice.
        tables={x["name"] for x in c.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if "district_orders" in tables:
            legacy=c.execute("""SELECT r.* FROM cashback_reservations r
                                WHERE r.state='RESERVED' AND r.reservation_mode='LEGACY_DEDUCTED'""").fetchall()
            paid_states={"paid","preparing","delivering","delivery_failed","completed"}
            for r in legacy:
                order=c.execute("SELECT status FROM district_orders WHERE order_ref=?",(str(r["order_id"]),)).fetchone()
                if order and str(order["status"]).lower() in paid_states:
                    continue
                before=_wallet(c,r["user_id"])
                after=before+int(r["amount"])
                c.execute("UPDATE cashback_wallets SET balance=?,updated_at=CURRENT_TIMESTAMP WHERE user_id=?",
                          (after,int(r["user_id"])))
                c.execute("""INSERT OR IGNORE INTO cashback_ledger
                             (user_id,order_id,kind,amount,balance_before,balance_after,description)
                             VALUES(?,?,'REFUND_REVERSAL',?,?,?,?)""",
                          (int(r["user_id"]),str(r["order_id"]),int(r["amount"]),before,after,
                           "Pemulihan reservasi cashback lama saat migrasi ke deferred settlement"))
                c.execute("""UPDATE cashback_reservations SET reservation_mode='DEFERRED',
                             balance_before=?,balance_after=? WHERE order_id=? AND state='RESERVED'
                             AND reservation_mode='LEGACY_DEDUCTED'""",
                          (after,after,str(r["order_id"])))
        for k,v in DEFAULTS.items():c.execute("INSERT OR IGNORE INTO settings(key,value) VALUES(?,?)",("cashback_"+k,v))

def setting(k):return db.get_setting("cashback_"+k,DEFAULTS[k])
def configure(k,v):
    if k not in DEFAULTS:raise ValueError("Pengaturan tidak dikenal.")
    db.set_setting("cashback_"+k,str(v))
def _wallet(c,uid):
    c.execute("INSERT OR IGNORE INTO cashback_wallets(user_id) VALUES(?)",(int(uid),))
    return int(c.execute("SELECT balance FROM cashback_wallets WHERE user_id=?",(int(uid),)).fetchone()["balance"])
def balance(uid):
    init_db()
    with db.connection() as c:return _wallet(c,uid)
def _money(n):return "Rp"+format(int(n),",").replace(",",".")
def stats():
    init_db()
    with db.connection() as c:
        return dict(c.execute("""SELECT
        COALESCE(SUM(CASE WHEN kind='EARNED' THEN amount ELSE 0 END),0) earned,
        COALESCE(SUM(CASE WHEN kind='USED' THEN amount ELSE 0 END),0) used,
        COALESCE(SUM(CASE WHEN kind='ADMIN_ADD' THEN amount ELSE 0 END),0) added,
        COALESCE(SUM(CASE WHEN kind='ADMIN_DEDUCT' THEN amount ELSE 0 END),0) deducted,
        COUNT(DISTINCT user_id) users FROM cashback_ledger""").fetchone())
def history(uid,limit=12):
    init_db()
    with db.connection() as c:return [dict(x) for x in c.execute("SELECT * FROM cashback_ledger WHERE user_id=? ORDER BY transaction_id DESC LIMIT ?",(int(uid),int(limit))).fetchall()]
def admin_history(limit=20):
    init_db()
    with db.connection() as c:return [dict(x) for x in c.execute("SELECT * FROM cashback_ledger ORDER BY transaction_id DESC LIMIT ?",(int(limit),)).fetchall()]
def manual_change(admin_id,uid,amount,kind,reason):
    init_db();amount=int(amount);uid=int(uid);reason=str(reason).strip()
    if uid<=0 or amount<=0 or amount>1_000_000_000:raise ValueError("User ID dan nominal harus positif dan valid.")
    if kind not in {"ADMIN_ADD","ADMIN_DEDUCT"}:raise ValueError("Jenis perubahan tidak valid.")
    if not reason:raise ValueError("Alasan perubahan wajib diisi.")
    with db.connection() as c:
        before=_wallet(c,uid)
        if kind=="ADMIN_DEDUCT":
            reserved=int(c.execute(
                """SELECT COALESCE(SUM(amount),0) FROM cashback_reservations
                   WHERE user_id=? AND state='RESERVED' AND reservation_mode='DEFERRED'""",
                (uid,),
            ).fetchone()[0] or 0)
            if before-reserved<amount:
                raise ValueError("Saldo tersedia tidak mencukupi; sebagian saldo sedang direservasi untuk order aktif.")
        after=before+amount if kind=="ADMIN_ADD" else before-amount
        c.execute("UPDATE cashback_wallets SET balance=?,updated_at=CURRENT_TIMESTAMP WHERE user_id=?",(after,uid))
        c.execute("INSERT INTO cashback_ledger(user_id,kind,amount,balance_before,balance_after,description,admin_id) VALUES(?,?,?,?,?,?,?)",(uid,kind,amount,before,after,reason,int(admin_id)))
    return before,after
def calculate_earned(base):
    if setting("enabled")!="ON":return 0
    base=int(base)
    if base<int(setting("minimum_purchase")):return 0
    amount=int(setting("fixed")) if setting("kind")=="FIXED" else base*int(setting("rate"))//100
    cap=int(setting("maximum_per_order"))
    amount=min(amount,base)
    return max(0,min(amount,cap) if cap>0 else amount)
def apply_earned(order_id):
    """Award only for an already verified paid order, exactly once per order_ref."""
    init_db()
    import sin_district
    order=sin_district.get_order(order_id)
    if not order or order["status"] not in {"paid","preparing","delivering","delivery_failed","completed"}:return 0,None
    uid=int(order["user_id"]);amount=calculate_earned(int(order["total"]))
    if amount<=0:return 0,balance(uid)
    with db.connection() as c:
        before=_wallet(c,uid);after=before+amount
        claimed=c.execute("""INSERT OR IGNORE INTO cashback_ledger
          (user_id,order_id,kind,amount,balance_before,balance_after,description)
          VALUES(?,?,'EARNED',?,?,?,?)""",(uid,str(order_id),amount,before,after,"Cashback transaksi VIP terverifikasi")).rowcount
        if not claimed:return 0,_wallet(c,uid)
        c.execute("UPDATE cashback_wallets SET balance=?,updated_at=CURRENT_TIMESTAMP WHERE user_id=?",(after,uid))
    return amount,after
def finalize_reservation(order_id, conn=None):
    """Deduct a deferred reservation exactly once, and only for a verified PAID order.

    Legacy reservations are already deducted and are only marked USED; new reservations
    deduct the wallet here in the same transaction as the order's PAID transition.
    """
    if conn is None:
        init_db()
    def _finalize(c):
        order=c.execute("SELECT status FROM district_orders WHERE order_ref=?",(str(order_id),)).fetchone()
        if not order or str(order["status"]).lower() not in {"paid","preparing","delivering","delivery_failed","completed"}:
            return None
        r=c.execute("SELECT * FROM cashback_reservations WHERE order_id=? AND state='RESERVED'",(str(order_id),)).fetchone()
        if not r:return None
        current=_wallet(c,r["user_id"])
        amount=int(r["amount"])
        mode=str(r["reservation_mode"] or "LEGACY_DEDUCTED")
        if mode=="DEFERRED":
            changed=c.execute(
                "UPDATE cashback_wallets SET balance=balance-?,updated_at=CURRENT_TIMESTAMP WHERE user_id=? AND balance>=?",
                (amount,int(r["user_id"]),amount),
            ).rowcount
            if not changed:
                raise ValueError("Saldo cashback tidak mencukupi saat settlement order PAID.")
            after=current-amount
            before=current
        else:
            # Old releases deducted at reservation time; do not deduct a second time.
            before=current+amount
            after=current
        claimed=c.execute("""UPDATE cashback_reservations SET state='USED',balance_before=?,balance_after=?
                             WHERE order_id=? AND state='RESERVED'""",
                          (before,after,str(order_id))).rowcount
        if not claimed:return None
        c.execute("""INSERT OR IGNORE INTO cashback_ledger
                     (user_id,order_id,kind,amount,balance_before,balance_after,description)
                     VALUES(?,?,'USED',?,?,?,?)""",
                  (int(r["user_id"]),str(order_id),amount,before,after,"Cashback digunakan pada pembayaran VIP"))
        return amount,after
    if conn is not None:
        return _finalize(conn)
    with db.connection() as c:
        return _finalize(c)

def release_reservation(order_id,reason="Order gagal atau kedaluwarsa",conn=None):
    """Release an unpaid reservation without changing wallet balance for new orders."""
    if conn is None:
        init_db()
    def _release(c):
        r=c.execute("SELECT * FROM cashback_reservations WHERE order_id=? AND state='RESERVED'",(str(order_id),)).fetchone()
        if not r:return False
        if str(r["reservation_mode"] or "LEGACY_DEDUCTED")!="DEFERRED":
            # Only legacy reservations had their wallet deducted during checkout.
            before=_wallet(c,r["user_id"]);after=before+int(r["amount"])
            c.execute("UPDATE cashback_wallets SET balance=?,updated_at=CURRENT_TIMESTAMP WHERE user_id=?",(after,r["user_id"]))
            c.execute("""INSERT OR IGNORE INTO cashback_ledger(user_id,order_id,kind,amount,balance_before,balance_after,description)
                         VALUES(?,?,'REFUND_REVERSAL',?,?,?,?)""",
                      (r["user_id"],str(order_id),r["amount"],before,after,str(reason)))
        changed=c.execute("UPDATE cashback_reservations SET state='RELEASED' WHERE order_id=? AND state='RESERVED'",(str(order_id),)).rowcount
        return bool(changed)
    if conn is not None:
        return _release(conn)
    with db.connection() as c:
        return _release(c)
async def notify_order(application,order_id):
    """Send earned/used notices once; failed sends remain retryable."""
    init_db()
    order=None
    try:
        import sin_district
        order=sin_district.get_order(order_id)
    except Exception:
        log.exception("Cannot load order for cashback notification %s",order_id)
        return
    if not order:return
    rows=[]
    with db.connection() as c:
        rows=c.execute("SELECT kind,amount FROM cashback_ledger WHERE order_id=? AND kind IN ('EARNED','USED')",(str(order_id),)).fetchall()
    for row in rows:
        kind=row["kind"];amount=int(row["amount"])
        with db.connection() as c:
            claimed=c.execute("""INSERT INTO cashback_notifications(order_id,kind,status) VALUES(?,?,'SENDING')
                ON CONFLICT(order_id,kind) DO UPDATE SET status='SENDING',updated_at=CURRENT_TIMESTAMP
                WHERE cashback_notifications.status IN ('PENDING','FAILED')""",(str(order_id),kind)).rowcount
            if not claimed:
                continue
        current=balance(order["user_id"])
        if kind=="EARNED":
            message=f"🎉 SELAMAT! CASHBACK BERHASIL DITAMBAHKAN\n\n👛 Cashback diperoleh: {_money(amount)}\n💰 Saldo sekarang: {_money(current)}\n\nTerima kasih telah berbelanja di XUAN FILE SHARE!"
        else:
            message=f"👛 CASHBACK USED!\n\nPotongan cashback: {_money(amount)}.\nSisa saldo: {_money(current)}."
        try:
            await application.bot.send_message(order["user_id"],message)
            status="SENT"
        except Exception:
            log.exception("Cashback notification failed order=%s kind=%s",order_id,kind)
            status="FAILED"
        with db.connection() as c:
            c.execute("UPDATE cashback_notifications SET status=?,updated_at=CURRENT_TIMESTAMP WHERE order_id=? AND kind=? AND status='SENDING'",(status,str(order_id),kind))

def _admin(update):
    import bot
    return bool(update.effective_user and update.effective_user.id in bot.ADMIN_IDS)
def _private(update):return bool(update.effective_chat and update.effective_chat.type=="private")

async def mycashback(update,context):
    u=update.effective_user
    name=html.escape(" ".join(x for x in [u.first_name,u.last_name] if x) or "Pengguna")
    await update.effective_message.reply_text(f"👛 <b>XUAN CASHBACK WALLET</b>\n\n👤 Pemilik: {name}\n🆔 User ID: <code>{u.id}</code>\n\n💰 Saldo Cashback: <b>{_money(balance(u.id))}</b>\n\n📌 Saldo ini merupakan uang virtual yang hanya dapat digunakan untuk potongan pembelian VIP berikutnya.\n\n🔐 Tidak dapat dicairkan atau ditransfer.",parse_mode="HTML")
async def cashback_info(update,context):
    kind=setting("kind");value=f"{setting('rate')}%" if kind=="PERCENTAGE" else _money(setting("fixed"))
    await update.effective_message.reply_text(f"👛 <b>XUAN CASHBACK WALLET</b>\nStatus: {'AKTIF' if setting('enabled')=='ON' else 'NONAKTIF'}\nJenis: {kind}\nNilai: {value}\nMinimal pembelian: {_money(setting('minimum_purchase'))}\nMaksimal cashback: {_money(setting('maximum_per_order')) if int(setting('maximum_per_order')) else 'Tidak dibatasi'}\n\nCashback adalah saldo virtual non-tunai untuk potongan pembelian VIP di dalam bot. Tidak dapat dicairkan atau ditransfer.",parse_mode="HTML")
async def cashback_history_user(update,context):
    rows=admin_history() if _admin(update) else history(update.effective_user.id)
    table=build_table(["ID","USER","JENIS","NOMINAL","SALDO"],[
        (x["transaction_id"],x["user_id"],x["kind"],_money(x["amount"]),_money(x["balance_after"]))
        for x in rows])
    await update.effective_message.reply_text(
        "📜 <b>RIWAYAT CASHBACK</b>\n"+table if rows else "Belum ada riwayat cashback.",
        parse_mode="HTML")

async def settings_cmd(update,context):
    if not _admin(update):return
    table=build_table(["PENGATURAN","NILAI"],[(k,setting(k)) for k in DEFAULTS])
    await update.effective_message.reply_text("<b>👛 CASHBACK SETTINGS</b>\n"+table,parse_mode="HTML")

async def enable_cmd(update,context):
    if _admin(update):configure("enabled","ON");await update.effective_message.reply_text("Cashback berhasil diaktifkan.")
async def disable_cmd(update,context):
    if _admin(update):configure("enabled","OFF");await update.effective_message.reply_text("Cashback berhasil dinonaktifkan.")
async def setrate_cmd(update,context):
    if not _admin(update):return
    args=list(context.args or [])
    try:
        if len(args)==1 and args[0].isdigit():kind,value="PERCENTAGE",int(args[0])
        elif len(args)==2 and args[0].lower() in {"percentage","percent","persen","fixed","nominal"}:
            kind="FIXED" if args[0].lower() in {"fixed","nominal"} else "PERCENTAGE";value=int(args[1])
        else:raise ValueError("Format: /setcashback <0-100> atau /setcashback fixed <nominal>.")
        if value<0 or value>1_000_000_000 or (kind=="PERCENTAGE" and value>100):raise ValueError("Nilai cashback di luar batas.")
        configure("kind",kind);configure("fixed" if kind=="FIXED" else "rate",value)
        await update.effective_message.reply_text(f"Jenis cashback {kind} disimpan: {value if kind=='PERCENTAGE' else _money(value)}{'%' if kind=='PERCENTAGE' else ''}.")
    except (ValueError,TypeError) as e:await update.effective_message.reply_text(html.escape(str(e)))
async def add_cmd(update,context):
    if not _admin(update):return
    if len(context.args)<2:
        await update.effective_message.reply_text("Format: /addcashback <USER_ID> <NOMINAL> [ALASAN]");return
    try:
        uid=int(context.args[0]);amount=int(context.args[1])
        reason=" ".join(context.args[2:]) or "Manual cashback addition by admin"
        _,after=manual_change(update.effective_user.id,uid,amount,"ADMIN_ADD",reason)
        await update.effective_message.reply_text(f"Cashback ditambahkan. Saldo sekarang {_money(after)}.")
        try:await context.bot.send_message(uid,f"🎉 CASHBACK RECEIVED!\nKamu mendapatkan cashback {_money(amount)}.\nSaldo wallet sekarang: {_money(after)}.")
        except Exception:log.info("Could not notify cashback recipient",exc_info=True)
    except (ValueError,TypeError) as e:await update.effective_message.reply_text(html.escape(str(e)))
async def deduct_cmd(update,context):
    if not _admin(update):return
    if len(context.args)<2:
        await update.effective_message.reply_text("Format: /deductcashback <USER_ID> <NOMINAL> [ALASAN]");return
    try:
        reason=" ".join(context.args[2:]) or "Manual cashback deduction by admin"
        before,after=manual_change(update.effective_user.id,int(context.args[0]),int(context.args[1]),"ADMIN_DEDUCT",reason)
        await update.effective_message.reply_text(f"Saldo dikurangi: {_money(before)} → {_money(after)}.")
    except (ValueError,TypeError) as e:await update.effective_message.reply_text(html.escape(str(e)))

async def user_cmd(update,context):
    if not _admin(update):return
    if len(context.args)!=1 or not context.args[0].isdigit():await update.effective_message.reply_text("Format: /cashbackuser <USER_ID>");return
    await update.effective_message.reply_text(f"Saldo user {context.args[0]}: {_money(balance(int(context.args[0])))}")
async def stats_cmd(update,context):
    if not _admin(update):return
    x=stats();await update.effective_message.reply_text(f"<b>📊 CASHBACK STATISTICS</b>\nTotal diberikan: {_money(x['earned'])}\nTotal digunakan: {_money(x['used'])}\nAdmin add: {_money(x['added'])}\nAdmin deduct: {_money(x['deducted'])}\nPengguna wallet: {x['users']}",parse_mode="HTML")
async def admin_history_cmd(update,context):
    if not _admin(update):return
    await cashback_history_user(update,context)

async def panel_callback(update,context):
    q=update.callback_query
    if not q or not q.data.startswith(PREFIX):return
    if not _admin(update) or not _private(update) or not q.message or q.message.chat_id!=q.from_user.id:
        await q.answer("Admin private chat only.",show_alert=True);return
    await q.answer();action=q.data[len(PREFIX):]
    if action=="settings":await settings_cmd(update,context)
    elif action=="enable":await enable_cmd(update,context)
    elif action=="disable":await disable_cmd(update,context)
    elif action=="stats":await stats_cmd(update,context)
    elif action=="history":await admin_history_cmd(update,context)
    elif action=="rate":
        context.user_data["cashback_rate_input"]=True;await q.message.reply_text("Kirim 10 (persentase), percentage 10, atau fixed 2000.")
    elif action in {"minimum","maximum","minbalance","use"}:
        context.user_data["cashback_setting_input"]=action;await q.message.reply_text("Kirim nominal rupiah; USE: ON/OFF.")
    elif action in {"add","deduct","user"}:
        context.user_data["cashback_admin_input"]=action;await q.message.reply_text("Kirim USER_ID NOMINAL ALASAN (untuk USER cukup USER_ID).")
    elif action=="back":
        await q.edit_message_text("<b>BOT CONFIGURATION</b>",reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("BACK",callback_data="xap:config")]]),parse_mode="HTML")
async def input_handler(update,context):
    if not _admin(update) or not _private(update):return
    raw=(update.effective_message.text or "").strip()
    if context.user_data.pop("cashback_rate_input",False):
        context.args=raw.split();await setrate_cmd(update,context);return
    setting_action=context.user_data.pop("cashback_setting_input",None)
    if setting_action:
        try:
            if setting_action=="use":
                value=raw.upper()
                if value not in {"ON","OFF"}:raise ValueError("Gunakan ON atau OFF.")
                configure("use_enabled",value)
            else:
                if not raw.isdigit():raise ValueError("Masukkan bilangan bulat non-negatif.")
                key={"minimum":"minimum_purchase","maximum":"maximum_per_order","minbalance":"minimum_balance"}[setting_action]
                configure(key,int(raw))
            await update.effective_message.reply_text("Pengaturan cashback diperbarui.")
        except ValueError as e:await update.effective_message.reply_text(html.escape(str(e)))
        return
    action=context.user_data.pop("cashback_admin_input",None)
    if action:
        parts=raw.split(maxsplit=2)
        try:
            if action=="user":
                await update.effective_message.reply_text(f"Saldo user {int(parts[0])}: {_money(balance(int(parts[0])))}")
            elif len(parts)>=2:
                reason=parts[2] if len(parts)>2 else ("Manual cashback addition by admin" if action=="add" else "Manual cashback deduction by admin")
                before,after=manual_change(update.effective_user.id,int(parts[0]),int(parts[1]),"ADMIN_ADD" if action=="add" else "ADMIN_DEDUCT",reason)
                await update.effective_message.reply_text(f"Saldo berubah: {_money(before)} → {_money(after)}.")
            else:raise ValueError("Format tidak valid.")
        except (ValueError,TypeError,IndexError) as e:await update.effective_message.reply_text(html.escape(str(e)))
def panel_keyboard():
    return build_keyboard([
    [InlineKeyboardButton("👛 CASHBACK SETTINGS",callback_data=PREFIX+"settings")],
    [InlineKeyboardButton("🟢 ENABLE CASHBACK",callback_data=PREFIX+"enable"),InlineKeyboardButton("🔴 DISABLE CASHBACK",callback_data=PREFIX+"disable")],
    [InlineKeyboardButton("📊 SET CASHBACK RATE",callback_data=PREFIX+"rate")],
    [InlineKeyboardButton("MINIMUM PURCHASE",callback_data=PREFIX+"minimum"),InlineKeyboardButton("MAX CASHBACK",callback_data=PREFIX+"maximum")],
    [InlineKeyboardButton("MINIMUM BALANCE",callback_data=PREFIX+"minbalance"),InlineKeyboardButton("USE CASHBACK ON/OFF",callback_data=PREFIX+"use")],
    [InlineKeyboardButton("💰 ADD USER CASHBACK",callback_data=PREFIX+"add"),InlineKeyboardButton("➖ DEDUCT USER CASHBACK",callback_data=PREFIX+"deduct")],
    [InlineKeyboardButton("👤 USER CASHBACK BALANCE",callback_data=PREFIX+"user")],
    [InlineKeyboardButton("📜 CASHBACK HISTORY",callback_data=PREFIX+"history")],
    [InlineKeyboardButton("📈 CASHBACK STATISTICS",callback_data=PREFIX+"stats")],
    [InlineKeyboardButton("🔙 BACK TO BOT CONFIGURATION",callback_data=PREFIX+"back")]])
async def open_panel(update,context):
    if _admin(update) and _private(update):await update.effective_message.reply_text("👛 <b>CASHBACK MANAGEMENT</b>",reply_markup=panel_keyboard(),parse_mode="HTML")
def register(app):
    init_db()
    commands={"mycashback":mycashback,"cashback":cashback_info,"cashbackhistory":cashback_history_user,
    "cashbacksettings":settings_cmd,"cashbackon":enable_cmd,"cashbackoff":disable_cmd,"setcashback":setrate_cmd,
    "addcashback":add_cmd,"deductcashback":deduct_cmd,"cashbackuser":user_cmd,"cashbackstats":stats_cmd}
    for name,handler in commands.items():app.add_handler(CommandHandler(name,handler))
    app.add_handler(CallbackQueryHandler(panel_callback,pattern=r"^xcash:"))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND,input_handler),group=3)
