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
    db.init_db()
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
    """Award once, in the same SQLite transaction as the wallet update."""
    init_db()
    import sin_district
    order=sin_district.get_order(order_id)
    if not order or order["status"] not in {"paid","preparing","delivering","delivery_failed","completed"}:
        return 0,None
    amount=calculate_earned(int(order["total"]))
    uid=int(order["user_id"])
    if amount<=0: return 0,balance(uid)
    with db.connection() as c:
        before=int(_wallet(c,uid)); after=before+amount
        claimed=c.execute(
            """INSERT OR IGNORE INTO cashback_ledger(
                 user_id,order_id,kind,amount,balance_before,balance_after,description
               ) VALUES(?,?,'EARNED',?,?,?,?)""",
            (uid,str(order_id),amount,before,after,"Cashback transaksi VIP terverifikasi")
        ).rowcount
        if not claimed:
            return 0,int(_wallet(c,uid))
        c.execute("UPDATE cashback_wallets SET balance=?,updated_at=CURRENT_TIMESTAMP WHERE user_id=?",(after,uid))
    return amount,after
async def setrate_cmd(update,context):
    if not _admin(update): return
    args=list(context.args or [])
    try:
        if len(args)==1 and args[0].isdigit():
            kind,value="PERCENTAGE",int(args[0])
        elif len(args)==2 and args[0].lower() in {"percentage","percent","persen","fixed","nominal"}:
            kind="FIXED" if args[0].lower() in {"fixed","nominal"} else "PERCENTAGE"
            value=int(args[1])
        else:
            raise ValueError("Format: /setcashback <0-100> atau /setcashback fixed <nominal>.")
        if value<0 or (kind=="PERCENTAGE" and value>100) or value>1_000_000_000:
            raise ValueError("Nilai cashback di luar batas.")
        configure("kind",kind)
        configure("fixed" if kind=="FIXED" else "rate",value)
        await update.effective_message.reply_text(
            f"Jenis cashback: {kind}. Nilai: {value if kind=='PERCENTAGE' else _money(value)}{'%' if kind=='PERCENTAGE' else ''}.")
    except (ValueError,TypeError) as e:
        await update.effective_message.reply_text(html.escape(str(e)))

