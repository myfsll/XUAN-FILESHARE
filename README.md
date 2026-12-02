<h1 align="center">🚀 SIN - FILE SHARE 🤖</h1>
<h3 align="center">Secure • Private • Auto-Delete Telegram File Sharing</h3>

<p align="center">
  <a href="https://t.me/Who_Is_SM">
    <img src="https://img.shields.io/badge/Telegram-Bot-blue?style=for-the-badge&logo=telegram">
  </a>
  <a href="https://www.python.org/">
    <img src="https://img.shields.io/badge/Python-3.9+-yellow?style=for-the-badge&logo=python">
  </a>
  <img src="https://img.shields.io/badge/Status-Active-brightgreen?style=for-the-badge">
</p>

<p align="center">
  <img src="https://img.shields.io/badge/🔐_Secure-success?style=for-the-badge">
  <img src="https://img.shields.io/badge/👁️‍🗨️_Private-blueviolet?style=for-the-badge">
  <img src="https://img.shields.io/badge/⏳_Auto_Delete-red?style=for-the-badge">
</p>

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

⚡ Upload → 🔐 Secure → 🔗 Share → ⏳ Auto-Delete

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

✨ ABOUT THE BOT

SIN - FILE SHARE is a powerful Telegram bot that lets users upload files and instantly
generate **private & secure shareable links**.

✔ Anyone with the link can access the file  
✔ Files auto-delete from user chat after a fixed time  
✔ Original files stay safe in a private Telegram channel  

🔥 Perfect for **VIP content**, **temporary access**, and **secure delivery**

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

🎯 FEATURES

📤 Upload Photo / Video / Audio / Document  
🔗 Generate unique secure private links  
🔒 Store files in private Telegram channel  
⏳ Auto-delete delivered file from user chat (configurable; default 2 hours)  
♾️ Reusable links stored persistently in SQLite  
⚡ Async & ultra-fast performance  

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

🌀 HOW IT WORKS

[ USER ] 📤 Upload File  
   ↓  
[ BOT ] 🔐 Secure & Store  
   ↓  
[ PRIVATE CHANNEL ] 📦 Safe Storage  
   ↓  
[ BOT ] 🔗 Generate Link  
   ↓  
[ USER ] 📥 Receive File  
   ↓  
⏳ Auto-Delete After configured duration  

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

⚙️ CONFIGURATION

Set these environment variables in your hosting panel:

- `BOT_TOKEN`: Telegram bot token (keep private)
- `BOT_USERNAME`: bot username without `@` (optional; fetched automatically if omitted)
- `CHANNEL_ID`: numeric ID of the private file-storage channel
- `DELETE_AFTER`: seconds before deleting the delivered file from the user's chat (default: `7200`)
- `ADMIN_IDS`: comma-separated Telegram numeric user IDs allowed to manage Force Subscribe
- `SIN_DB_PATH`: optional SQLite path (default: `data/sin_fileshare.sqlite3`)

The bot must be an administrator in the private storage channel. SQLite stores reusable file-link mappings and required-channel configuration across restarts.

### Force Subscribe admin commands

- `/addchannel <CHAT_ID>` — add or update a required channel; bot must be an admin and be able to create invite links for private channels
- `/delchannel <CHAT_ID>` — remove a required channel
- `/channels` — list required channels
- `/testchannels` — test bot access and administrator status

Users must join every configured channel before using /start deep links or uploading files. API verification errors fail closed.

⚠️ Never expose your bot token in public repositories

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

▶️ RUN THE BOT

python bot.py  

✅ SIN - FILE SHARE is running...

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

⭐ SUPPORT THE PROJECT

<p align="center">
  <img src="https://img.shields.io/badge/⭐_Star-yellow?style=for-the-badge">
  <img src="https://img.shields.io/badge/🍴_Fork-orange?style=for-the-badge">
  <img src="https://img.shields.io/badge/🚀_Build-green?style=for-the-badge">
</p>

