#!/usr/bin/env python3
"""
Telegram Audio Downloader (v29)

- FIX: "File Vanished" on Cancel -> Database status now resets to 'pending', so items reappear in the list.
- FIX: "Won't Start" -> Cancel now forces a Resume signal to unblock frozen threads.
- FIX: State Deadlocks -> Improved thread cleanup to ensure buttons always unlock.
- INCLUDES: All previous features (Batch Counter, Files in Folder, v20 UI).
"""

import sys
import os
import sqlite3
import asyncio
import logging
import hashlib
import csv
import re
import base64
import time
from datetime import timezone, datetime
from typing import Optional, List, Dict, Any, Tuple

# --- IMPORTS (Third-Party) ---
try:
    from PyQt6.QtWidgets import (
        QApplication, QMainWindow, QWidget, QVBoxLayout, QHBoxLayout,
        QPushButton, QTreeWidget, QTreeWidgetItem, QProgressBar, QTextEdit,
        QInputDialog, QMessageBox, QLabel, QLineEdit, QHeaderView, QComboBox, 
        QSizePolicy, QFileDialog, QTabWidget, QAbstractItemView
    )
    from PyQt6.QtCore import QThread, pyqtSignal, Qt, QMetaObject, Q_ARG, pyqtSlot, QObject
    from PyQt6.QtGui import QIcon, QGuiApplication, QColor, QBrush
except ImportError:
    print("CRITICAL: PyQt6 not found. Please run: pip install PyQt6")
    sys.exit(1)

try:
    from telethon import TelegramClient
    from telethon.errors import (
        SessionPasswordNeededError, PhoneCodeInvalidError, PasswordHashInvalidError,
        FloodWaitError
    )
    from telethon.tl.types import (
        DocumentAttributeFilename, DocumentAttributeAudio
    )
    from telethon.sessions import StringSession
except ImportError:
    print("CRITICAL: telethon not found. Please run: pip install telethon")
    sys.exit(1)

try:
    from cryptography.fernet import Fernet
    from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.backends import default_backend
    import keyring
except ImportError:
    print("CRITICAL: cryptography/keyring not found.")
    sys.exit(1)

# --- LOGGING SETUP ---
logging.basicConfig(level=logging.INFO,
                    format='%(asctime)s - %(levelname)s - %(threadName)s - %(message)s')
logger = logging.getLogger(__name__)

# --- ROBUST IMPORTS ---
def _find_telethon_attribute(attr_name, alt_names=None):
    if alt_names is None: alt_names = []
    import telethon.tl.types as tl_types_module
    if hasattr(tl_types_module, attr_name): return getattr(tl_types_module, attr_name)
    for alt in alt_names:
        if hasattr(tl_types_module, alt): return getattr(tl_types_module, alt)
    return None

InputMessagesFilterAudio = _find_telethon_attribute("InputMessagesFilterAudio", ["MessagesFilterAudio"])
InputMessagesFilterVoice = _find_telethon_attribute("InputMessagesFilterVoice", ["MessagesFilterVoice"])
DocumentAttributeFilename = _find_telethon_attribute("DocumentAttributeFilename")
DocumentAttributeAudio = _find_telethon_attribute("DocumentAttributeAudio")

# --- CONFIG ---
APP_NAME = "TelegramAudioDownloader"
KEYRING_SERVICE_NAME = "telegram-audio-downloader-key"
DB_NAME = "telegram_audio_downloader.db"
DEFAULT_DOWNLOAD_FOLDER = os.path.join(os.path.expanduser("~"), "Telegram_Audio_Downloads")

# --- API KEYS ---
API_ID = 123456  # REPLACE THIS WITH YOUR API ID FROM my.telegram.org
API_HASH = "YOUR_API_HASH_HERE"  # REPLACE THIS WITH YOUR API HASH

# --- HELPER FUNCTIONS ---
def format_size(size_bytes: int) -> str:
    if not isinstance(size_bytes, (int, float)) or size_bytes < 0: return "0B"
    if size_bytes == 0: return "0B"
    size_name = ("B", "KB", "MB", "GB", "TB")
    i = 0
    while size_bytes >= 1024 and i < len(size_name) - 1:
        size_bytes /= 1024.0
        i += 1
    return f"{size_bytes:.2f} {size_name[i]}"

def sanitize_filename(filename: str) -> str:
    return re.sub(r'[<>:"/\\|?*]', '_', filename)

def get_file_hash(filepath: str) -> str:
    sha256 = hashlib.sha256()
    try:
        with open(filepath, 'rb') as f:
            while chunk := f.read(4096): sha256.update(chunk)
        return sha256.hexdigest()
    except: return "Error"

def get_chat_display_name(entity: Any) -> str:
    if not entity: return "Unknown"
    if hasattr(entity, 'title'): return entity.title 
    if hasattr(entity, 'first_name'):
        name = entity.first_name or ""
        if hasattr(entity, 'last_name') and entity.last_name: name += f" {entity.last_name}"
        if name: return name 
    if hasattr(entity, 'username') and entity.username: return entity.username 
    return "Unknown"

# --- ENCRYPTION ---
def get_master_key() -> bytes:
    try:
        stored_key_b64_str = keyring.get_password(KEYRING_SERVICE_NAME, "master_key")
        if stored_key_b64_str:
            key_bytes = stored_key_b64_str.encode('utf-8')
            Fernet(key_bytes)
            return key_bytes 
    except Exception: pass

    QMessageBox.information(None, "Security", "First-Time Setup: Create a master password.")
    passphrase, ok = QInputDialog.getText(None, "Create Master Password", "Enter password:", QLineEdit.EchoMode.Password)
    if not ok or not passphrase: sys.exit(1)

    salt = b'telegram-audio-downloader-salt'
    kdf = PBKDF2HMAC(algorithm=hashes.SHA256(), length=32, salt=salt, iterations=100000, backend=default_backend())
    b64_key = base64.urlsafe_b64encode(kdf.derive(passphrase.encode()))
    keyring.set_password(KEYRING_SERVICE_NAME, "master_key", b64_key.decode('utf-8'))
    return b64_key

def encrypt_data(data: str, key: bytes) -> bytes:
    return Fernet(key).encrypt(data.encode('utf-8'))

def decrypt_data(token: bytes, key: bytes) -> Optional[str]:
    try: return Fernet(key).decrypt(token).decode('utf-8')
    except: return None

# --- DATABASE ---
def get_db_connection() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_NAME)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON;")
    return conn

def create_tables():
    with get_db_connection() as conn:
        conn.execute('CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT)')
        conn.execute('CREATE TABLE IF NOT EXISTS user_session (id INTEGER PRIMARY KEY, phone TEXT UNIQUE NOT NULL, session_encrypted BLOB NOT NULL, is_active BOOLEAN DEFAULT 0)')
        conn.execute('CREATE TABLE IF NOT EXISTS chats (chat_id INTEGER PRIMARY KEY, name TEXT, last_scanned TIMESTAMP)')
        conn.execute('''CREATE TABLE IF NOT EXISTS audio_files (
            message_id INTEGER NOT NULL, chat_id INTEGER NOT NULL, filename TEXT NOT NULL, file_size INTEGER NOT NULL,
            sender TEXT, date TIMESTAMP, status TEXT NOT NULL DEFAULT 'pending',
            bytes_downloaded INTEGER DEFAULT 0, progress_percent INTEGER DEFAULT 0, local_path TEXT, sha256_hash TEXT, error_message TEXT, downloaded_at TIMESTAMP)''')
        try: conn.execute("SELECT downloaded_at FROM audio_files LIMIT 1")
        except sqlite3.OperationalError: conn.execute("ALTER TABLE audio_files ADD COLUMN downloaded_at TIMESTAMP")
        conn.commit()

def get_setting_db(key, default=None):
    with get_db_connection() as conn:
        row = conn.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
        return row['value'] if row else default

def set_setting_db(key, value):
    with get_db_connection() as conn:
        conn.execute("INSERT INTO settings (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value", (key, value))
        conn.commit()

def save_session_db(phone, session_string, key):
    encrypted_session = encrypt_data(session_string, key)
    with get_db_connection() as conn:
        conn.execute("UPDATE user_session SET is_active = 0")
        conn.execute("INSERT INTO user_session (phone, session_encrypted, is_active) VALUES (?, ?, 1) ON CONFLICT(phone) DO UPDATE SET session_encrypted = excluded.session_encrypted, is_active = 1", (phone, encrypted_session))
        conn.commit()

def load_active_session_db(key):
    with get_db_connection() as conn:
        row = conn.execute("SELECT phone, session_encrypted FROM user_session WHERE is_active = 1 LIMIT 1").fetchone()
    if row:
        session_string = decrypt_data(row['session_encrypted'], key)
        if session_string: return row['phone'], session_string
        else: delete_session_db(row['phone'])
    return None

def delete_session_db(phone):
    with get_db_connection() as conn:
        conn.execute("DELETE FROM user_session WHERE phone = ?", (phone,))
        conn.commit()

def add_chat_db(chat_id, name):
    with get_db_connection() as conn:
        conn.execute("INSERT OR IGNORE INTO chats (chat_id, name) VALUES (?, ?)", (chat_id, name))
        conn.commit()

def add_file_batch_db(file_list):
    if not file_list: return
    data = [(f['message_id'], f['chat_id'], f['filename'], f['file_size'], f.get('sender'), f.get('date')) for f in file_list]
    with get_db_connection() as conn:
        conn.executemany("INSERT OR IGNORE INTO audio_files (message_id, chat_id, filename, file_size, sender, date) VALUES (?, ?, ?, ?, ?, ?)", data)
        conn.commit()

def get_files_by_chat_db(chat_id):
    with get_db_connection() as conn:
        return conn.execute("SELECT * FROM audio_files WHERE chat_id = ? ORDER BY date DESC", (chat_id,)).fetchall()

def get_completed_files_db(chat_id):
    with get_db_connection() as conn:
        return conn.execute("SELECT * FROM audio_files WHERE chat_id = ? AND status = 'complete'", (chat_id,)).fetchall()

def get_files_by_keys_db(file_keys):
    if not file_keys: return []
    placeholders = " OR ".join(["(message_id = ? AND chat_id = ?)"] * len(file_keys))
    params = [item for t in file_keys for item in t]
    with get_db_connection() as conn:
        return conn.execute(f"SELECT * FROM audio_files WHERE {placeholders}", params).fetchall()

def update_file_progress_db(message_id, chat_id, bytes_dl, percent, status='downloading'):
    with get_db_connection() as conn:
        conn.execute("UPDATE audio_files SET bytes_downloaded = ?, progress_percent = ?, status = ? WHERE message_id = ? AND chat_id = ?", (bytes_dl, percent, status, message_id, chat_id))
        conn.commit()

def mark_file_complete_db(message_id, chat_id, local_path, file_hash):
    with get_db_connection() as conn:
        conn.execute("UPDATE audio_files SET status = 'complete', local_path = ?, sha256_hash = ?, progress_percent = 100, error_message = NULL, downloaded_at = ? WHERE message_id = ? AND chat_id = ?", (local_path, file_hash, datetime.now(timezone.utc).isoformat(), message_id, chat_id))
        conn.commit()

def update_file_local_path_db(message_id, chat_id, new_local_path):
    with get_db_connection() as conn:
        conn.execute("UPDATE audio_files SET local_path = ? WHERE message_id = ? AND chat_id = ?", (new_local_path, message_id, chat_id))
        conn.commit()

def mark_file_error_db(message_id, chat_id, error_msg, reset_path=True):
    sql = "UPDATE audio_files SET status = 'error', error_message = ? " + (", local_path = NULL, sha256_hash = NULL " if reset_path else "") + "WHERE message_id = ? AND chat_id = ?"
    with get_db_connection() as conn:
        conn.execute(sql, (error_msg, message_id, chat_id))
        conn.commit()

def reset_file_pending_db(message_id, chat_id):
    """Resets a file status to pending so it reappears in the list."""
    with get_db_connection() as conn:
        conn.execute("UPDATE audio_files SET status = 'pending', progress_percent = 0, bytes_downloaded = 0 WHERE message_id = ? AND chat_id = ?", (message_id, chat_id))
        conn.commit()

def reset_stuck_downloads_db():
    with get_db_connection() as conn:
        conn.execute("UPDATE audio_files SET status = 'pending', progress_percent = 0 WHERE status = 'downloading'")
        conn.commit()

# --- THREADS (Detailed Logs) ---

class BaseTelethonThread(QThread):
    error_signal = pyqtSignal(str)
    def __init__(self, client, parent=None):
        super().__init__(parent)
        self.client = client
        self.is_cancelled = False
        self.loop = None
    def cancel(self):
        logger.info(f"Thread {self.__class__.__name__} cancel requested.")
        self.is_cancelled = True
        if self.loop and self.loop.is_running():
            for task in asyncio.all_tasks(self.loop): task.cancel()
    def run(self):
        try:
            if self.client._loop:
                self.loop = self.client._loop
                asyncio.set_event_loop(self.loop)
            else:
                self.loop = asyncio.new_event_loop()
                asyncio.set_event_loop(self.loop)
                self.client._loop = self.loop 
            self.loop.run_until_complete(self.async_task())
        except asyncio.CancelledError:
            logger.info(f"Thread {self.__class__.__name__} was cancelled.")
        except Exception as e:
            if not self.is_cancelled:
                logger.error(f"Error in {self.__class__.__name__}: {e}", exc_info=True)
                self.error_signal.emit(str(e))
    async def async_task(self): raise NotImplementedError

class AuthThread(BaseTelethonThread):
    auth_successful = pyqtSignal(str); auth_failed = pyqtSignal(str)
    needs_phone = pyqtSignal(); needs_code = pyqtSignal(); needs_password = pyqtSignal(str)
    def __init__(self, client, key, parent=None):
        super().__init__(client, parent)
        self.phone_number = None; self.code = None; self.password = None; self.encryption_key = key
        self._phone_event = asyncio.Event(); self._code_event = asyncio.Event(); self._password_event = asyncio.Event()
    def provide_phone(self, phone): self.phone_number = phone; self.loop.call_soon_threadsafe(self._phone_event.set)
    def provide_code(self, code): self.code = code; self.loop.call_soon_threadsafe(self._code_event.set)
    def provide_password(self, password): self.password = password; self.loop.call_soon_threadsafe(self._password_event.set)
    async def async_task(self):
        logger.info("Starting authentication flow...")
        await self.client.start(
            phone=lambda: (self.needs_phone.emit(), self._phone_event.wait(), self._phone_event.clear(), self.phone_number)[-1],
            code_callback=lambda: (self.needs_code.emit(), self._code_event.wait(), self._code_event.clear(), self.code)[-1],
            password=lambda h: (self.needs_password.emit(h or "Password"), self._password_event.wait(), self._password_event.clear(), self.password)[-1]
        )
        if await self.client.is_user_authorized():
            phone = (await self.client.get_me()).phone
            logger.info("Authentication successful.")
            save_session_db(phone, self.client.session.save(), self.encryption_key)
            self.auth_successful.emit(phone)
        else: self.auth_failed.emit("Authentication failed.")

class FetchChatsThread(BaseTelethonThread):
    chats_fetched = pyqtSignal(list)
    async def async_task(self):
        if not await self.client.is_user_authorized(): return
        logger.info("Fetching chats from Telegram...")
        dialogs = await self.client.get_dialogs()
        chats_data = []
        for dialog in dialogs:
            if self.is_cancelled: break
            is_bot = dialog.entity.bot if hasattr(dialog.entity, 'bot') else False
            add_chat_db(dialog.id, dialog.name)
            chats_data.append({"id": dialog.id, "name": dialog.name, "entity": dialog.entity, "is_user": dialog.is_user, "is_group": dialog.is_group, "is_channel": dialog.is_channel, "is_bot": is_bot})
        logger.info(f"Fetched {len(chats_data)} chats.")
        self.chats_fetched.emit(chats_data)

class FetchAudioThread(BaseTelethonThread):
    scan_progress = pyqtSignal(str); scan_complete = pyqtSignal(int)
    def __init__(self, client, entity, strategy, parent=None):
        super().__init__(client, parent); self.chat_entity = entity; self.strategy = strategy
    async def async_task(self):
        if not await self.client.is_user_authorized(): return
        logger.info(f"Scanning chat '{get_chat_display_name(self.chat_entity)}'...")
        count = 0; batch = []
        filt = InputMessagesFilterAudio if self.strategy == "server" else None
        async for message in self.client.iter_messages(self.chat_entity, filter=filt):
            if self.is_cancelled: break
            if not (message.audio or message.voice): continue
            attr = next((a for a in (message.audio or message.voice).attributes if isinstance(a, DocumentAttributeFilename)), None)
            fname = attr.file_name if attr else f"audio_{message.id}.ogg"
            sender = get_chat_display_name(message.sender) if message.sender else "Unknown"
            batch.append({"message_id": message.id, "chat_id": self.chat_entity.id, "filename": sanitize_filename(fname), "file_size": (message.audio or message.voice).size, "sender": sender, "date": message.date.replace(tzinfo=timezone.utc).isoformat()})
            count += 1
            if len(batch) >= 100:
                add_file_batch_db(batch); self.scan_progress.emit(f"Found {count} files..."); batch = []
        if batch: add_file_batch_db(batch)
        self.scan_complete.emit(count)

class DownloadFilesThread(BaseTelethonThread):
    file_download_started = pyqtSignal(int, int)
    file_progress = pyqtSignal(int, int, int)
    file_download_complete = pyqtSignal(int, int, str, str)
    file_download_error = pyqtSignal(int, int, str)
    all_downloads_finished = pyqtSignal()
    
    def __init__(self, client, file_rows, download_folder, rename_template, file_strategy, parent=None):
        super().__init__(client, parent)
        self.file_rows = file_rows; self.download_folder_path = download_folder
        self.rename_template = rename_template; self.file_strategy = file_strategy
        self._pause_event = asyncio.Event(); self._pause_event.set()
        self._current_download_info = None
        self._last_update_time = 0

    def pause_download(self):
        logger.info("Pausing download thread...")
        if self.loop: self.loop.call_soon_threadsafe(self._pause_event.clear)

    def resume_download(self):
        logger.info("Resuming download thread...")
        if self.loop: self.loop.call_soon_threadsafe(self._pause_event.set)

    # --- FIX: Forces thread to unpause if cancelled so it can exit ---
    def cancel(self):
        super().cancel()
        self.resume_download()

    async def _progress_callback(self, current, total):
        await self._pause_event.wait()
        now = time.time()
        # Throttle: max 10 updates/sec to prevent GUI freeze/giggles
        if total > 0 and self._current_download_info and (now - self._last_update_time > 0.1 or current == total):
            self._last_update_time = now
            pct = int((current / total) * 100)
            QMetaObject.invokeMethod(self, "emit_file_progress_slot", Qt.ConnectionType.QueuedConnection, Q_ARG(int, self._current_download_info[0]), Q_ARG(int, self._current_download_info[1]), Q_ARG(int, pct))

    @pyqtSlot(int, int, int)
    def emit_file_progress_slot(self, mid, cid, pct): self.file_progress.emit(mid, cid, pct)

    async def async_task(self):
        if not os.path.exists(self.download_folder_path): os.makedirs(self.download_folder_path)
        try:
            for row in self.file_rows:
                if self.is_cancelled: break
                await self._pause_event.wait()
                self._current_download_info = (row['message_id'], row['chat_id'])
                self._last_update_time = 0
                
                final_filename = row['filename']
                # Calculate target path
                if self.file_strategy in ("rename", "rename_and_timestamp"):
                    dt = "UnknownDate"
                    if row['date']: dt = datetime.fromisoformat(row['date']).strftime("%Y-%m-%d_%H%M%S")
                    base, ext = os.path.splitext(row['filename'])
                    final_filename = self.rename_template.replace("{filename}", base).replace("{message_id}", str(row['message_id'])).replace("{chat_id}", str(row['chat_id'])).replace("{sender}", sanitize_filename(row['sender'] or "Unknown")).replace("{date}", dt)
                    if not final_filename.endswith(ext): final_filename += ext
                    final_filename = sanitize_filename(final_filename)

                target_path = os.path.join(self.download_folder_path, final_filename)
                
                try:
                    if os.path.exists(target_path) and os.path.getsize(target_path) == row['file_size']:
                        mark_file_complete_db(row['message_id'], row['chat_id'], target_path, get_file_hash(target_path))
                        self.file_download_complete.emit(row['message_id'], row['chat_id'], target_path, "Existing")
                        continue

                    self.file_download_started.emit(row['message_id'], row['chat_id'])
                    message = await self.client.get_messages(row['chat_id'], ids=row['message_id'])
                    logger.info(f"Downloading '{final_filename}'...")
                    
                    try:
                        await self.client.download_media(message, file=target_path, progress_callback=self._progress_callback)
                    except asyncio.CancelledError:
                        logger.info("Download cancelled inside inner loop.")
                        raise # Re-raise to enter outer except block

                    if self.file_strategy in ("timestamp", "rename_and_timestamp") and row['date']:
                        ts = datetime.fromisoformat(row['date']).timestamp()
                        os.utime(target_path, (ts, ts))

                    h = get_file_hash(target_path)
                    mark_file_complete_db(row['message_id'], row['chat_id'], target_path, h)
                    self.file_download_complete.emit(row['message_id'], row['chat_id'], target_path, h)
                
                except asyncio.CancelledError:
                    logger.info(f"Download of {final_filename} cancelled. Resetting status.")
                    if os.path.exists(target_path + ".part"):
                        try: os.remove(target_path + ".part")
                        except: pass
                    # FIX: Reset DB so file doesn't vanish
                    reset_file_pending_db(row['message_id'], row['chat_id'])
                    break 

                except Exception as e:
                    logger.error(f"Download error: {e}")
                    mark_file_error_db(row['message_id'], row['chat_id'], str(e), False)
                    self.file_download_error.emit(row['message_id'], row['chat_id'], str(e))
        finally:
            self.all_downloads_finished.emit()

class FileProcessorThread(QThread):
    file_processed = pyqtSignal(str); all_files_processed = pyqtSignal()
    def __init__(self, file_rows, download_folder, rename_template, file_strategy, parent=None):
        super().__init__(parent); self.file_rows = file_rows; self.download_folder = download_folder
        self.rename_template = rename_template; self.file_strategy = file_strategy
    def run(self):
        for row in self.file_rows:
            r_dict = dict(row)
            current_path = r_dict.get('local_path')
            if not current_path or not os.path.exists(current_path): continue
            
            # Rename
            if self.file_strategy in ("rename", "rename_and_timestamp"):
                dt = "Unknown"
                if r_dict['date']: dt = datetime.fromisoformat(r_dict['date']).strftime("%Y-%m-%d_%H%M%S")
                base, ext = os.path.splitext(r_dict['filename'])
                new_name = self.rename_template.replace("{filename}", base).replace("{date}", dt).replace("{sender}", sanitize_filename(r_dict['sender'] or "")).replace("{message_id}", str(r_dict['message_id']))
                if not new_name.endswith(ext): new_name += ext
                new_path = os.path.join(self.download_folder, sanitize_filename(new_name))
                if new_path != current_path:
                    try:
                        os.rename(current_path, new_path)
                        update_file_local_path_db(r_dict['message_id'], r_dict['chat_id'], new_path)
                        current_path = new_path
                        self.file_processed.emit(f"Renamed: {os.path.basename(current_path)}")
                    except Exception as e: self.file_processed.emit(f"Rename Error: {e}")
            
            # Timestamp
            if self.file_strategy in ("timestamp", "rename_and_timestamp") and r_dict['date']:
                try:
                    ts = datetime.fromisoformat(r_dict['date']).timestamp()
                    os.utime(current_path, (ts, ts))
                    self.file_processed.emit(f"Timestamp set: {os.path.basename(current_path)}")
                except Exception: pass
        self.all_files_processed.emit()

class VerifyFilesThread(QThread):
    verification_complete = pyqtSignal(int)
    def __init__(self, chat_id, parent=None): super().__init__(parent); self.chat_id = chat_id
    def run(self):
        files = get_completed_files_db(self.chat_id); missing = 0
        for row in files:
            if not row['local_path'] or not os.path.exists(row['local_path']):
                mark_file_error_db(row['message_id'], row['chat_id'], "Missing", False)
                missing += 1
        self.verification_complete.emit(missing)

# --- CUSTOM TREE ITEMS ---
class AudioFileItem(QTreeWidgetItem):
    def __lt__(self, other):
        col = self.treeWidget().sortColumn()
        v1 = self.data(col, Qt.ItemDataRole.UserRole); v2 = other.data(col, Qt.ItemDataRole.UserRole)
        if v1 is not None and v2 is not None: return v1 < v2
        return self.text(col) < other.text(col)

class DownloadedFileItem(QTreeWidgetItem):
    def __lt__(self, other): return AudioFileItem.__lt__(self, other)

class FilesFolderItem(QTreeWidgetItem):
    def __lt__(self, other): return AudioFileItem.__lt__(self, other)

# --- MAIN GUI ---
class TelegramDownloaderApp(QMainWindow):
    def __init__(self):
        super().__init__()
        create_tables(); reset_stuck_downloads_db()
        self.setWindowTitle(f"{APP_NAME} (v29)")
        self.setGeometry(100, 100, 1200, 800)
        self.client = None; self.current_phone = None; self.encryption_key = None
        self.download_folder = get_setting_db("download_folder", DEFAULT_DOWNLOAD_FOLDER)
        self.chats = []; self.selected_chat_entity = None
        self.item_map = {}; self.progress_bar_map = {}
        self.current_batch_total = 0; self.current_batch_count = 0; self.is_paused = False
        self.initUI(); self.start_app_flow()

    def initUI(self):
        self.central_widget = QWidget(); self.setCentralWidget(self.central_widget)
        main_layout = QVBoxLayout(self.central_widget)

        # 1. Top Bar
        top_controls_layout = QHBoxLayout()
        self.auth_status_label = QLabel("Status: Initializing...")
        top_controls_layout.addWidget(self.auth_status_label)
        self.logout_button = QPushButton("Log Out / Switch Account"); self.logout_button.clicked.connect(self.logout); self.logout_button.setEnabled(False)
        top_controls_layout.addWidget(self.logout_button)
        main_layout.addLayout(top_controls_layout)

        # 2. Filters
        chat_filter_layout = QHBoxLayout()
        chat_filter_layout.addWidget(QLabel("Filter Chats:"))
        self.chat_category_combo = QComboBox(); self.chat_category_combo.addItems(["All Chats", "Personal Chats", "Groups", "Channels", "Bots"])
        self.chat_category_combo.currentIndexChanged.connect(self.update_chat_list_display)
        chat_filter_layout.addWidget(self.chat_category_combo)
        self.chat_search_box = QLineEdit(); self.chat_search_box.setPlaceholderText("Search by name..."); self.chat_search_box.textChanged.connect(self.update_chat_list_display)
        chat_filter_layout.addWidget(self.chat_search_box, 1)
        main_layout.addLayout(chat_filter_layout)

        # 3. Chat Selection & Scan
        scan_layout = QHBoxLayout()
        self.chat_combo = QComboBox(); self.chat_combo.currentIndexChanged.connect(self.on_chat_selected)
        scan_layout.addWidget(self.chat_combo, 1)
        self.scan_strategy_combo = QComboBox(); self.scan_strategy_combo.addItem("Server Filter (Fast)", "server"); self.scan_strategy_combo.addItem("Local Filter (Slow)", "local")
        scan_layout.addWidget(self.scan_strategy_combo)
        self.fetch_files_button = QPushButton("Scan Chat for New Audio"); self.fetch_files_button.clicked.connect(self.trigger_fetch_audio_files)
        scan_layout.addWidget(self.fetch_files_button)
        self.cancel_scan_button = QPushButton("Cancel Scan"); self.cancel_scan_button.clicked.connect(self.cancel_fetch_audio_files); self.cancel_scan_button.setEnabled(False)
        scan_layout.addWidget(self.cancel_scan_button)
        main_layout.addLayout(scan_layout)

        # 4. Download Options
        options_layout = QHBoxLayout()
        options_layout.addWidget(QLabel("Download Folder:"))
        self.download_folder_edit = QLineEdit(self.download_folder); self.download_folder_edit.setReadOnly(True)
        options_layout.addWidget(self.download_folder_edit, 1)
        browse_button = QPushButton("Browse..."); browse_button.clicked.connect(self.select_download_folder)
        options_layout.addWidget(browse_button)
        main_layout.addLayout(options_layout)
        
        rename_layout = QHBoxLayout()
        rename_layout.addWidget(QLabel("File Handling Strategy:"))
        self.file_strategy_combo = QComboBox()
        self.file_strategy_combo.addItem("Do Nothing", "do_nothing")
        self.file_strategy_combo.addItem("Rename AND Set Timestamp", "rename_and_timestamp")
        self.file_strategy_combo.addItem("Rename using Template", "rename")
        self.file_strategy_combo.addItem("Set Timestamp", "timestamp")
        self.file_strategy_combo.currentIndexChanged.connect(self.on_file_strategy_changed)
        rename_layout.addWidget(self.file_strategy_combo)
        self.rename_template_label = QLabel("Rename Template:"); rename_layout.addWidget(self.rename_template_label)
        self.rename_template_edit = QLineEdit("{date}_{sender}_{filename}"); rename_layout.addWidget(self.rename_template_edit, 1)
        main_layout.addLayout(rename_layout)

        # 5. Tabs
        self.tab_widget = QTabWidget(); main_layout.addWidget(self.tab_widget, 1)

        # Tab 1: To Download
        self.downloading_tab = QWidget(); dl_layout = QVBoxLayout(self.downloading_tab)
        self.downloading_tree = QTreeWidget(); self.downloading_tree.setHeaderLabels(["", "File Name", "Date", "Size", "Status", "Progress"])
        self.downloading_tree.header().setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        dl_layout.addWidget(self.downloading_tree)
        
        # Selection & Batch Info (Restored)
        sel_layout = QHBoxLayout()
        self.selection_info_label = QLabel("Selected: 0 files (0 B)")
        sel_layout.addWidget(self.selection_info_label, 1, Qt.AlignmentFlag.AlignRight)
        self.download_progress_label = QLabel(""); self.download_progress_label.setStyleSheet("font-weight: bold;")
        sel_layout.addWidget(self.download_progress_label, 1, Qt.AlignmentFlag.AlignRight)
        dl_layout.addLayout(sel_layout)

        # Control Buttons (Restored)
        dl_controls = QHBoxLayout()
        self.select_all_button = QPushButton("Select All Pending"); self.select_all_button.clicked.connect(self.select_all_files)
        dl_controls.addWidget(self.select_all_button)
        self.deselect_all_button = QPushButton("Deselect All"); self.deselect_all_button.clicked.connect(self.deselect_all_files)
        dl_controls.addWidget(self.deselect_all_button)
        dl_controls.addStretch()
        self.download_button = QPushButton("Start Download"); self.download_button.clicked.connect(self.start_download)
        dl_controls.addWidget(self.download_button)
        self.pause_button = QPushButton("Pause"); self.pause_button.clicked.connect(self.pause_download); self.pause_button.setEnabled(False)
        dl_controls.addWidget(self.pause_button)
        self.resume_button = QPushButton("Resume"); self.resume_button.clicked.connect(self.resume_download); self.resume_button.setEnabled(False)
        dl_controls.addWidget(self.resume_button)
        self.cancel_button = QPushButton("Cancel"); self.cancel_button.clicked.connect(self.cancel_download); self.cancel_button.setEnabled(False)
        dl_controls.addWidget(self.cancel_button)
        dl_layout.addLayout(dl_controls)
        self.tab_widget.addTab(self.downloading_tab, "To Download")

        # Tab 2: Downloaded
        self.downloaded_tab = QWidget(); done_layout = QVBoxLayout(self.downloaded_tab)
        self.downloaded_tree = QTreeWidget(); self.downloaded_tree.setHeaderLabels(["File Name", "Sent Date", "Size", "Local Path", "SHA256 Hash", "Downloaded At"])
        self.downloaded_tree.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.downloaded_tree.header().setSectionResizeMode(3, QHeaderView.ResizeMode.Stretch)
        done_layout.addWidget(self.downloaded_tree)
        
        export_layout = QHBoxLayout()
        self.verify_files_button = QPushButton("Verify Local Files"); self.verify_files_button.clicked.connect(self.trigger_verify_files)
        export_layout.addWidget(self.verify_files_button)
        self.process_files_button = QPushButton("Apply Strategy to Selected"); self.process_files_button.clicked.connect(self.trigger_apply_file_strategy)
        export_layout.addWidget(self.process_files_button)
        done_layout.addLayout(export_layout)
        self.tab_widget.addTab(self.downloaded_tab, "Downloaded")

        # Tab 3: Files in Folder
        self.files_folder_tab = QWidget(); folder_layout = QVBoxLayout(self.files_folder_tab)
        self.files_folder_tree = QTreeWidget(); self.files_folder_tree.setHeaderLabels(["File Name", "Size", "Date Modified", "State"])
        self.files_folder_tree.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.files_folder_tree.header().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        folder_layout.addWidget(self.files_folder_tree)
        
        # Folder Actions
        folder_act_layout = QHBoxLayout()
        self.btn_folder_strategy = QPushButton("Apply Strategy to Selected")
        self.btn_folder_strategy.clicked.connect(self.trigger_apply_file_strategy_folder)
        folder_act_layout.addWidget(self.btn_folder_strategy)
        folder_act_layout.addStretch()
        folder_layout.addLayout(folder_act_layout)
        self.tab_widget.addTab(self.files_folder_tab, "Files in Folder")

        # 6. Log
        self.log_area = QTextEdit(); self.log_area.setReadOnly(True); self.log_area.setFixedHeight(150)
        main_layout.addWidget(self.log_area)
        self.log_message("Welcome to TelegramAudioDownloader. Initializing...")

    def log_message(self, message: str):
        logger.info(message); self.log_area.append(f"[{datetime.now().strftime('%H:%M:%S')}] {message}")

    # --- STATE MANAGEMENT ---
    def set_controls_state(self, is_downloading=False, is_scanning=False, is_processing=False, is_verifying=False):
        busy = is_downloading or is_scanning or is_processing or is_verifying
        
        self.chat_combo.setEnabled(not busy)
        self.fetch_files_button.setEnabled(not busy and bool(self.selected_chat_entity))
        self.download_button.setEnabled(not busy and bool(self.selected_chat_entity))
        self.btn_folder_strategy.setEnabled(not busy)
        self.process_files_button.setEnabled(not busy)
        
        if is_downloading:
            self.pause_button.setEnabled(not self.is_paused)
            self.resume_button.setEnabled(self.is_paused)
            self.cancel_button.setEnabled(True)
        else:
            self.pause_button.setEnabled(False)
            self.resume_button.setEnabled(False)
            self.cancel_button.setEnabled(False)

        self.cancel_scan_button.setEnabled(is_scanning)

    # --- APP LOGIC ---
    def start_app_flow(self):
        self.encryption_key = get_master_key()
        session_data = load_active_session_db(self.encryption_key)
        if session_data:
            self.current_phone, s_str = session_data
            self.log_message(f"Resuming session for {self.current_phone}...")
            self.client = TelegramClient(StringSession(s_str), API_ID, API_HASH, loop=None)
            self.worker_thread = QThread()
            self.worker = AuthCheckWorker(self.client)
            self.worker.moveToThread(self.worker_thread)
            self.worker.auth_check_success.connect(self.on_auth_success)
            self.worker.auth_check_failed.connect(self.on_auth_failed)
            self.worker_thread.started.connect(self.worker.run)
            self.worker_thread.start()
        else:
            self.start_authentication()

    def start_authentication(self):
        self.log_message("Starting new authentication...")
        self.client = TelegramClient(StringSession(), API_ID, API_HASH, loop=None)
        self.auth_thread = AuthThread(self.client, self.encryption_key)
        self.auth_thread.auth_successful.connect(self.on_auth_success)
        self.auth_thread.auth_failed.connect(lambda e: self.log_message(f"Auth failed: {e}"))
        self.auth_thread.needs_phone.connect(lambda: self.auth_thread.provide_phone(QInputDialog.getText(self, "Phone", "Phone (+1xx):")[0]))
        self.auth_thread.needs_code.connect(lambda: self.auth_thread.provide_code(QInputDialog.getText(self, "Code", "Code:")[0]))
        self.auth_thread.needs_password.connect(lambda h: self.auth_thread.provide_password(QInputDialog.getText(self, "2FA", f"Password ({h}):", QLineEdit.EchoMode.Password)[0]))
        self.auth_thread.start()

    @pyqtSlot(str)
    def on_auth_success(self, phone):
        self.current_phone = phone
        self.auth_status_label.setText(f"Status: Authenticated as {phone}")
        self.logout_button.setEnabled(True)
        self.log_message("Authentication successful. Fetching chats...")
        self.fetch_chats_thread = FetchChatsThread(self.client)
        self.fetch_chats_thread.chats_fetched.connect(self.on_chats_fetched)
        self.fetch_chats_thread.start()

    @pyqtSlot(str)
    def on_auth_failed(self, err):
        self.log_message(f"Session verification failed: {err}")
        delete_session_db(self.current_phone)
        self.start_authentication()

    @pyqtSlot()
    def logout(self):
        delete_session_db(self.current_phone); sys.exit(0)

    @pyqtSlot(list)
    def on_chats_fetched(self, chats):
        self.chats = sorted(chats, key=lambda x: x['name'])
        self.log_message(f"Successfully fetched {len(self.chats)} chats.")
        self.update_chat_list_display()

    @pyqtSlot()
    def update_chat_list_display(self):
        cat = self.chat_category_combo.currentText(); search = self.chat_search_box.text().lower()
        self.chat_combo.blockSignals(True); self.chat_combo.clear(); self.chat_combo.addItem("--- Select Chat ---", None)
        for c in self.chats:
            match = True
            if cat == "Personal Chats" and not c['is_user']: match = False
            if cat == "Groups" and not c['is_group']: match = False
            if cat == "Channels" and not c['is_channel']: match = False
            if cat == "Bots" and not c['is_bot']: match = False
            if match and (not search or search in c['name'].lower()):
                self.chat_combo.addItem(c['name'], c['id'])
        self.chat_combo.blockSignals(False)

    @pyqtSlot(int)
    def on_chat_selected(self, idx):
        if idx <= 0: return
        cid = self.chat_combo.itemData(idx)
        self.selected_chat_entity = next((c['entity'] for c in self.chats if c['id'] == cid), None)
        self.populate_file_lists()
        self.set_controls_state()

    def populate_file_lists(self):
        if not self.selected_chat_entity: return
        cid = self.selected_chat_entity.id
        self.downloading_tree.clear(); self.downloaded_tree.clear(); self.files_folder_tree.clear()
        self.item_map.clear(); self.progress_bar_map.clear()
        
        # FIX: Defined Color
        missing_color = QBrush(QColor(255, 100, 100))

        with get_db_connection() as conn:
            all_files = conn.execute("SELECT * FROM audio_files WHERE chat_id=?", (cid,)).fetchall()

        folder_files = {}
        if os.path.exists(self.download_folder):
            for f in os.listdir(self.download_folder):
                fp = os.path.join(self.download_folder, f)
                if os.path.isfile(fp): folder_files[f] = os.stat(fp)

        path_map = {os.path.normpath(r['local_path']): r for r in all_files if r['status'] == 'complete' and r['local_path']}
        pending_map = {r['filename']: r for r in all_files if r['status'] == 'pending'}
        found_pendings = set()

        # Files in Folder Tab
        for fname, stat in folder_files.items():
            fp = os.path.normpath(os.path.join(self.download_folder, fname))
            item = FilesFolderItem(self.files_folder_tree)
            item.setText(0, fname)
            item.setText(1, format_size(stat.st_size))
            item.setText(2, datetime.fromtimestamp(stat.st_mtime).strftime("%Y-%m-%d %H:%M:%S"))
            
            db_key = None
            if fp in path_map:
                item.setText(3, "✅ Downloaded"); item.setForeground(3, QBrush(QColor("green")))
                db_key = (path_map[fp]['message_id'], path_map[fp]['chat_id'])
            elif fname in pending_map:
                item.setText(3, "✋ Manual/Exists"); item.setForeground(3, QBrush(QColor(200, 150, 0)))
                db_key = (pending_map[fname]['message_id'], pending_map[fname]['chat_id'])
                found_pendings.add(db_key)
            else:
                item.setText(3, "❌ Unrelated"); item.setForeground(3, QBrush(QColor("gray")))
            item.setData(0, Qt.ItemDataRole.UserRole, db_key)
            item.setData(3, Qt.ItemDataRole.UserRole, fp)

        # Main Tabs
        for row in all_files:
            key = (row['message_id'], row['chat_id'])
            if row['status'] == 'complete':
                item = DownloadedFileItem(self.downloaded_tree)
                item.setText(0, row['filename']); item.setData(0, Qt.ItemDataRole.UserRole, key)
                item.setText(1, row['date']); item.setText(2, format_size(row['file_size']))
                item.setText(3, row['local_path']); item.setText(4, row['sha256_hash'][:8])
                item.setText(5, row['downloaded_at'])
                if not os.path.exists(row['local_path'] or ""): item.setForeground(3, missing_color)
            elif key not in found_pendings:
                item = AudioFileItem(self.downloading_tree)
                item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable); item.setCheckState(0, Qt.CheckState.Unchecked)
                item.setText(1, row['filename']); item.setData(0, Qt.ItemDataRole.UserRole, key)
                item.setText(2, row['date']); item.setText(3, format_size(row['file_size']))
                item.setText(4, row['status'])
                if row['status'] == 'error': item.setForeground(4, missing_color)
                p = QProgressBar(); p.setValue(row['progress_percent']); self.downloading_tree.setItemWidget(item, 5, p)
                self.item_map[key] = item; self.progress_bar_map[key] = p
        
        self.downloading_tree.itemChanged.connect(self.update_selection_info)

    def trigger_fetch_audio_files(self):
        if not self.selected_chat_entity: return
        self.set_controls_state(is_scanning=True)
        self.fetch_audio_thread = FetchAudioThread(self.client, self.selected_chat_entity, self.scan_strategy_combo.currentData())
        self.fetch_audio_thread.scan_progress.connect(self.log_message)
        self.fetch_audio_thread.scan_complete.connect(lambda c: (self.log_message(f"Found {c}"), self.populate_file_lists(), self.set_controls_state(is_scanning=False)))
        self.fetch_audio_thread.start()

    def cancel_fetch_audio_files(self):
        if self.fetch_audio_thread: self.fetch_audio_thread.cancel()

    def select_download_folder(self):
        d = QFileDialog.getExistingDirectory(self, "Folder", self.download_folder)
        if d: self.download_folder = d; self.download_folder_edit.setText(d); set_setting_db("download_folder", d); self.populate_file_lists()

    def on_file_strategy_changed(self):
        self.rename_template_edit.setEnabled(self.file_strategy_combo.currentData() in ("rename", "rename_and_timestamp"))

    def update_selection_info(self):
        cnt = 0
        for i in range(self.downloading_tree.topLevelItemCount()):
            if self.downloading_tree.topLevelItem(i).checkState(0) == Qt.CheckState.Checked: cnt += 1
        self.selection_info_label.setText(f"Selected: {cnt}")

    def select_all_files(self):
        for i in range(self.downloading_tree.topLevelItemCount()): self.downloading_tree.topLevelItem(i).setCheckState(0, Qt.CheckState.Checked)
    def deselect_all_files(self):
        for i in range(self.downloading_tree.topLevelItemCount()): self.downloading_tree.topLevelItem(i).setCheckState(0, Qt.CheckState.Unchecked)

    def start_download(self):
        keys = []
        for i in range(self.downloading_tree.topLevelItemCount()):
            it = self.downloading_tree.topLevelItem(i)
            if it.checkState(0) == Qt.CheckState.Checked: keys.append(it.data(0, Qt.ItemDataRole.UserRole))
        if not keys: QMessageBox.warning(self, "Warning", "No files selected!"); return
        
        self.current_batch_total = len(keys)
        self.current_batch_count = 0
        self.download_progress_label.setText(f"Batch: 0 / {self.current_batch_total}")
        
        self.is_paused = False
        self.set_controls_state(is_downloading=True)
        
        rows = get_files_by_keys_db(keys)
        self.dl_thread = DownloadFilesThread(self.client, rows, self.download_folder, self.rename_template_edit.text(), self.file_strategy_combo.currentData())
        self.dl_thread.file_progress.connect(lambda m, c, p: self.progress_bar_map.get((m,c)).setValue(p) if (m,c) in self.progress_bar_map else None)
        self.dl_thread.file_download_complete.connect(self.on_dl_complete)
        self.dl_thread.file_download_error.connect(self.on_dl_error)
        
        # FIX: Guaranteed reset on thread finish
        self.dl_thread.all_downloads_finished.connect(self.on_dl_batch_finished)
        self.dl_thread.finished.connect(self.on_thread_finished_cleanup) # Double safety
        
        self.dl_thread.start()

    def on_dl_complete(self, m, c, p, h):
        self.current_batch_count += 1
        self.download_progress_label.setText(f"Batch: {self.current_batch_count} / {self.current_batch_total}")
        if (m,c) in self.item_map: 
            self.item_map[(m,c)].setText(4, "Done"); self.item_map[(m,c)].setCheckState(0, Qt.CheckState.Unchecked)

    def on_dl_error(self, m, c, e):
        self.current_batch_count += 1
        self.download_progress_label.setText(f"Batch: {self.current_batch_count} / {self.current_batch_total}")
        if (m,c) in self.item_map: 
            self.item_map[(m,c)].setText(4, "Error"); self.item_map[(m,c)].setToolTip(4, e)

    def on_dl_batch_finished(self):
        self.log_message("Batch finished.")
        self.populate_file_lists()
        self.set_controls_state(is_downloading=False)

    def on_thread_finished_cleanup(self):
        # Ensure buttons are re-enabled even if thread crashes
        self.set_controls_state(is_downloading=False)

    def pause_download(self):
        if self.dl_thread: self.dl_thread.pause_download(); self.is_paused = True; self.set_controls_state(is_downloading=True)
    def resume_download(self):
        if self.dl_thread: self.dl_thread.resume_download(); self.is_paused = False; self.set_controls_state(is_downloading=True)
    def cancel_download(self):
        if self.dl_thread: self.dl_thread.cancel()

    def trigger_verify_files(self):
        if not self.selected_chat_entity: return
        self.v_thread = VerifyFilesThread(self.selected_chat_entity.id)
        self.v_thread.verification_complete.connect(lambda m: (QMessageBox.information(self, "Result", f"Verification complete. Missing: {m}"), self.populate_file_lists()))
        self.v_thread.start()

    # --- STRATEGY APPLICATION LOGIC ---
    def _run_processor(self, rows):
        if self.file_strategy_combo.currentData() == "do_nothing": 
            QMessageBox.warning(self, "Err", "Select a strategy!"); return
        self.set_controls_state(is_processing=True)
        self.proc_thread = FileProcessorThread(rows, self.download_folder, self.rename_template_edit.text(), self.file_strategy_combo.currentData())
        self.proc_thread.file_processed.connect(self.log_message)
        self.proc_thread.all_files_processed.connect(lambda: (self.populate_file_lists(), self.set_controls_state(is_processing=False)))
        self.proc_thread.start()

    def trigger_apply_file_strategy(self): # Downloaded Tab
        keys = [i.data(0, Qt.ItemDataRole.UserRole) for i in self.downloaded_tree.selectedItems()]
        rows = get_files_by_keys_db(keys)
        self._run_processor([dict(r) for r in rows])

    def trigger_apply_file_strategy_folder(self): # Folder Tab
        items = self.files_folder_tree.selectedItems()
        keys = []; pmap = {}
        for it in items:
            k = it.data(0, Qt.ItemDataRole.UserRole)
            p = it.data(3, Qt.ItemDataRole.UserRole)
            if k and p: keys.append(k); pmap[k] = p
        
        if not keys: return
        rows = []
        db_rows = get_files_by_keys_db(keys)
        for r in db_rows:
            d = dict(r)
            if not d['local_path']: d['local_path'] = pmap.get((d['message_id'], d['chat_id']))
            rows.append(d)
        self._run_processor(rows)

class AuthCheckWorker(QObject):
    auth_check_success = pyqtSignal(str); auth_check_failed = pyqtSignal(str)
    def __init__(self, client): super().__init__(); self.client = client
    def run(self):
        loop = asyncio.new_event_loop(); asyncio.set_event_loop(loop); self.client._loop = loop
        try: loop.run_until_complete(self._check())
        except Exception as e: self.auth_check_failed.emit(str(e))
    async def _check(self):
        await self.client.connect()
        if await self.client.is_user_authorized(): self.auth_check_success.emit((await self.client.get_me()).phone)
        else: raise Exception("Not authorized")

if __name__ == '__main__':
    app = QApplication(sys.argv)
    if API_ID == 12345: sys.exit(1)
    w = TelegramDownloaderApp(); w.show()
    sys.exit(app.exec())