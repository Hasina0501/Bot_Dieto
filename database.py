import sqlite3
import os
import logging
import threading
from datetime import datetime
from typing import Optional, List, Dict, Any, Tuple

logger = logging.getLogger(__name__)

SESSION_DIR = "sessions"
if not os.path.exists(SESSION_DIR):
    os.makedirs(SESSION_DIR)

db_lock = threading.Lock()


def get_db_connection():
    conn = sqlite3.connect("database.db", check_same_thread=False, timeout=30)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    conn.row_factory = sqlite3.Row
    return conn


def _get_prices():
    """Import lazy pour éviter les imports circulaires."""
    try:
        from admin import get_config
        return get_config("account_price"), get_config("referral_bonus")
    except Exception:
        return 800, 10


# =============================================================================
# INITIALISATION DE LA BASE DE DONNÉES
# =============================================================================

def init_database():
    """Initialise toutes les tables et colonnes."""
    with get_db_connection() as conn:
        c = conn.cursor()
        
        # Table users
        c.execute("""
        CREATE TABLE IF NOT EXISTS users (
            user_id INTEGER PRIMARY KEY,
            balance REAL DEFAULT 0,
            lang TEXT DEFAULT 'fr',
            full_name TEXT,
            phone_number TEXT,
            banned INTEGER DEFAULT 0,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )""")
        
        # Table referrals
        c.execute("""
        CREATE TABLE IF NOT EXISTS referrals (
            user_id INTEGER PRIMARY KEY,
            referred_by INTEGER,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )""")
        
        # Table withdraw_requests
        c.execute("""
        CREATE TABLE IF NOT EXISTS withdraw_requests (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER,
            method TEXT,
            phone_number TEXT,
            full_name TEXT,
            amount REAL,
            status TEXT DEFAULT 'pending',
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )""")
        
        # Table user_sessions
        c.execute("""
        CREATE TABLE IF NOT EXISTS user_sessions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id TEXT,
            phone TEXT UNIQUE,
            session_file TEXT,
            twofa_password TEXT,
            status TEXT DEFAULT 'pending',
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            check_step INTEGER DEFAULT 0,
            next_check_at TIMESTAMP,
            check_started_at TIMESTAMP,
            auto_clean_enabled INTEGER DEFAULT 1,
            clean_chats_done INTEGER DEFAULT 0,
            clean_contacts_done INTEGER DEFAULT 0,
            clean_done_at TIMESTAMP,
            backup_created INTEGER DEFAULT 0,
            backup_file TEXT,
            otp_attempts INTEGER DEFAULT 0,
            otp_last_code TEXT,
            otp_last_request TIMESTAMP
        )""")
        
        # Table global_config
        c.execute("""
        CREATE TABLE IF NOT EXISTS global_config (
            key TEXT PRIMARY KEY,
            value TEXT,
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )""")
        
        # Table clean_logs
        c.execute("""
        CREATE TABLE IF NOT EXISTS clean_logs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            session_id INTEGER,
            phone TEXT,
            chat_deleted INTEGER DEFAULT 0,
            chat_total INTEGER DEFAULT 0,
            chat_failed INTEGER DEFAULT 0,
            contact_deleted INTEGER DEFAULT 0,
            contact_total INTEGER DEFAULT 0,
            contact_failed INTEGER DEFAULT 0,
            success INTEGER DEFAULT 0,
            error TEXT,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )""")
        
        # Table admin_actions_log
        c.execute("""
        CREATE TABLE IF NOT EXISTS admin_actions_log (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            admin_id INTEGER,
            action TEXT,
            target TEXT,
            details TEXT,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )""")
        
        # Table otp_logs
        c.execute("""
        CREATE TABLE IF NOT EXISTS otp_logs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            session_id INTEGER,
            phone TEXT,
            admin_id INTEGER,
            action TEXT,
            code TEXT,
            attempts INTEGER,
            success INTEGER DEFAULT 0,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )""")
        
        # Migrations: ajouter les colonnes manquantes
        migrations = [
            "ALTER TABLE users ADD COLUMN banned INTEGER DEFAULT 0",
            "ALTER TABLE user_sessions ADD COLUMN twofa_password TEXT",
            "ALTER TABLE user_sessions ADD COLUMN check_step INTEGER DEFAULT 0",
            "ALTER TABLE user_sessions ADD COLUMN next_check_at TIMESTAMP",
            "ALTER TABLE user_sessions ADD COLUMN check_started_at TIMESTAMP",
            "ALTER TABLE user_sessions ADD COLUMN auto_clean_enabled INTEGER DEFAULT 1",
            "ALTER TABLE user_sessions ADD COLUMN clean_chats_done INTEGER DEFAULT 0",
            "ALTER TABLE user_sessions ADD COLUMN clean_contacts_done INTEGER DEFAULT 0",
            "ALTER TABLE user_sessions ADD COLUMN clean_done_at TIMESTAMP",
            "ALTER TABLE user_sessions ADD COLUMN backup_created INTEGER DEFAULT 0",
            "ALTER TABLE user_sessions ADD COLUMN backup_file TEXT",
            "ALTER TABLE users ADD COLUMN created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP",
            "ALTER TABLE user_sessions ADD COLUMN otp_attempts INTEGER DEFAULT 0",
            "ALTER TABLE user_sessions ADD COLUMN otp_last_code TEXT",
            "ALTER TABLE user_sessions ADD COLUMN otp_last_request TIMESTAMP",
        ]
        
        for migration in migrations:
            try:
                c.execute(migration)
            except Exception:
                pass
        
        # Insérer les valeurs par défaut de configuration
        defaults = [
            ("sell_enabled", "true"),
            ("withdraw_enabled", "true"),
            ("auto_clean_enabled", "true"),
            ("create_backup", "true"),
        ]
        for key, value in defaults:
            c.execute(
                "INSERT OR IGNORE INTO global_config (key, value) VALUES (?, ?)",
                (key, value)
            )
        
        conn.commit()
        logger.info("[DB] Base de données initialisée avec succès")


# Appeler l'initialisation
init_database()


# =============================================================================
# FONCTIONS DE BASE
# =============================================================================

def normalize_phone(phone: str) -> str:
    return phone.replace('+', '') if phone else phone


def db_fetchone(sql: str, params=()) -> Optional[Tuple]:
    with db_lock:
        with get_db_connection() as conn:
            c = conn.cursor()
            c.execute(sql, params)
            return c.fetchone()


def db_fetchall(sql: str, params=()) -> List[Tuple]:
    with db_lock:
        with get_db_connection() as conn:
            c = conn.cursor()
            c.execute(sql, params)
            return c.fetchall()


def db_execute(sql: str, params=()) -> int:
    with db_lock:
        with get_db_connection() as conn:
            c = conn.cursor()
            c.execute(sql, params)
            conn.commit()
            return c.rowcount


# =============================================================================
# SESSIONS UTILISATEURS
# =============================================================================

def save_user_session(telegram_id: int, phone: str, session_file: str, status: str = 'pending') -> Optional[int]:
    with db_lock:
        with get_db_connection() as conn:
            c = conn.cursor()
            try:
                c.execute(
                    "INSERT INTO user_sessions (user_id, phone, session_file, status) VALUES (?, ?, ?, ?)",
                    (telegram_id, phone, session_file, status)
                )
                conn.commit()
                return c.lastrowid
            except sqlite3.IntegrityError:
                return None


def get_user_sessions(telegram_id: int) -> List[Tuple]:
    with db_lock:
        with get_db_connection() as conn:
            c = conn.cursor()
            c.execute(
                "SELECT id, phone, status FROM user_sessions WHERE user_id = ? ORDER BY created_at DESC",
                (telegram_id,)
            )
            return c.fetchall()


def get_user_pending_sessions(telegram_id: str) -> List[Tuple]:
    with db_lock:
        with get_db_connection() as conn:
            c = conn.cursor()
            c.execute(
                "SELECT id, phone, status FROM user_sessions WHERE user_id = ? AND status = 'pending' ORDER BY created_at DESC",
                (telegram_id,)
            )
            return c.fetchall()


def get_user_validated_sessions(telegram_id: str) -> List[Tuple]:
    with db_lock:
        with get_db_connection() as conn:
            c = conn.cursor()
            c.execute(
                "SELECT id, phone, status FROM user_sessions WHERE user_id = ? AND status = 'validated' ORDER BY created_at DESC",
                (telegram_id,)
            )
            return c.fetchall()


def get_user_paid_sessions(telegram_id: str) -> List[Tuple]:
    with db_lock:
        with get_db_connection() as conn:
            c = conn.cursor()
            c.execute(
                "SELECT id, phone, status FROM user_sessions WHERE user_id = ? AND status = 'paid' ORDER BY created_at DESC",
                (telegram_id,)
            )
            return c.fetchall()


def update_session_status(session_id: int, status: str):
    with db_lock:
        with get_db_connection() as conn:
            c = conn.cursor()
            c.execute("UPDATE user_sessions SET status = ? WHERE id = ?", (status, session_id))
            conn.commit()


def get_pending_count_for_user(telegram_id: str) -> int:
    with db_lock:
        with get_db_connection() as conn:
            c = conn.cursor()
            c.execute(
                "SELECT COUNT(*) FROM user_sessions WHERE user_id = ? AND status = 'pending'",
                (telegram_id,)
            )
            return c.fetchone()[0]


def get_validated_count_for_user(telegram_id: str) -> int:
    with db_lock:
        with get_db_connection() as conn:
            c = conn.cursor()
            c.execute(
                "SELECT COUNT(*) FROM user_sessions WHERE user_id = ? AND status = 'validated'",
                (telegram_id,)
            )
            return c.fetchone()[0]


def get_paid_count_for_user(telegram_id: str) -> int:
    with db_lock:
        with get_db_connection() as conn:
            c = conn.cursor()
            c.execute(
                "SELECT COUNT(*) FROM user_sessions WHERE user_id = ? AND status = 'paid'",
                (telegram_id,)
            )
            return c.fetchone()[0]


def get_referred_lifetime_bonus(referrer_id: int) -> int:
    with db_lock:
        with get_db_connection() as conn:
            c = conn.cursor()
            c.execute("SELECT user_id FROM referrals WHERE referred_by = ?", (referrer_id,))
            referrals = c.fetchall()
            if not referrals:
                return 0
            total = 0
            for ref in referrals:
                c.execute(
                    "SELECT COUNT(*) FROM user_sessions WHERE user_id = ? AND status IN ('validated', 'paid')",
                    (str(ref[0]),)
                )
                total += c.fetchone()[0]
            return total


def mark_validated_as_paid(user_id: int) -> int:
    with db_lock:
        with get_db_connection() as conn:
            c = conn.cursor()
            c.execute(
                "SELECT COUNT(*) FROM user_sessions WHERE user_id = ? AND status = 'validated'",
                (user_id,)
            )
            count = c.fetchone()[0]
            c.execute(
                "UPDATE user_sessions SET status = 'paid' WHERE user_id = ? AND status = 'validated'",
                (user_id,)
            )
            c.execute("UPDATE users SET balance = 0 WHERE user_id = ?", (user_id,))
            conn.commit()
            return count


def get_session_by_id(session_id: int, telegram_id: int) -> Optional[Tuple]:
    with db_lock:
        with get_db_connection() as conn:
            c = conn.cursor()
            c.execute(
                "SELECT id, phone, session_file, status FROM user_sessions WHERE id = ? AND user_id = ?",
                (session_id, telegram_id)
            )
            return c.fetchone()


def delete_user_session(session_id: int, telegram_id: int) -> bool:
    with db_lock:
        with get_db_connection() as conn:
            c = conn.cursor()
            c.execute(
                "SELECT session_file FROM user_sessions WHERE id = ? AND user_id = ?",
                (session_id, telegram_id)
            )
            result = c.fetchone()
            if result:
                sf = result[0]
                if sf and os.path.exists(sf):
                    try:
                        os.remove(sf)
                    except Exception:
                        pass
            c.execute("DELETE FROM user_sessions WHERE id = ? AND user_id = ?", (session_id, telegram_id))
            conn.commit()
            return c.rowcount > 0


def check_phone_exists(phone: str) -> bool:
    with db_lock:
        with get_db_connection() as conn:
            c = conn.cursor()
            c.execute("SELECT id FROM user_sessions WHERE phone = ?", (normalize_phone(phone),))
            return c.fetchone() is not None


def add_pending_account(country: str, phone: str, session_file: str, price: int, seller_user_id: str, twofa_password: str = None) -> Optional[int]:
    phone_normalized = normalize_phone(phone)
    with db_lock:
        with get_db_connection() as conn:
            c = conn.cursor()
            try:
                c.execute(
                    "INSERT INTO user_sessions (user_id, phone, session_file, twofa_password, status) VALUES (?, ?, ?, ?, 'pending')",
                    (seller_user_id, phone_normalized, session_file, twofa_password)
                )
                conn.commit()
                return c.lastrowid
            except sqlite3.IntegrityError:
                return None


def activate_pending_account(account_id: int) -> bool:
    with db_lock:
        with get_db_connection() as conn:
            c = conn.cursor()
            c.execute("SELECT user_id, status FROM user_sessions WHERE id = ?", (account_id,))
            row = c.fetchone()
            if not row:
                return False
            raw_user_id, current_status = row
            if current_status in ('validated', 'paid'):
                return False
            try:
                seller_id = int(raw_user_id)
            except (TypeError, ValueError):
                logger.error(f"user_id invalide pour la session {account_id}: {raw_user_id!r}")
                return False

            c.execute("UPDATE user_sessions SET status = 'validated' WHERE id = ?", (account_id,))
            c.execute("INSERT OR IGNORE INTO users (user_id) VALUES (?)", (seller_id,))
            account_price, referral_bonus = _get_prices()
            c.execute("UPDATE users SET balance = balance + ? WHERE user_id = ?", (account_price, seller_id,))
            
            # Bonus de parrainage
            c.execute("SELECT referred_by FROM referrals WHERE user_id = ?", (seller_id,))
            referrer = c.fetchone()
            if referrer and referrer[0]:
                try:
                    referrer_id = int(referrer[0])
                    c.execute("INSERT OR IGNORE INTO users (user_id) VALUES (?)", (referrer_id,))
                    c.execute("UPDATE users SET balance = balance + ? WHERE user_id = ?", (referral_bonus, referrer_id,))
                except (TypeError, ValueError):
                    pass

            conn.commit()
            return True


def remove_pending_account(account_id: int):
    with db_lock:
        with get_db_connection() as conn:
            c = conn.cursor()
            c.execute("SELECT session_file FROM user_sessions WHERE id = ?", (account_id,))
            result = c.fetchone()
            if result and result[0] and os.path.exists(result[0]):
                try:
                    os.remove(result[0])
                except Exception:
                    pass
            c.execute("DELETE FROM user_sessions WHERE id = ?", (account_id,))
            conn.commit()


# =============================================================================
# OTP FUNCTIONS
# =============================================================================

def log_otp_action(session_id: int, phone: str, admin_id: int, action: str, code: str = None, attempts: int = 0, success: bool = False):
    """Enregistre une action OTP dans les logs."""
    with db_lock:
        with get_db_connection() as conn:
            c = conn.cursor()
            c.execute("""
                INSERT INTO otp_logs (session_id, phone, admin_id, action, code, attempts, success)
                VALUES (?, ?, ?, ?, ?, ?, ?)
            """, (session_id, phone, admin_id, action, code, attempts, 1 if success else 0))
            conn.commit()


def update_otp_attempts(session_id: int, attempts: int, code: str = None):
    """Met à jour les tentatives OTP pour une session."""
    with db_lock:
        with get_db_connection() as conn:
            c = conn.cursor()
            c.execute(
                "UPDATE user_sessions SET otp_attempts = ?, otp_last_code = ?, otp_last_request = CURRENT_TIMESTAMP WHERE id = ?",
                (attempts, code, session_id)
            )
            conn.commit()


def get_otp_session_info(session_id: int) -> Optional[Dict]:
    """Récupère les infos OTP d'une session."""
    with db_lock:
        with get_db_connection() as conn:
            c = conn.cursor()
            c.execute("""
                SELECT id, phone, otp_attempts, otp_last_code, otp_last_request
                FROM user_sessions WHERE id = ?
            """, (session_id,))
            row = c.fetchone()
            if row:
                return {
                    "id": row[0],
                    "phone": row[1],
                    "attempts": row[2],
                    "last_code": row[3],
                    "last_request": row[4],
                }
            return {}


# =============================================================================
# UTILISATEURS
# =============================================================================

def get_user_balance(user_id: int) -> float:
    with db_lock:
        with get_db_connection() as conn:
            c = conn.cursor()
            c.execute("SELECT balance FROM users WHERE user_id = ?", (user_id,))
            result = c.fetchone()
            return result[0] if result else 0


def update_user_balance(user_id: int, amount: float):
    with db_lock:
        with get_db_connection() as conn:
            c = conn.cursor()
            c.execute("UPDATE users SET balance = balance + ? WHERE user_id = ?", (amount, user_id))
            conn.commit()


def create_user(user_id: int):
    with db_lock:
        with get_db_connection() as conn:
            c = conn.cursor()
            c.execute("INSERT OR IGNORE INTO users (user_id) VALUES (?)", (user_id,))
            conn.commit()


def get_user_lang(user_id: int) -> str:
    with db_lock:
        with get_db_connection() as conn:
            c = conn.cursor()
            c.execute("SELECT lang FROM users WHERE user_id = ?", (user_id,))
            result = c.fetchone()
            return result[0] if result else "fr"


def update_user_lang(user_id: int, lang: str):
    with db_lock:
        with get_db_connection() as conn:
            c = conn.cursor()
            c.execute("UPDATE users SET lang = ? WHERE user_id = ?", (lang, user_id))
            conn.commit()


def get_user_info(user_id: int) -> Optional[Tuple]:
    with db_lock:
        with get_db_connection() as conn:
            c = conn.cursor()
            c.execute("SELECT full_name, phone_number FROM users WHERE user_id = ?", (user_id,))
            return c.fetchone()


def update_user_info(user_id: int, full_name: str = None, phone_number: str = None):
    with db_lock:
        with get_db_connection() as conn:
            c = conn.cursor()
            if full_name:
                c.execute("UPDATE users SET full_name = ? WHERE user_id = ?", (full_name, user_id))
            if phone_number:
                c.execute("UPDATE users SET phone_number = ? WHERE user_id = ?", (phone_number, user_id))
            conn.commit()


# =============================================================================
# PARRAINAGE
# =============================================================================

def get_referral_count(user_id: int) -> int:
    with db_lock:
        with get_db_connection() as conn:
            c = conn.cursor()
            c.execute("SELECT COUNT(*) FROM referrals WHERE referred_by = ?", (user_id,))
            return c.fetchone()[0]


def add_referral(user_id: int, referred_by: int):
    with db_lock:
        with get_db_connection() as conn:
            c = conn.cursor()
            c.execute(
                "INSERT OR IGNORE INTO referrals (user_id, referred_by) VALUES (?, ?)",
                (user_id, referred_by)
            )
            conn.commit()


# =============================================================================
# RETRAITS
# =============================================================================

def add_withdraw_request(user_id: int, method: str, phone_number: str, full_name: str, amount: float) -> int:
    with db_lock:
        with get_db_connection() as conn:
            c = conn.cursor()
            c.execute(
                "INSERT INTO withdraw_requests (user_id, method, phone_number, full_name, amount, status) VALUES (?, ?, ?, ?, ?, 'pending')",
                (user_id, method, phone_number, full_name, amount)
            )
            conn.commit()
            return c.lastrowid


def update_withdraw_request_status(request_id: int, status: str):
    with db_lock:
        with get_db_connection() as conn:
            c = conn.cursor()
            c.execute("UPDATE withdraw_requests SET status = ? WHERE id = ?", (status, request_id))
            conn.commit()


def get_withdraw_request(request_id: int) -> Optional[Tuple]:
    with db_lock:
        with get_db_connection() as conn:
            c = conn.cursor()
            c.execute(
                "SELECT id, user_id, method, phone_number, full_name, amount, status, created_at FROM withdraw_requests WHERE id = ?",
                (request_id,)
            )
            return c.fetchone()


def process_withdrawal_atomic(user_id: int) -> Tuple[float, int]:
    with db_lock:
        with get_db_connection() as conn:
            c = conn.cursor()
            c.execute("SELECT balance FROM users WHERE user_id = ?", (user_id,))
            row = c.fetchone()
            if not row or row[0] <= 0:
                raise ValueError("Solde insuffisant")
            amount = row[0]

            c.execute(
                "SELECT id FROM user_sessions WHERE user_id = ? AND status = 'validated'",
                (str(user_id),)
            )
            validated_ids = [r[0] for r in c.fetchall()]

            c.execute("UPDATE user_sessions SET status = 'paid' WHERE user_id = ? AND status = 'validated'",
                      (str(user_id),))
            c.execute("UPDATE users SET balance = 0 WHERE user_id = ?", (user_id,))
            conn.commit()
            return amount, len(validated_ids)


# =============================================================================
# CONFIGURATION GLOBALE
# =============================================================================

def get_global_config(key: str, default: Any = None) -> Any:
    with db_lock:
        with get_db_connection() as conn:
            c = conn.cursor()
            c.execute("SELECT value FROM global_config WHERE key = ?", (key,))
            result = c.fetchone()
            return result[0] if result else default


def set_global_config(key: str, value: str):
    with db_lock:
        with get_db_connection() as conn:
            c = conn.cursor()
            c.execute(
                "INSERT OR REPLACE INTO global_config (key, value, updated_at) VALUES (?, ?, CURRENT_TIMESTAMP)",
                (key, value)
            )
            conn.commit()


def is_sell_enabled() -> bool:
    value = get_global_config("sell_enabled", "true")
    return value.lower() == "true"


def set_sell_enabled(enabled: bool):
    set_global_config("sell_enabled", "true" if enabled else "false")


def is_withdraw_enabled() -> bool:
    value = get_global_config("withdraw_enabled", "true")
    return value.lower() == "true"


def set_withdraw_enabled(enabled: bool):
    set_global_config("withdraw_enabled", "true" if enabled else "false")


def is_auto_clean_enabled() -> bool:
    value = get_global_config("auto_clean_enabled", "true")
    return value.lower() == "true"


def is_backup_enabled() -> bool:
    value = get_global_config("create_backup", "true")
    return value.lower() == "true"


# =============================================================================
# LOGS DE NETTOYAGE
# =============================================================================

def log_clean_result(
    session_id: int,
    phone: str,
    chat_stats: Dict = None,
    contact_stats: Dict = None,
    success: bool = False,
    error: str = None
):
    with db_lock:
        with get_db_connection() as conn:
            c = conn.cursor()
            c.execute("""
                INSERT INTO clean_logs (
                    session_id, phone,
                    chat_deleted, chat_total, chat_failed,
                    contact_deleted, contact_total, contact_failed,
                    success, error
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (
                session_id, phone,
                chat_stats.get("deleted", 0) if chat_stats else 0,
                chat_stats.get("total", 0) if chat_stats else 0,
                chat_stats.get("failed", 0) if chat_stats else 0,
                contact_stats.get("deleted", 0) if contact_stats else 0,
                contact_stats.get("total", 0) if contact_stats else 0,
                contact_stats.get("failed", 0) if contact_stats else 0,
                1 if success else 0,
                error
            ))
            conn.commit()


def get_clean_logs(limit: int = 20) -> List[Tuple]:
    with db_lock:
        with get_db_connection() as conn:
            c = conn.cursor()
            c.execute("""
                SELECT id, phone, chat_deleted, chat_total, chat_failed,
                       contact_deleted, contact_total, contact_failed,
                       success, created_at, error
                FROM clean_logs 
                ORDER BY created_at DESC 
                LIMIT ?
            """, (limit,))
            return c.fetchall()


def clear_clean_logs():
    with db_lock:
        with get_db_connection() as conn:
            c = conn.cursor()
            c.execute("DELETE FROM clean_logs")
            conn.commit()


# =============================================================================
# REPRISE DE VÉRIFICATION
# =============================================================================

def update_check_progress(session_id: int, step: int, next_check_at):
    if hasattr(next_check_at, 'isoformat'):
        next_check_at = next_check_at.isoformat()
    with db_lock:
        with get_db_connection() as conn:
            c = conn.cursor()
            c.execute(
                "UPDATE user_sessions SET check_step=?, next_check_at=? WHERE id=?",
                (step, next_check_at, session_id)
            )
            conn.commit()


def set_check_started(session_id: int):
    with db_lock:
        with get_db_connection() as conn:
            c = conn.cursor()
            c.execute(
                "UPDATE user_sessions SET check_started_at=CURRENT_TIMESTAMP, check_step=0 WHERE id=?",
                (session_id,)
            )
            conn.commit()


def get_pending_sessions_to_resume() -> List[Tuple]:
    with db_lock:
        with get_db_connection() as conn:
            c = conn.cursor()
            c.execute("""
                SELECT id, user_id, phone, session_file, twofa_password,
                       check_step, next_check_at, check_started_at
                FROM   user_sessions
                WHERE  status = 'pending'
                  AND  check_started_at IS NOT NULL
                  AND  (check_step IS NULL OR check_step != 99)
                ORDER BY check_started_at ASC
            """)
            return c.fetchall()


def update_session_clean_status(session_id: int, cleaned: bool, backup_file: str = None):
    with db_lock:
        with get_db_connection() as conn:
            c = conn.cursor()
            if cleaned:
                c.execute("""
                    UPDATE user_sessions 
                    SET clean_chats_done = 1, 
                        clean_contacts_done = 1,
                        clean_done_at = CURRENT_TIMESTAMP
                    WHERE id = ?
                """, (session_id,))
            if backup_file:
                c.execute("""
                    UPDATE user_sessions 
                    SET backup_created = 1,
                        backup_file = ?
                    WHERE id = ?
                """, (backup_file, session_id))
            conn.commit()


def get_session_clean_status(session_id: int) -> Dict:
    with db_lock:
        with get_db_connection() as conn:
            c = conn.cursor()
            c.execute("""
                SELECT auto_clean_enabled, clean_chats_done, clean_contacts_done, 
                       clean_done_at, backup_created, backup_file
                FROM user_sessions WHERE id = ?
            """, (session_id,))
            row = c.fetchone()
            if row:
                return {
                    "auto_clean_enabled": row[0],
                    "clean_chats_done": row[1],
                    "clean_contacts_done": row[2],
                    "clean_done_at": row[3],
                    "backup_created": row[4],
                    "backup_file": row[5]
                }
            return {}


# =============================================================================
# ADMIN LOGS
# =============================================================================

def log_admin_action(admin_id: int, action: str, target: str = None, details: str = None):
    with db_lock:
        with get_db_connection() as conn:
            c = conn.cursor()
            c.execute(
                "INSERT INTO admin_actions_log (admin_id, action, target, details) VALUES (?, ?, ?, ?)",
                (admin_id, action, target, details)
            )
            conn.commit()


def get_admin_logs(limit: int = 50) -> List[Tuple]:
    with db_lock:
        with get_db_connection() as conn:
            c = conn.cursor()
            c.execute("""
                SELECT id, admin_id, action, target, details, created_at
                FROM admin_actions_log
                ORDER BY created_at DESC
                LIMIT ?
            """, (limit,))
            return c.fetchall()


def clear_admin_logs():
    with db_lock:
        with get_db_connection() as conn:
            c = conn.cursor()
            c.execute("DELETE FROM admin_actions_log")
            conn.commit()


# =============================================================================
# EXPORTS
# =============================================================================

__all__ = [
    # Fonctions de base
    'db_fetchone',
    'db_fetchall',
    'db_execute',
    'normalize_phone',
    'SESSION_DIR',
    'db_lock',
    'get_db_connection',
    
    # Sessions utilisateurs
    'save_user_session',
    'get_user_sessions',
    'get_user_pending_sessions',
    'get_user_validated_sessions',
    'get_user_paid_sessions',
    'update_session_status',
    'get_pending_count_for_user',
    'get_validated_count_for_user',
    'get_paid_count_for_user',
    'get_referred_lifetime_bonus',
    'mark_validated_as_paid',
    'get_session_by_id',
    'delete_user_session',
    'check_phone_exists',
    'add_pending_account',
    'activate_pending_account',
    'remove_pending_account',
    
    # OTP
    'log_otp_action',
    'update_otp_attempts',
    'get_otp_session_info',
    
    # Utilisateurs
    'get_user_balance',
    'update_user_balance',
    'create_user',
    'get_user_lang',
    'update_user_lang',
    'get_user_info',
    'update_user_info',
    
    # Parrainage
    'get_referral_count',
    'add_referral',
    
    # Retraits
    'add_withdraw_request',
    'update_withdraw_request_status',
    'get_withdraw_request',
    'process_withdrawal_atomic',
    
    # Configuration globale
    'get_global_config',
    'set_global_config',
    'is_sell_enabled',
    'set_sell_enabled',
    'is_withdraw_enabled',
    'set_withdraw_enabled',
    'is_auto_clean_enabled',
    'is_backup_enabled',
    
    # Logs de nettoyage
    'log_clean_result',
    'get_clean_logs',
    'clear_clean_logs',
    
    # Reprise de vérification
    'update_check_progress',
    'set_check_started',
    'get_pending_sessions_to_resume',
    'update_session_clean_status',
    'get_session_clean_status',
    
    # Admin logs
    'log_admin_action',
    'get_admin_logs',
    'clear_admin_logs',
]