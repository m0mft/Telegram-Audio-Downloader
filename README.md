# Telegram Audio Downloader

A powerful PyQt6 GUI application to seamlessly fetch, organize, and download audio files (voice notes and music) from your Telegram chats, channels, and groups. Built with `telethon` for direct API access and lightning-fast downloads.

---

## 🇬🇧 English

### Features
- **Visual Interface:** User-friendly GUI built with PyQt6.
- **Smart Filtering:** Filter through your personal chats, groups, channels, and bots.
- **Background Downloads:** Capable of downloading multiple audio files concurrently without freezing the app.
- **Security:** Encrypts and securely stores your session using `cryptography` and `keyring` so you only have to log in once.
- **Resume Support:** Interrupted downloads can be resumed or retried easily.

### ⚠️ IMPORTANT: API Keys Required

**For security reasons, the API keys have been removed from this public repository.** You **must** provide your own Telegram API keys for the script to work. 

1. Go to [my.telegram.org](https://my.telegram.org) and log in with your Telegram account.
2. Go to **API development tools** and create a new application to get your `API_ID` and `API_HASH`.
3. Open `telegram_audio_downloader.py` in a text editor.
4. Replace the placeholders at the top of the file with your actual keys:

```python
# --- API KEYS ---
API_ID = 123456  # REPLACE THIS WITH YOUR API ID
API_HASH = "YOUR_API_HASH_HERE"  # REPLACE THIS WITH YOUR API HASH
```

### Installation

1. Clone the repository:
   ```bash
   git clone https://github.com/m0mft/Telegram-Audio-Downloader.git
   cd Telegram-Audio-Downloader
   ```
2. Install dependencies:
   ```bash
   pip install -r requirements.txt
   ```
3. Run the application:
   ```bash
   python telegram_audio_downloader.py
   ```

---

## 🇮🇷 فارسی (Persian)

### ویژگی‌ها
- **رابط کاربری گرافیکی:** ساخته شده با PyQt6 برای استفاده آسان.
- **فیلترینگ هوشمند:** امکان مرتب‌سازی و جستجو در چت‌های شخصی، گروه‌ها، کانال‌ها و ربات‌ها.
- **دانلود در پس‌زمینه:** قابلیت دانلود همزمان چندین فایل صوتی بدون هنگ کردن برنامه.
- **امنیت بالا:** رمزنگاری نشست (Session) شما با استفاده از `cryptography` و `keyring` تا فقط یک‌بار نیاز به ورود داشته باشید.
- **پشتیبانی از توقف و ادامه (Resume):** دانلودهای ناتمام را به راحتی متوقف کرده و بعداً ادامه دهید.

### ⚠️ بسیار مهم: کلیدهای API (احراز هویت)

**به دلایل امنیتی، کلیدهای API من از این مخزن عمومی حذف شده‌اند.** برای استفاده از این برنامه، شما **باید** کلیدهای API اکانت تلگرام خود را جایگزین کنید.

۱. به سایت [my.telegram.org](https://my.telegram.org) بروید و با شماره تلگرام خود وارد شوید.
۲. به بخش **API development tools** بروید و یک برنامه جدید بسازید تا `API_ID` و `API_HASH` خود را دریافت کنید.
۳. فایل `telegram_audio_downloader.py` را باز کنید.
۴. در بالای فایل، کلیدهای خود را به جای متن‌های پیش‌فرض قرار دهید:

```python
# --- API KEYS ---
API_ID = 123456  # ای‌پی‌آی آیدی خود را اینجا قرار دهید
API_HASH = "YOUR_API_HASH_HERE"  # ای‌پی‌آی هش خود را اینجا قرار دهید
```

### نصب و راه‌اندازی

۱. مخزن را کلون کنید:
   ```bash
   git clone https://github.com/m0mft/Telegram-Audio-Downloader.git
   cd Telegram-Audio-Downloader
   ```
۲. پیش‌نیازها را نصب کنید:
   ```bash
   pip install -r requirements.txt
   ```
۳. برنامه را اجرا کنید:
   ```bash
   python telegram_audio_downloader.py
   ```
