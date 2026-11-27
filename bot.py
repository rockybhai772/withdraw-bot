# Withdraw Smart Bot v4 - Order ID + Auto-Read + Auto-Tag + Exactly-Once
import os, re, json
from collections import deque
from datetime import datetime
from telegram import Update
from telegram.ext import Application, MessageHandler, filters, ContextTypes, CommandHandler
from telegram.constants import ParseMode

BOT_TOKEN = os.getenv("BOT_TOKEN", "")  # Railway Variables me set karo
GROUP1_ID = int(os.getenv("GROUP1_ID", "-1006069945620"))
GROUP2_ID = int(os.getenv("GROUP2_ID", "-5313491711"))
ALLOW_KEYWORDS = ["DONE", "UTR", "SLIP", "SUCCESS", "PAID", "WITHDRAW"]

BASE = os.path.dirname(__file__)
SEEN_FILE = os.path.join(BASE, "sent.json")
ORDERS_FILE = os.path.join(BASE, "orders.json")

try:
    with open(SEEN_FILE, "r") as f:
        SEEN = set(json.load(f))
except:
    SEEN = set()

def mark_seen(key: str):
    if key in SEEN:
        return False
    SEEN.add(key)
    try:
        with open(SEEN_FILE, "w") as f:
            json.dump(list(SEEN)[-1000:], f)
    except:
        pass
    return True

try:
    with open(ORDERS_FILE, "r") as f:
        ORDERS = json.load(f)
except:
    ORDERS = {}

def save_orders():
    try:
        with open(ORDERS_FILE, "w") as f:
            json.dump(ORDERS, f, indent=2)
    except:
        pass

def next_order_id():
    n = len(ORDERS) + 1
    # agar delete hua to max+1 lo
    try:
        nums = [int(v.get("seq", 0)) for v in ORDERS.values()]
        if nums:
            n = max(nums) + 1
    except:
        pass
    oid = f"WD-{n:04d}"
    return oid, n

pending = deque(maxlen=200)

def extract_numbers(text: str):
    return set(re.findall(r"\d{5,}", text or ""))

def extract_names(text: str):
    t = (text or "").upper()
    names = set()
    m = re.search(r"HOLDER NAME\s*:\s*([A-Z ]{3,30})", t)
    if m:
        for w in m.group(1).split():
            if len(w) >= 3:
                names.add(w.strip())
    for w in re.findall(r"[A-Z]{3,20}", t):
        if w not in ("WITHDRAW", "BANK", "NAME", "ACCOUNT", "NUMBER", "MOBILE", "HOLDER", "IBAN", "TEST", "DONE", "SLIP", "SUCCESS", "PAID", "UTR", "WALLET"):
            names.add(w)
    return names

def extract_order_id(text: str):
    m = re.search(r"WD-\d{3,6}", (text or "").upper())
    return m.group(0) if m else None

def mention_html(user_id, name):
    return f'<a href="tg://user?id={user_id}">{name}</a>'

async def handle_group1(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    msg = update.effective_message
    if not msg or not msg.from_user or msg.from_user.is_bot:
        return
    key = f"{msg.chat_id}:{msg.message_id}"
    if not mark_seen(key):
        print(f"SKIP dup G1 {key}")
        return
    text = msg.text or msg.caption or ""
    user = msg.from_user
    oid, seq = next_order_id()
    order = {
        "id": oid, "seq": seq,
        "user_id": user.id, "first_name": user.first_name, "username": user.username,
        "text": text[:800], "nums": list(extract_numbers(text)),
        "names": list(extract_names(text)),
        "status": "pending", "created": datetime.now().isoformat(),
        "src_msg": msg.message_id,
    }
    ORDERS[oid] = order
    save_orders()
    pending.append(order)
    print(f"NEW ORDER {oid} from {user.id}")
    tag = mention_html(user.id, user.first_name)
    try:
        if msg.photo or msg.video or msg.document:
            cap = f"🧾 {oid} | WITHDRAW from {tag}\n{text[:800]}"
            await ctx.bot.copy_message(chat_id=GROUP2_ID, from_chat_id=msg.chat_id, message_id=msg.message_id, caption=cap, parse_mode=ParseMode.HTML)
        else:
            await ctx.bot.send_message(chat_id=GROUP2_ID, text=f"🧾 {oid} | WITHDRAW from {tag}\n{text[:3000]}", parse_mode=ParseMode.HTML)
    except Exception as e:
        print(f"G1->G2 err {e}")

def find_match(slip_text: str):
    oid = extract_order_id(slip_text)
    if oid and oid in ORDERS:
        return ORDERS[oid], f"order {oid}"
    nums = extract_numbers(slip_text)
    names = extract_names(slip_text)
    best, best_score, reason = None, 0, ""
    for oid_key in reversed(list(ORDERS.keys())[-100:]):
        p = ORDERS[oid_key]
        if p.get("status") == "done":
            continue
        score, r = 0, []
        cn = set(nums) & set(p.get("nums", []))
        if cn:
            score += 10
            r.append(f"num {list(cn)[0]}")
        cnn = set(names) & set(p.get("names", []))
        if cnn:
            score += 5
            r.append(f"name {list(cnn)[0]}")
        if score > best_score:
            best_score, best, reason = score, p, "+".join(r)
    if best:
        return best, reason
    if pending:
        return pending[-1], "latest"
    return None, ""

async def handle_group2(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    msg = update.effective_message
    if not msg or not msg.from_user or msg.from_user.is_bot:
        return
    # command ko alag handler dekhega
    if (msg.text or "").startswith("/"):
        return
    key = f"{msg.chat_id}:{msg.message_id}"
    if not mark_seen(key):
        print(f"SKIP dup G2 {key}")
        return
    text = msg.text or msg.caption or ""
    if not (any(k in text.upper() for k in ALLOW_KEYWORDS) or msg.photo or msg.document or msg.video):
        print(f"G2 skip {text[:40]}")
        return
    match, reason = find_match(text)
    try:
        if match:
            oid = match["id"]
            ORDERS[oid]["status"] = "done"
            ORDERS[oid]["slip_msg"] = msg.message_id
            save_orders()
            tag = mention_html(match["user_id"], match["first_name"])
            header = f"✅ {oid} SLIP for {tag} (match:{reason})\nOrig: {match['text'][:300]}\n---\nSlip: {text[:800]}"
        else:
            header = f"✅ SLIP (no match)\n{text[:1200]}"
        if msg.photo or msg.video or msg.document:
            await ctx.bot.copy_message(chat_id=GROUP1_ID, from_chat_id=msg.chat_id, message_id=msg.message_id, caption=header[:900], parse_mode=ParseMode.HTML)
        else:
            await ctx.bot.send_message(chat_id=GROUP1_ID, text=header[:3500], parse_mode=ParseMode.HTML)
        print(f"G2->G1 {match['id'] if match else 'nomatch'}")
    except Exception as e:
        print(f"G2->G1 err {e}")

async def cmd_find(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    msg = update.effective_message
    if not msg or not msg.from_user or msg.from_user.is_bot:
        return
    parts = (msg.text or "").split()
    if len(parts) < 2:
        await msg.reply_text("Use: /find WD-0001")
        return
    oid = parts[1].upper()
    o = ORDERS.get(oid)
    if not o:
        await msg.reply_text(f"{oid} nahi mila. Last 5: " + ", ".join(list(ORDERS.keys())[-5:]))
        return
    await msg.reply_text(f"{oid} | {o['status']}\nBy: {o['first_name']} ({o['user_id']})\nText: {o['text'][:500]}\nNums: {','.join(o.get('nums',[]))}")

async def cmd_pending(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    pend = [k for k, v in ORDERS.items() if v.get("status") == "pending"][-10:]
    await update.effective_message.reply_text("Pending: " + (", ".join(pend) if pend else "koi nahi"))

def main():
    import logging, sys
    logging.basicConfig(level=logging.WARNING)
    if not BOT_TOKEN:
        print("ERROR: BOT_TOKEN missing - Railway Variables me BOT_TOKEN dalo", flush=True)
        sys.exit(1)
    app = Application.builder().token(BOT_TOKEN).build()
    app.add_handler(CommandHandler(["find", "order", "search"], cmd_find))
    app.add_handler(CommandHandler("pending", cmd_pending))
    app.add_handler(MessageHandler(filters.Chat(chat_id=GROUP1_ID), handle_group1))
    app.add_handler(MessageHandler(filters.Chat(chat_id=GROUP2_ID), handle_group2))
    print("Smart Bot v4 ORDER-ID ON - exactly-once", flush=True)
    app.run_polling(drop_pending_updates=True, allowed_updates=Update.ALL_TYPES)

if __name__ == "__main__":
    main()
