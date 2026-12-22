import asyncio, re, sqlite3, threading, time
import httpx
from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.ext import Application, CallbackQueryHandler, CommandHandler, ContextTypes
from config import ADMIN_ID, BOT_TOKEN

UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/120 Safari/537.36"}
DB = "email.db"

def db():
    conn = sqlite3.connect(DB); conn.row_factory = sqlite3.Row
    conn.execute("CREATE TABLE IF NOT EXISTS inboxes(id INTEGER PRIMARY KEY, site TEXT, address TEXT, token TEXT, seen TEXT DEFAULT '', created INTEGER DEFAULT 0)")
    try: conn.execute("ALTER TABLE inboxes ADD COLUMN created INTEGER DEFAULT 0")
    except Exception: pass
    return conn

def btn(t, d, s="primary"):
    return InlineKeyboardButton(t, callback_data=d, style=s)

def menu():
    return InlineKeyboardMarkup([
        [btn("📧 ایمیل جدید از TempGmail", "new:tempgmail", "success")],
        [btn("📧 ایمیل جدید از MailTicking", "new:mailticking", "success")],
        [btn("📥 صندوق‌های من", "list", "primary"), btn("🔄 بررسی ایمیل‌ها", "check", "primary")],
        [btn("🔀 عوض‌کردن ایمیل", "change", "success"), btn("🗑️ حذف تمام‌شده‌ها", "clean", "danger")],
        [btn("🔙 بازگشت", "back", "danger")],
    ])

def code_of(text):
    m = re.search(r"\b(\d{4,8})\b", text or "")
    return m.group(1) if m else ""

async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if update.effective_user.id != ADMIN_ID: return
    old = context.user_data.get("menu_id")
    if old:
        try: await context.bot.delete_message(update.effective_chat.id, old)
        except Exception: pass
    msg = await update.effective_message.reply_text(
        "✨📧 ربات ایمیل موقت 📧✨\n━━━━━━━━━━━━━━━━━━\n\n👋 سلام داش، خوش آمدی!\n\n🌐 سایت را انتخاب کن\n📧 ایمیل موقت بگیر\n🔢 کد تأیید را همین‌جا تحویل بگیر\n\n━━━━━━━━━━━━━━━━━━\n🚀 از منوی زیر شروع کن:",
        reply_markup=menu())
    context.user_data["menu_id"] = msg.message_id

async def make_tempgmail():
    async with httpx.AsyncClient(timeout=30, headers=UA, follow_redirects=True) as c:
        r = await c.post("https://tempgmail.io/api/alias/prepare", json={})
        data = r.json()
        hint = data.get("hint")
        r2 = await c.post("https://tempgmail.io/api/alias", json={"hint": hint, "index": 0})
        d2 = r2.json()
        address = d2.get("address") or d2.get("email") or (d2.get("alias") or {}).get("address")
        token = d2.get("token") or d2.get("id") or hint
        if not address: raise RuntimeError(str(d2)[:200])
        return address, str(token), dict(c.cookies)

async def make_vookmail():
    async with httpx.AsyncClient(timeout=30, headers=UA, follow_redirects=True) as c:
        await c.get("https://www.vookmail.com")
        r = await c.post("https://www.vookmail.com/api/v1/mailboxes", json={})
        if r.status_code != 200: raise RuntimeError("VookMail درخواست ربات را مسدود کرد")
        d = r.json()
        return d["address"], "", dict(c.cookies)

SITES = {"mailticking": "https://www.mailticking.com/", "dummyinbox": "https://dummyinbox.com/", "temptf": "https://temp.tf/"}

async def make_generic(site):
    async with httpx.AsyncClient(timeout=30, headers=UA, follow_redirects=True) as c:
        r = await c.get(SITES[site])
        if r.status_code != 200 or "Attention Required" in r.text:
            raise RuntimeError(f"{site} درخواست ربات را مسدود کرد")
        emails = [e for e in re.findall(r"[\w.+-]+@[\w-]+\.[\w.-]+", r.text) if not e.endswith((".png", ".jpg", ".svg"))]
        if not emails: raise RuntimeError(f"ایمیلی در {site} پیدا نشد؛ سایت با جاوااسکریپت ایمیل می‌سازد")
        return emails[0], "", dict(c.cookies)

async def make_22do():
    async with httpx.AsyncClient(timeout=30, headers=UA, follow_redirects=True) as c:
        r = await c.get("https://22.do/")
        if r.status_code != 200 or "Attention Required" in r.text:
            raise RuntimeError("22.do درخواست ربات را با Cloudflare مسدود کرد")
        m = re.search(r"[\w.+-]+@[\w-]+\.[\w.-]+", r.text)
        if not m: raise RuntimeError("ایمیلی در 22.do پیدا نشد")
        return m.group(0), "", dict(c.cookies)

async def on_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query; await q.answer()
    if q.from_user.id != ADMIN_ID: return
    if q.data.startswith("new:"):
        site = q.data.split(":")[1]
        await q.edit_message_text("⏳ دارم ایمیل موقت می‌سازم…")
        try:
            address, token, _ = await (make_tempgmail() if site == "tempgmail" else make_22do() if site == "22do" else make_generic(site) if site in SITES else make_vookmail())
        except Exception as exc:
            await q.edit_message_text(f"⚠️ ساخته نشد: {exc}", reply_markup=menu()); return
        with db() as conn:
            conn.execute("INSERT INTO inboxes(site,address,token,created) VALUES(?,?,?,?)", (site, address, token, int(time.time())))
        mins = 10 if site == "tempgmail" else 1440
        await q.edit_message_text(f"✅ ایمیل موقت ساخته شد\n━━━━━━━━━━━━━━\n🌐 سایت: {site}\n📧 ایمیل:\n`{address}`\n⏰ اعتبار: حدود {mins} دقیقه\n\nروی ایمیل بزن تا کپی شود. بعد «🔄 بررسی ایمیل‌ها» را بزن.",
            parse_mode="Markdown", reply_markup=menu())
    elif q.data == "list":
        with db() as conn: rows = conn.execute("SELECT * FROM inboxes ORDER BY id DESC LIMIT 20").fetchall()
        now=int(time.time())
        lines=[]
        for r in rows:
            mins=10 if r["site"]=="tempgmail" else 1440
            left=max(0, mins-(now-(r["created"] or now))//60)
            lines.append(f"• {r['site']}: `{r['address']}`\n  ⏰ مانده: حدود {left} دقیقه")
        text = "📥 صندوق‌های من\n━━━━━━━━━━━━━━\n" + ("\n".join(lines) or "هنوز ایمیلی نساخته‌ای.")
        await q.edit_message_text(text, parse_mode="Markdown", reply_markup=menu())
    elif q.data == "check":
        await q.edit_message_text("🔄 دارم صندوق‌ها را بررسی می‌کنم…")
        found = []
        with db() as conn: rows = conn.execute("SELECT * FROM inboxes ORDER BY id DESC LIMIT 10").fetchall()
        for r in rows:
            try:
                async with httpx.AsyncClient(timeout=30, headers=UA, follow_redirects=True) as c:
                    if r["site"] == "tempgmail":
                        resp = await c.get("https://tempgmail.io/api/messages", params={"address": r["address"]})
                    else:
                        resp = await c.get(f"https://www.vookmail.com/api/v1/mailboxes/{r['address']}/messages")
                    data = resp.json()
                    msgs = data if isinstance(data, list) else data.get("messages") or data.get("data") or []
                    for m in msgs[:5]:
                        subject = m.get("subject", "بدون عنوان")
                        body = m.get("text") or m.get("body") or m.get("snippet") or ""
                        code = code_of(subject + " " + body)
                        found.append(f"🔢 کد تأیید:\n`{code}`\n\n📧 {r['address']}\n📌 {subject}" if code else f"📧 {r['address']}\n📌 {subject}\n{body[:500]}")
            except Exception:
                pass
        await q.edit_message_text("\n\n━━━━━━━━━━━━━━\n\n".join(found)[:3900] or "📭 ایمیل تازه‌ای نیست.", parse_mode="Markdown", reply_markup=menu())
    elif q.data == "change":
        await q.edit_message_text("🔀 ایمیل تازه از کدام سایت باشد؟", reply_markup=InlineKeyboardMarkup([
            [btn("📧 TempGmail", "new:tempgmail", "success"), btn("📧 VookMail", "new:vookmail", "success")],
            [btn("🔙 بازگشت", "back", "danger")]]))
    elif q.data == "clean":
        now = int(time.time())
        with db() as conn:
            rows = conn.execute("SELECT * FROM inboxes").fetchall()
            gone = 0
            for r in rows:
                mins = 10 if r["site"] == "tempgmail" else 1440
                if now - (r["created"] or now) > mins * 60:
                    conn.execute("DELETE FROM inboxes WHERE id=?", (r["id"],)); gone += 1
        await q.edit_message_text(f"🗑️ {gone} صندوق تمام‌شده حذف شد.", reply_markup=menu())
    elif q.data == "back":
        await q.edit_message_text("📧 ربات ایمیل موقت", reply_markup=menu())

async def watcher(app):
    while True:
        await asyncio.sleep(30)
        try:
            with db() as conn:
                rows = conn.execute("SELECT * FROM inboxes ORDER BY id DESC LIMIT 10").fetchall()
            for r in rows:
                async with httpx.AsyncClient(timeout=20, headers=UA, follow_redirects=True) as c:
                    if r["site"] == "tempgmail":
                        resp = await c.get("https://tempgmail.io/api/messages", params={"address": r["address"]})
                    else:
                        continue
                    data = resp.json()
                    msgs = data if isinstance(data, list) else data.get("messages") or []
                    for m in msgs[:3]:
                        key = str(m.get("id") or m.get("subject"))
                        if key and key not in (r["seen"] or ""):
                            body = m.get("text") or m.get("body") or ""
                            code = code_of((m.get("subject") or "") + " " + body)
                            text = f"🔔 ایمیل تازه آمد!\n📧 {r['address']}\n📌 {m.get('subject','')}" + (f"\n\n🔢 کد تأیید:\n`{code}`" if code else "")
                            await app.bot.send_message(ADMIN_ID, text, parse_mode="Markdown")
                            with db() as conn:
                                conn.execute("UPDATE inboxes SET seen=? WHERE id=?", ((r["seen"] or "") + "," + key, r["id"]))
        except Exception:
            pass

def main():
    print("📧 ربات ایمیل موقت روشن شد", flush=True)
    app = Application.builder().token(BOT_TOKEN).build()
    app.add_handler(CommandHandler("start", start))
    app.add_handler(CallbackQueryHandler(on_callback))
    async def _post(application):
        asyncio.create_task(watcher(application))
    app.post_init = _post
    app.run_polling(drop_pending_updates=True)

if __name__ == "__main__":
    main()
