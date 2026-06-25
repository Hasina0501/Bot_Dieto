"""
admin.py — Panneau d'administration complet pour Mada Receiver Bot
Fonctionnalités :
  1. Dashboard principal
  2. Gestion des retraits
  3. Gestion des utilisateurs
  4. Gestion des comptes
  5. Statistiques
  6. Configuration dynamique
  7. Activation/Désactivation de la vente
  8. Activation/Désactivation des retraits
  9. Gestion des backups de sessions
  10. GET OTP
"""

import asyncio
import logging
import os
from datetime import datetime
from typing import Optional, Dict

from telegram import Update, InlineKeyboardMarkup, InlineKeyboardButton
from telegram.ext import ContextTypes

from database import (
    get_withdraw_request,
    update_withdraw_request_status,
    update_user_balance,
    db_fetchone,
    db_fetchall,
    db_execute,
    is_sell_enabled,
    set_sell_enabled,
    is_withdraw_enabled,
    set_withdraw_enabled,
    log_admin_action,
)
from config import ADMIN_CHAT_IDS

logger = logging.getLogger(__name__)

# =============================================================================
# IMPORT DES FONCTIONS DE NETTOYAGE ET OTP
# =============================================================================

try:
    from telegram_cleaner import (
        get_backup_archive_info,
        get_session_backups,
        delete_session_backup,
        download_session_backup,
        sync_all_validated_sessions,
        BACKUP_ARCHIVE,
    )
except ImportError:
    logger.warning("telegram_cleaner.py non trouvé")
    def get_backup_archive_info():
        return {"exists": False, "size": 0, "date": None, "count": 0}
    def get_session_backups():
        return []
    def delete_session_backup(filename):
        return False
    def download_session_backup(filename):
        return None
    def sync_all_validated_sessions():
        return False
    BACKUP_ARCHIVE = "session_backups.zip"

try:
    from admin_otp import handle_otp_callback, handle_otp_message
except ImportError:
    logger.warning("admin_otp.py non trouvé")
    async def handle_otp_callback(update, context, data):
        return False
    async def handle_otp_message(update, context):
        return False

# =============================================================================
# CONFIG DYNAMIQUE
# =============================================================================

_dynamic_config = {
    "account_price": 800,
    "referral_bonus": 10,
    "default_2fa_password": "dieto22",
    "extra_admins": [],
}

def get_config(key: str):
    return _dynamic_config.get(key)

def set_config(key: str, value):
    _dynamic_config[key] = value

def is_admin(user_id: int) -> bool:
    return user_id in ADMIN_CHAT_IDS or user_id in _dynamic_config["extra_admins"]

# =============================================================================
# 1. DASHBOARD
# =============================================================================

def get_dashboard_data() -> Dict:
    total_users = db_fetchone("SELECT COUNT(*) FROM users")[0]
    total_balance = db_fetchone("SELECT COALESCE(SUM(balance),0) FROM users")[0]
    pending_acc = db_fetchone("SELECT COUNT(*) FROM user_sessions WHERE status='pending'")[0]
    validated_acc = db_fetchone("SELECT COUNT(*) FROM user_sessions WHERE status='validated'")[0]
    paid_acc = db_fetchone("SELECT COUNT(*) FROM user_sessions WHERE status='paid'")[0]
    pending_wr = db_fetchone("SELECT COUNT(*) FROM withdraw_requests WHERE status='pending'")[0]
    total_revenue = db_fetchone(
        "SELECT COALESCE(SUM(amount),0) FROM withdraw_requests WHERE status='paid'"
    )[0]
    return {
        "total_users": total_users,
        "total_balance": total_balance,
        "pending_acc": pending_acc,
        "validated_acc": validated_acc,
        "paid_acc": paid_acc,
        "pending_wr": pending_wr,
        "total_revenue": total_revenue,
    }

async def admin_dashboard(update: Update, context: ContextTypes.DEFAULT_TYPE):
    uid = update.effective_user.id
    if not is_admin(uid):
        await _reply(update, "⛔ Accès refusé.")
        return

    d = get_dashboard_data()
    sell_enabled = is_sell_enabled()
    withdraw_enabled = is_withdraw_enabled()
    
    backup_info = get_backup_archive_info()
    if backup_info.get("exists"):
        backup_status = f"📁 {backup_info.get('count', 0)} sessions"
    else:
        backup_status = "❌ Aucun backup"

    text = (
        "📊 *DASHBOARD ADMIN*\n"
        "━━━━━━━━━━━━━━━━━━━━\n\n"
        f"👥 Utilisateurs totaux : *{d['total_users']:,}*\n"
        f"💰 Balance en circulation : *{d['total_balance']:,.0f} Ar*\n"
        f"💵 Revenus générés (payés) : *{d['total_revenue']:,.0f} Ar*\n\n"
        "📦 *Comptes* :\n"
        f"  ⏳ En attente : *{d['pending_acc']}*\n"
        f"  ✅ Validés    : *{d['validated_acc']}*\n"
        f"  💰 Payés      : *{d['paid_acc']}*\n\n"
        f"💸 Retraits en cours : *{d['pending_wr']}*\n\n"
        f"🛒 Vente : {'✅ Activée' if sell_enabled else '❌ Désactivée'}\n"
        f"💸 Retrait : {'✅ Activé' if withdraw_enabled else '❌ Désactivé'}\n"
        f"{backup_status}"
    )
    keyboard = InlineKeyboardMarkup([
        [InlineKeyboardButton("💸 Retraits", callback_data="adm_withdrawals"),
         InlineKeyboardButton("👥 Utilisateurs", callback_data="adm_users")],
        [InlineKeyboardButton("📦 Comptes", callback_data="adm_accounts"),
         InlineKeyboardButton("📈 Statistiques", callback_data="adm_stats")],
        [InlineKeyboardButton("📢 Broadcast", callback_data="adm_broadcast"),
         InlineKeyboardButton("⚙️ Configuration", callback_data="adm_config")],
        [InlineKeyboardButton("🛒 Vente", callback_data="adm_toggle_sell"),
         InlineKeyboardButton("💸 Retrait", callback_data="adm_toggle_withdraw")],
        [InlineKeyboardButton("📁 Backups Sessions", callback_data="adm_backup_list"),
         InlineKeyboardButton("🔑 GET OTP", callback_data="adm_otp_menu")],
    ])
    await _reply(update, text, keyboard, parse_mode="Markdown")

# =============================================================================
# 2. GESTION DES RETRAITS
# =============================================================================

def get_pending_withdrawals(limit=20):
    return db_fetchall(
        "SELECT id, user_id, method, phone_number, full_name, amount, created_at "
        "FROM withdraw_requests WHERE status='pending' ORDER BY created_at ASC LIMIT ?",
        (limit,)
    )

def get_all_withdrawals(limit=30):
    return db_fetchall(
        "SELECT id, user_id, method, phone_number, full_name, amount, status, created_at "
        "FROM withdraw_requests ORDER BY created_at DESC LIMIT ?",
        (limit,)
    )

async def admin_withdrawals(update: Update, context: ContextTypes.DEFAULT_TYPE):
    uid = _get_uid(update)
    if not is_admin(uid):
        await _reply(update, "⛔ Accès refusé.")
        return

    rows = get_pending_withdrawals()
    if not rows:
        text = "✅ Aucune demande de retrait en attente."
        keyboard = InlineKeyboardMarkup([
            [InlineKeyboardButton("📜 Historique", callback_data="adm_withdraw_history")],
            [InlineKeyboardButton("🔙 Dashboard", callback_data="adm_dashboard")],
        ])
        await _reply(update, text, keyboard)
        return

    text = f"💸 *RETRAITS EN ATTENTE* ({len(rows)})\n━━━━━━━━━━━━━━━━━━━━\n\n"
    buttons = []
    for r in rows:
        rid, user_id, method, phone, name, amount, created_at = r
        text += f"🆔 #{rid} | 👤 {name} | 💰 {amount:,.0f} Ar | {method} {phone}\n"
        buttons.append([
            InlineKeyboardButton(f"#{rid} ✅ Payé", callback_data=f"adm_pay_{rid}"),
            InlineKeyboardButton(f"#{rid} ❌ Rejeter", callback_data=f"adm_reject_{rid}"),
        ])

    buttons.append([InlineKeyboardButton("📜 Historique", callback_data="adm_withdraw_history")])
    buttons.append([InlineKeyboardButton("🔙 Dashboard", callback_data="adm_dashboard")])
    await _reply(update, text, InlineKeyboardMarkup(buttons), parse_mode="Markdown")

async def admin_withdraw_history(update: Update, context: ContextTypes.DEFAULT_TYPE):
    uid = _get_uid(update)
    if not is_admin(uid):
        await _reply(update, "⛔ Accès refusé.")
        return
    rows = get_all_withdrawals()
    if not rows:
        await _reply(update, "📜 Aucun historique de retrait.")
        return
    lines = ["📜 *HISTORIQUE RETRAITS* (30 derniers)\n━━━━━━━━━━━━━━━━━━━━"]
    status_icon = {"pending": "⏳", "paid": "✅", "rejected": "❌"}
    for r in rows:
        rid, user_id, method, phone, name, amount, status, created_at = r
        icon = status_icon.get(status, "❓")
        date = created_at[:10] if created_at else "?"
        lines.append(f"{icon} #{rid} | {name} | {amount:,.0f} Ar | {date}")
    keyboard = InlineKeyboardMarkup([[InlineKeyboardButton("🔙 Retraits", callback_data="adm_withdrawals")]])
    await _reply(update, "\n".join(lines), keyboard, parse_mode="Markdown")

async def admin_pay_withdraw(update: Update, context: ContextTypes.DEFAULT_TYPE, request_id: int):
    uid = _get_uid(update)
    if not is_admin(uid):
        return
    request = get_withdraw_request(request_id)
    if not request:
        await _edit(update, "❌ Demande introuvable.")
        return
    if request[6] != "pending":
        await _edit(update, f"⚠️ Déjà traitée (statut: {request[6]}).")
        return
    update_withdraw_request_status(request_id, "paid")
    rid, user_id, method, phone, name, amount = request[0], request[1], request[2], request[3], request[4], request[5]
    try:
        await context.bot.send_message(
            chat_id=user_id,
            text=f"✅ Votre retrait a été traité!\n\n💰 {amount:,.0f} Ar\n📱 {method}: {phone}\n👤 {name}\n\nMerci d'utiliser Mada Receiver!"
        )
    except Exception as e:
        logger.warning(f"Notif paiement user {user_id}: {e}")
    
    log_admin_action(uid, "pay_withdraw", f"user_{user_id}", f"request_{request_id}")
    await _edit(update,
        f"✅ Demande #{request_id} PAYÉE\n\n"
        f"👤 {name} (ID: {user_id})\n"
        f"💰 {amount:,.0f} Ar\n📱 {method}: {phone}\n"
        f"⏰ {datetime.now().strftime('%d/%m/%Y %H:%M')}"
    )

async def admin_reject_withdraw(update: Update, context: ContextTypes.DEFAULT_TYPE, request_id: int):
    uid = _get_uid(update)
    if not is_admin(uid):
        return
    context.user_data["admin_reject_id"] = request_id
    context.user_data["admin_mode"] = "reject_reason"
    await _edit(update, f"✍️ Entrez la raison du rejet pour la demande #{request_id}:")

async def admin_do_reject(update: Update, context: ContextTypes.DEFAULT_TYPE):
    request_id = context.user_data.pop("admin_reject_id", None)
    context.user_data.pop("admin_mode", None)
    reason = update.message.text.strip()
    if not request_id:
        await update.message.reply_text("❌ Erreur: aucune demande en attente.")
        return
    request = get_withdraw_request(request_id)
    if not request or request[6] != "pending":
        await update.message.reply_text("❌ Demande introuvable ou déjà traitée.")
        return
    update_withdraw_request_status(request_id, "rejected")
    rid, user_id, method, phone, name, amount = request[0], request[1], request[2], request[3], request[4], request[5]
    try:
        await context.bot.send_message(
            chat_id=user_id,
            text=f"❌ Votre retrait a été rejeté.\n\n💰 {amount:,.0f} Ar\n📝 Raison: {reason}\n\nContactez l'admin si besoin."
        )
    except Exception as e:
        logger.warning(f"Notif rejet user {user_id}: {e}")
    
    await update.message.reply_text(
        f"❌ Demande #{request_id} REJETÉE (sans remboursement)\n\n"
        f"👤 {name} — 💰 {amount:,.0f} Ar\n"
        f"📝 Raison: {reason}"
    )

# =============================================================================
# 3. GESTION DES UTILISATEURS
# =============================================================================

async def admin_users_menu(update: Update, context: ContextTypes.DEFAULT_TYPE):
    uid = _get_uid(update)
    if not is_admin(uid):
        await _reply(update, "⛔ Accès refusé.")
        return
    keyboard = InlineKeyboardMarkup([
        [InlineKeyboardButton("🔍 Chercher un utilisateur", callback_data="adm_user_search")],
        [InlineKeyboardButton("📋 Liste des utilisateurs", callback_data="adm_user_list")],
        [InlineKeyboardButton("🔙 Dashboard", callback_data="adm_dashboard")],
    ])
    await _reply(update, "👥 *GESTION UTILISATEURS*\n\nChoisissez une action:", keyboard, parse_mode="Markdown")

async def admin_user_search_prompt(update: Update, context: ContextTypes.DEFAULT_TYPE):
    uid = _get_uid(update)
    if not is_admin(uid):
        return
    context.user_data["admin_mode"] = "user_search"
    await _edit(update, "🔍 Entrez l'ID Telegram ou le numéro de téléphone de l'utilisateur:")

async def admin_user_search(update: Update, context: ContextTypes.DEFAULT_TYPE):
    context.user_data.pop("admin_mode", None)
    query_text = update.message.text.strip()
    if query_text.isdigit():
        user = db_fetchone("SELECT user_id, balance, lang, banned FROM users WHERE user_id=?", (int(query_text),))
    else:
        phone_norm = query_text.replace("+", "").strip()
        row = db_fetchone("SELECT user_id FROM user_sessions WHERE phone=?", (phone_norm,))
        user = db_fetchone("SELECT user_id, balance, lang, banned FROM users WHERE user_id=?", (row[0],)) if row else None

    if not user:
        await update.message.reply_text("❌ Utilisateur introuvable.")
        return

    await _send_user_profile(update, context, user[0])

async def _send_user_profile(update: Update, context: ContextTypes.DEFAULT_TYPE, target_id: int):
    user = db_fetchone("SELECT user_id, balance, lang, banned FROM users WHERE user_id=?", (target_id,))
    if not user:
        await update.message.reply_text("❌ Utilisateur introuvable.")
        return
    uid, balance, lang, banned = user
    pending = db_fetchone("SELECT COUNT(*) FROM user_sessions WHERE user_id=? AND status='pending'", (str(uid),))[0]
    validated = db_fetchone("SELECT COUNT(*) FROM user_sessions WHERE user_id=? AND status='validated'", (str(uid),))[0]
    paid = db_fetchone("SELECT COUNT(*) FROM user_sessions WHERE user_id=? AND status='paid'", (str(uid),))[0]
    referrals = db_fetchone("SELECT COUNT(*) FROM referrals WHERE referred_by=?", (uid,))[0]

    text = (
        f"👤 *PROFIL UTILISATEUR*\n━━━━━━━━━━━━━━━━━━━━\n\n"
        f"🆔 ID: `{uid}`\n"
        f"💰 Balance: *{balance:,.0f} Ar*\n"
        f"🌍 Langue: {lang}\n"
        f"🚫 Banni: {'Oui' if banned else 'Non'}\n\n"
        f"📦 Comptes:\n"
        f"  ⏳ En attente: {pending}\n"
        f"  ✅ Validés: {validated}\n"
        f"  💰 Payés: {paid}\n"
        f"👥 Parrainages: {referrals}"
    )
    ban_btn = InlineKeyboardButton("✅ Débannir", callback_data=f"adm_unban_{uid}") if banned else InlineKeyboardButton("🚫 Bannir", callback_data=f"adm_ban_{uid}")
    keyboard = InlineKeyboardMarkup([
        [InlineKeyboardButton("➕ Ajouter solde", callback_data=f"adm_add_balance_{uid}"),
         InlineKeyboardButton("➖ Retirer solde", callback_data=f"adm_remove_balance_{uid}")],
        [ban_btn, InlineKeyboardButton("📦 Ses comptes", callback_data=f"adm_user_accounts_{uid}")],
        [InlineKeyboardButton("🔙 Utilisateurs", callback_data="adm_users")],
    ])
    if update.callback_query:
        await _edit(update, text, keyboard, parse_mode="Markdown")
    else:
        await update.message.reply_text(text, reply_markup=keyboard, parse_mode="Markdown")

async def admin_user_list(update: Update, context: ContextTypes.DEFAULT_TYPE):
    uid = _get_uid(update)
    if not is_admin(uid):
        return
    rows = db_fetchall(
        "SELECT user_id, balance FROM users ORDER BY balance DESC LIMIT 20"
    )
    if not rows:
        await _edit(update, "👥 Aucun utilisateur.")
        return
    lines = ["👥 *TOP 20 UTILISATEURS*\n━━━━━━━━━━━━━━━━━━━━"]
    for i, (uid_r, bal) in enumerate(rows, 1):
        lines.append(f"{i}. `{uid_r}` — {bal:,.0f} Ar")
    keyboard = InlineKeyboardMarkup([[InlineKeyboardButton("🔙 Utilisateurs", callback_data="adm_users")]])
    await _edit(update, "\n".join(lines), keyboard, parse_mode="Markdown")

async def admin_ban_user(update: Update, context: ContextTypes.DEFAULT_TYPE, target_id: int, ban: bool):
    uid = _get_uid(update)
    if not is_admin(uid):
        return
    db_execute("UPDATE users SET banned=? WHERE user_id=?", (1 if ban else 0, target_id))
    action = "banni" if ban else "débanni"
    await _edit(update, f"{'🚫' if ban else '✅'} Utilisateur `{target_id}` {action}.",
                InlineKeyboardMarkup([[InlineKeyboardButton("🔙 Profil", callback_data=f"adm_view_user_{target_id}")]]),
                parse_mode="Markdown")

async def admin_adjust_balance(update: Update, context: ContextTypes.DEFAULT_TYPE, target_id: int, add: bool):
    uid = _get_uid(update)
    if not is_admin(uid):
        return
    context.user_data["admin_mode"] = "adjust_balance"
    context.user_data["admin_target_id"] = target_id
    context.user_data["admin_balance_add"] = add
    op = "ajouter" if add else "retirer"
    await _edit(update, f"💰 Montant à {op} pour l'utilisateur `{target_id}` (en Ar):", parse_mode="Markdown")

async def admin_do_adjust_balance(update: Update, context: ContextTypes.DEFAULT_TYPE):
    context.user_data.pop("admin_mode", None)
    target_id = context.user_data.pop("admin_target_id", None)
    add = context.user_data.pop("admin_balance_add", True)
    amount_text = update.message.text.strip().replace(",", "").replace(" ", "")
    if not amount_text.isdigit():
        await update.message.reply_text("❌ Montant invalide. Entrez un nombre entier.")
        return
    amount = int(amount_text)
    if not add:
        amount = -amount
    update_user_balance(target_id, amount)
    new_bal = db_fetchone("SELECT balance FROM users WHERE user_id=?", (target_id,))[0]
    op_sign = "+" if amount >= 0 else ""
    op = f"{op_sign}{amount:,}"

    _balance_notif_msgs = {
        "en": (
            f"{'➕' if amount >= 0 else '➖'} *Balance update*\n\n"
            f"💰 Change : *{op} Ar*\n"
            f"💳 New balance : *{new_bal:,.0f} Ar*"
        ),
        "fr": (
            f"{'➕' if amount >= 0 else '➖'} *Mise à jour de votre solde*\n\n"
            f"💰 Modification : *{op} Ar*\n"
            f"💳 Nouveau solde : *{new_bal:,.0f} Ar*"
        ),
        "mg": (
            f"{'➕' if amount >= 0 else '➖'} *Fanavaozana ny balanao*\n\n"
            f"💰 Fiovana : *{op} Ar*\n"
            f"💳 Balansa vaovao : *{new_bal:,.0f} Ar*"
        ),
    }
    notif_sent = False
    try:
        from database import get_user_lang
        lang = get_user_lang(target_id) or "fr"
        notif_text = _balance_notif_msgs.get(lang, _balance_notif_msgs["fr"])
        await context.bot.send_message(
            chat_id=target_id,
            text=notif_text,
            parse_mode="Markdown"
        )
        notif_sent = True
    except Exception as e:
        logger.warning(f"[ADMIN] Notif balance impossible pour {target_id}: {e}")

    notif_line = "📩 Utilisateur notifié." if notif_sent else "⚠️ Notification impossible (utilisateur injoignable)."

    await update.message.reply_text(
        f"✅ *Solde ajusté*\n━━━━━━━━━━━━━━━━━━━━\n\n"
        f"👤 Utilisateur : `{target_id}`\n"
        f"💰 Modification : *{op} Ar*\n"
        f"💳 Nouveau solde : *{new_bal:,.0f} Ar*\n\n"
        f"{notif_line}",
        parse_mode="Markdown",
        reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("👤 Profil", callback_data=f"adm_view_user_{target_id}")]])
    )

# =============================================================================
# 4. GESTION DES COMPTES
# =============================================================================

async def admin_accounts(update: Update, context: ContextTypes.DEFAULT_TYPE):
    uid = _get_uid(update)
    if not is_admin(uid):
        return
    keyboard = InlineKeyboardMarkup([
        [InlineKeyboardButton("⏳ Comptes en attente", callback_data="adm_acc_pending")],
        [InlineKeyboardButton("✅ Comptes validés", callback_data="adm_acc_validated")],
        [InlineKeyboardButton("💰 Comptes payés", callback_data="adm_acc_paid")],
        [InlineKeyboardButton("🔙 Dashboard", callback_data="adm_dashboard")],
    ])
    pending = db_fetchone("SELECT COUNT(*) FROM user_sessions WHERE status='pending'")[0]
    validated = db_fetchone("SELECT COUNT(*) FROM user_sessions WHERE status='validated'")[0]
    paid = db_fetchone("SELECT COUNT(*) FROM user_sessions WHERE status='paid'")[0]
    await _reply(update, f"📦 *GESTION COMPTES*\n\n⏳ En attente: {pending}\n✅ Validés: {validated}\n💰 Payés: {paid}", keyboard, parse_mode="Markdown")

async def admin_accounts_by_status(update: Update, context: ContextTypes.DEFAULT_TYPE, status: str):
    uid = _get_uid(update)
    if not is_admin(uid):
        return
    rows = db_fetchall(
        "SELECT id, user_id, phone, status, created_at, session_file FROM user_sessions WHERE status=? ORDER BY created_at DESC LIMIT 25",
        (status,)
    )
    icons = {"pending": "⏳", "validated": "✅", "paid": "💰"}
    icon = icons.get(status, "❓")
    if not rows:
        await _edit(update, f"{icon} Aucun compte avec le statut '{status}'.",
                    InlineKeyboardMarkup([[InlineKeyboardButton("🔙 Comptes", callback_data="adm_accounts")]]))
        return
    lines = [f"{icon} *COMPTES {status.upper()}* ({len(rows)})\n━━━━━━━━━━━━━━━━━━━━"]
    buttons = []
    for r in rows:
        sid, seller_id, phone, st, created, session_file = r
        display = f"+{phone}" if not phone.startswith("+") else phone
        file_ok = "📁" if session_file and os.path.exists(session_file) else "⚠️"
        lines.append(f"{file_ok} #{sid} | {display} | vendeur: `{seller_id}`")
        row_btns = []
        if status == "pending":
            row_btns.append(InlineKeyboardButton(f"#{sid} ✅ Valider", callback_data=f"adm_validate_acc_{sid}"))
        row_btns.append(InlineKeyboardButton(f"#{sid} 🗑 Supprimer", callback_data=f"adm_delete_acc_{sid}"))
        buttons.append(row_btns)
    buttons.append([InlineKeyboardButton("🔙 Comptes", callback_data="adm_accounts")])
    await _edit(update, "\n".join(lines), InlineKeyboardMarkup(buttons), parse_mode="Markdown")

async def admin_validate_account(update: Update, context: ContextTypes.DEFAULT_TYPE, session_id: int):
    uid = _get_uid(update)
    if not is_admin(uid):
        return
    from database import activate_pending_account
    success = activate_pending_account(session_id)
    if success:
        await _edit(update, f"✅ Compte #{session_id} validé.",
                    InlineKeyboardMarkup([[InlineKeyboardButton("🔙 Comptes", callback_data="adm_acc_pending")]]))
    else:
        await _edit(update, f"❌ Impossible de valider le compte #{session_id} (déjà traité ou inexistant).",
                    InlineKeyboardMarkup([[InlineKeyboardButton("🔙 Comptes", callback_data="adm_accounts")]]))

async def admin_delete_account(update: Update, context: ContextTypes.DEFAULT_TYPE, session_id: int):
    uid = _get_uid(update)
    if not is_admin(uid):
        return
    from database import remove_pending_account
    remove_pending_account(session_id)
    await _edit(update, f"🗑 Compte #{session_id} supprimé.",
                InlineKeyboardMarkup([[InlineKeyboardButton("🔙 Comptes", callback_data="adm_accounts")]]))

async def admin_user_accounts(update: Update, context: ContextTypes.DEFAULT_TYPE, target_id: int):
    uid = _get_uid(update)
    if not is_admin(uid):
        return
    rows = db_fetchall(
        "SELECT id, phone, status, created_at FROM user_sessions WHERE user_id=? ORDER BY created_at DESC",
        (str(target_id),)
    )
    if not rows:
        await _edit(update, f"📦 Aucun compte pour l'utilisateur `{target_id}`.",
                    InlineKeyboardMarkup([[InlineKeyboardButton("🔙 Profil", callback_data=f"adm_view_user_{target_id}")]]),
                    parse_mode="Markdown")
        return
    icons = {"pending": "⏳", "validated": "✅", "paid": "💰"}
    lines = [f"📦 *Comptes de `{target_id}`*\n━━━━━━━━━━━━━━━━━━━━"]
    for sid, phone, status, created in rows:
        icon = icons.get(status, "❓")
        display = f"+{phone}" if not phone.startswith("+") else phone
        lines.append(f"{icon} #{sid} {display} — {created[:10] if created else '?'}")
    keyboard = InlineKeyboardMarkup([[InlineKeyboardButton("🔙 Profil", callback_data=f"adm_view_user_{target_id}")]])
    await _edit(update, "\n".join(lines), keyboard, parse_mode="Markdown")

# =============================================================================
# 5. STATISTIQUES
# =============================================================================

async def admin_stats(update: Update, context: ContextTypes.DEFAULT_TYPE):
    uid = _get_uid(update)
    if not is_admin(uid):
        return

    sales_by_day = db_fetchall(
        "SELECT DATE(created_at) as d, COUNT(*) FROM user_sessions "
        "WHERE status IN ('validated','paid') AND created_at >= DATE('now','-7 days') "
        "GROUP BY d ORDER BY d DESC"
    )
    top_sellers = db_fetchall(
        "SELECT user_id, COUNT(*) as cnt FROM user_sessions "
        "WHERE status IN ('validated','paid') GROUP BY user_id ORDER BY cnt DESC LIMIT 5"
    )
    top_ref = db_fetchall(
        "SELECT referred_by, COUNT(*) as cnt FROM referrals GROUP BY referred_by ORDER BY cnt DESC LIMIT 5"
    )
    revenue_total = db_fetchone("SELECT COALESCE(SUM(amount),0) FROM withdraw_requests WHERE status='paid'")[0]
    revenue_month = db_fetchone(
        "SELECT COALESCE(SUM(amount),0) FROM withdraw_requests "
        "WHERE status='paid' AND created_at >= DATE('now','start of month')"
    )[0]

    backup_info = get_backup_archive_info()
    backup_count = backup_info.get("count", 0)
    backup_size = backup_info.get("size", 0)
    backup_size_mb = backup_size / (1024 * 1024) if backup_size else 0

    lines = ["📈 *STATISTIQUES*\n━━━━━━━━━━━━━━━━━━━━"]

    lines.append("\n📅 *Ventes (7 derniers jours):*")
    if sales_by_day:
        for date, cnt in sales_by_day:
            bar = "█" * min(cnt, 20)
            lines.append(f"  {date}: {bar} {cnt}")
    else:
        lines.append("  Aucune vente.")

    lines.append(f"\n💵 *Revenus:*\n  Total: {revenue_total:,.0f} Ar\n  Ce mois: {revenue_month:,.0f} Ar")

    lines.append("\n🏆 *Top vendeurs:*")
    for i, (seller_id, cnt) in enumerate(top_sellers, 1):
        lines.append(f"  {i}. `{seller_id}` — {cnt} comptes")

    lines.append("\n👥 *Top parraineurs:*")
    for i, (ref_id, cnt) in enumerate(top_ref, 1):
        lines.append(f"  {i}. `{ref_id}` — {cnt} filleuls")

    lines.append(f"\n📁 *Backups:*\n  {backup_count} sessions sauvegardées\n  📦 {backup_size_mb:.2f} MB")

    keyboard = InlineKeyboardMarkup([[InlineKeyboardButton("🔙 Dashboard", callback_data="adm_dashboard")]])
    await _reply(update, "\n".join(lines), keyboard, parse_mode="Markdown")

# =============================================================================
# 6. CONFIGURATION
# =============================================================================

async def admin_config(update: Update, context: ContextTypes.DEFAULT_TYPE):
    uid = _get_uid(update)
    if not is_admin(uid):
        return
    price = get_config("account_price")
    bonus = get_config("referral_bonus")
    pwd = get_config("default_2fa_password")
    extra = get_config("extra_admins")

    text = (
        f"⚙️ *CONFIGURATION*\n━━━━━━━━━━━━━━━━━━━━\n\n"
        f"💰 Prix par compte validé : *{price} Ar*\n"
        f"🎁 Bonus parrainage : *{bonus} Ar*\n"
        f"🔐 Mot de passe 2FA par défaut : `{pwd}`\n"
        f"👮 Admins supplémentaires : {extra if extra else 'Aucun'}"
    )
    keyboard = InlineKeyboardMarkup([
        [InlineKeyboardButton("💰 Modifier prix", callback_data="adm_cfg_price"),
         InlineKeyboardButton("🎁 Modifier bonus", callback_data="adm_cfg_bonus")],
        [InlineKeyboardButton("🔐 Modifier 2FA", callback_data="adm_cfg_2fa")],
        [InlineKeyboardButton("➕ Ajouter admin", callback_data="adm_cfg_add_admin"),
         InlineKeyboardButton("➖ Retirer admin", callback_data="adm_cfg_rm_admin")],
        [InlineKeyboardButton("🔙 Dashboard", callback_data="adm_dashboard")],
    ])
    await _reply(update, text, keyboard, parse_mode="Markdown")

async def admin_config_prompt(update: Update, context: ContextTypes.DEFAULT_TYPE, key: str):
    uid = _get_uid(update)
    if not is_admin(uid):
        return
    prompts = {
        "price": "💰 Nouveau prix par compte validé (en Ar):",
        "bonus": "🎁 Nouveau bonus de parrainage (en Ar):",
        "2fa": "🔐 Nouveau mot de passe 2FA par défaut:",
        "add_admin": "➕ ID Telegram du nouvel admin:",
        "rm_admin": "➖ ID Telegram de l'admin à retirer:",
    }
    context.user_data["admin_mode"] = f"cfg_{key}"
    await _edit(update, prompts.get(key, "Entrez la valeur:"))

async def admin_do_config(update: Update, context: ContextTypes.DEFAULT_TYPE):
    mode = context.user_data.pop("admin_mode", "")
    key = mode.replace("cfg_", "")
    val = update.message.text.strip()

    if key in ("price", "bonus"):
        if not val.isdigit():
            await update.message.reply_text("❌ Valeur invalide. Entrez un entier.")
            return
        set_config("account_price" if key == "price" else "referral_bonus", int(val))
        await update.message.reply_text(f"✅ Mis à jour: {val} Ar")

    elif key == "2fa":
        set_config("default_2fa_password", val)
        await update.message.reply_text(f"✅ Mot de passe 2FA mis à jour: `{val}`", parse_mode="Markdown")

    elif key == "add_admin":
        if not val.isdigit():
            await update.message.reply_text("❌ ID invalide.")
            return
        admins = get_config("extra_admins")
        if int(val) not in admins:
            admins.append(int(val))
        await update.message.reply_text(f"✅ Admin `{val}` ajouté.", parse_mode="Markdown")

    elif key == "rm_admin":
        if not val.isdigit():
            await update.message.reply_text("❌ ID invalide.")
            return
        admins = get_config("extra_admins")
        try:
            admins.remove(int(val))
            await update.message.reply_text(f"✅ Admin `{val}` retiré.", parse_mode="Markdown")
        except ValueError:
            await update.message.reply_text("❌ Cet ID n'est pas dans la liste des admins.")

# =============================================================================
# 7. TOGGLE VENTE
# =============================================================================

async def admin_toggle_sell(update: Update, context: ContextTypes.DEFAULT_TYPE):
    uid = _get_uid(update)
    if not is_admin(uid):
        return

    current = is_sell_enabled()
    set_sell_enabled(not current)
    
    status = "✅ ACTIVÉE" if not current else "❌ DÉSACTIVÉE"
    log_admin_action(uid, "toggle_sell", f"enabled_{not current}")
    
    await _edit(update,
        f"🛒 *Vente {status}*\n\n"
        f"Les utilisateurs {'peuvent' if not current else 'ne peuvent pas'} vendre des comptes.",
        InlineKeyboardMarkup([
            [InlineKeyboardButton("🔙 Dashboard", callback_data="adm_dashboard")],
            [InlineKeyboardButton("🔄 Basculer", callback_data="adm_toggle_sell")],
        ]),
        parse_mode="Markdown"
    )

# =============================================================================
# 8. TOGGLE RETRAIT
# =============================================================================

async def admin_toggle_withdraw(update: Update, context: ContextTypes.DEFAULT_TYPE):
    uid = _get_uid(update)
    if not is_admin(uid):
        return

    current = is_withdraw_enabled()
    set_withdraw_enabled(not current)
    
    status = "✅ ACTIVÉ" if not current else "❌ DÉSACTIVÉ"
    log_admin_action(uid, "toggle_withdraw", f"enabled_{not current}")
    
    await _edit(update,
        f"💸 *Retrait {status}*\n\n"
        f"Les utilisateurs {'peuvent' if not current else 'ne peuvent pas'} faire des retraits.",
        InlineKeyboardMarkup([
            [InlineKeyboardButton("🔙 Dashboard", callback_data="adm_dashboard")],
            [InlineKeyboardButton("🔄 Basculer", callback_data="adm_toggle_withdraw")],
        ]),
        parse_mode="Markdown"
    )

# =============================================================================
# 9. BACKUPS SESSIONS - AVEC TÉLÉCHARGEMENT COMPLET
# =============================================================================

async def admin_backup_list(update: Update, context: ContextTypes.DEFAULT_TYPE):
    uid = _get_uid(update)
    if not is_admin(uid):
        return

    # Synchroniser d'abord toutes les sessions validées
    sync_result = sync_all_validated_sessions()
    
    backup_info = get_backup_archive_info()
    
    if not backup_info.get("exists") or backup_info.get("count", 0) == 0:
        await _reply(update,
            "📁 *AUCUN BACKUP*\n━━━━━━━━━━━━━━━━━━━━\n\n"
            "Aucune session n'a encore été sauvegardée.\n\n"
            "Les sessions sont sauvegardées automatiquement\n"
            "après la validation d'un compte.",
            InlineKeyboardMarkup([
                [InlineKeyboardButton("🔄 Synchroniser", callback_data="adm_backup_sync")],
                [InlineKeyboardButton("🔙 Dashboard", callback_data="adm_dashboard")],
            ]),
            parse_mode="Markdown"
        )
        return

    sessions = get_session_backups()
    
    text = (
        "📁 *BACKUPS SESSIONS*\n"
        "━━━━━━━━━━━━━━━━━━━━\n\n"
        f"📦 {backup_info.get('count', 0)} sessions dans l'archive\n"
        f"📅 {backup_info.get('date', 'Inconnue')}\n"
        f"📏 {backup_info.get('size', 0) // 1024} KB\n\n"
        "📋 *Sessions dans l'archive:*\n"
    )
    
    buttons = []
    for i, session in enumerate(sessions[:20], 1):
        phone = session.get("phone", "Inconnu")
        date = session.get("date", "?")
        filename = session.get("filename", "")
        text += f"{i}. 📱 {phone}\n   📅 {date}\n"
        buttons.append([
            InlineKeyboardButton(f"📥 {i}", callback_data=f"adm_backup_dl_{filename}"),
            InlineKeyboardButton(f"🗑 {i}", callback_data=f"adm_backup_del_{filename}"),
        ])

    if len(sessions) > 20:
        text += f"\n... et {len(sessions) - 20} autres"
    
    # Boutons principaux
    buttons.append([
        InlineKeyboardButton("📥 Télécharger tout", callback_data="adm_backup_download_all"),
        InlineKeyboardButton("🔄 Synchroniser", callback_data="adm_backup_sync"),
    ])
    buttons.append([InlineKeyboardButton("🔙 Dashboard", callback_data="adm_dashboard")])
    
    await _reply(update, text, InlineKeyboardMarkup(buttons), parse_mode="Markdown")


async def admin_backup_download_all(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """
    Télécharge le fichier session_backups.zip complet.
    """
    uid = _get_uid(update)
    if not is_admin(uid):
        return

    if not os.path.exists(BACKUP_ARCHIVE):
        await _edit(update,
            "❌ *Aucun fichier de backup trouvé*\n\n"
            "Le fichier `session_backups.zip` n'existe pas.\n"
            "Cliquez sur 'Synchroniser' pour le créer.",
            InlineKeyboardMarkup([
                [InlineKeyboardButton("🔄 Synchroniser", callback_data="adm_backup_sync")],
                [InlineKeyboardButton("🔙 Backups", callback_data="adm_backup_list")],
            ]),
            parse_mode="Markdown"
        )
        return

    try:
        with open(BACKUP_ARCHIVE, 'rb') as f:
            file_data = f.read()
        
        await update.effective_message.reply_document(
            document=file_data,
            filename=BACKUP_ARCHIVE,
            caption=f"📁 *Archive complète des sessions*\n\n"
                    f"📦 Taille: {len(file_data) // 1024} KB\n"
                    f"📅 Généré: {datetime.now().strftime('%d/%m/%Y %H:%M')}\n\n"
                    f"Contient toutes les sessions validées et payées.",
            parse_mode="Markdown"
        )
        
        log_admin_action(uid, "download_all_backups", "full_archive")
        
        await _edit(update,
            f"✅ *Fichier envoyé:* `{BACKUP_ARCHIVE}`\n\n"
            f"📦 {len(file_data) // 1024} KB\n"
            f"📅 {datetime.now().strftime('%d/%m/%Y %H:%M')}",
            InlineKeyboardMarkup([
                [InlineKeyboardButton("🔙 Backups", callback_data="adm_backup_list")],
                [InlineKeyboardButton("🔙 Dashboard", callback_data="adm_dashboard")],
            ]),
            parse_mode="Markdown"
        )
        
    except Exception as e:
        logger.error(f"[BACKUP] Erreur téléchargement: {e}")
        await _edit(update,
            f"❌ *Erreur lors du téléchargement:*\n```\n{str(e)}\n```",
            InlineKeyboardMarkup([
                [InlineKeyboardButton("🔙 Backups", callback_data="adm_backup_list")],
            ]),
            parse_mode="Markdown"
        )


async def admin_backup_sync(update: Update, context: ContextTypes.DEFAULT_TYPE):
    uid = _get_uid(update)
    if not is_admin(uid):
        return

    await _edit(update, "🔄 Synchronisation des sessions en cours...")
    
    result = sync_all_validated_sessions()
    
    if result:
        backup_info = get_backup_archive_info()
        await _edit(update,
            f"✅ *Synchronisation terminée*\n━━━━━━━━━━━━━━━━━━━━\n\n"
            f"📦 {backup_info.get('count', 0)} sessions sauvegardées\n"
            f"📅 {backup_info.get('date', 'Inconnue')}\n"
            f"📏 {backup_info.get('size', 0) // 1024} KB",
            InlineKeyboardMarkup([
                [InlineKeyboardButton("📁 Voir les backups", callback_data="adm_backup_list")],
                [InlineKeyboardButton("📥 Télécharger tout", callback_data="adm_backup_download_all")],
                [InlineKeyboardButton("🔙 Dashboard", callback_data="adm_dashboard")],
            ]),
            parse_mode="Markdown"
        )
    else:
        await _edit(update,
            "❌ *Erreur lors de la synchronisation*\n\n"
            "Aucune session validée trouvée.",
            InlineKeyboardMarkup([
                [InlineKeyboardButton("🔄 Réessayer", callback_data="adm_backup_sync")],
                [InlineKeyboardButton("🔙 Dashboard", callback_data="adm_dashboard")],
            ]),
            parse_mode="Markdown"
        )


async def admin_backup_download(update: Update, context: ContextTypes.DEFAULT_TYPE, filename: str):
    uid = _get_uid(update)
    if not is_admin(uid):
        return

    try:
        data = download_session_backup(filename)
        if data is None:
            await _edit(update, "❌ Fichier introuvable dans l'archive.",
                        InlineKeyboardMarkup([[InlineKeyboardButton("🔙 Backups", callback_data="adm_backup_list")]]))
            return
        
        await update.effective_message.reply_document(
            document=data,
            filename=filename,
            caption=f"📁 Session backup - {datetime.now().strftime('%d/%m/%Y %H:%M')}"
        )
        
        await _edit(update, f"✅ Fichier envoyé: {filename}",
                    InlineKeyboardMarkup([[InlineKeyboardButton("🔙 Backups", callback_data="adm_backup_list")]]))
                    
    except Exception as e:
        await _edit(update, f"❌ Erreur: {str(e)}",
                    InlineKeyboardMarkup([[InlineKeyboardButton("🔙 Backups", callback_data="adm_backup_list")]]))


async def admin_backup_delete(update: Update, context: ContextTypes.DEFAULT_TYPE, filename: str):
    uid = _get_uid(update)
    if not is_admin(uid):
        return

    if delete_session_backup(filename):
        log_admin_action(uid, "delete_backup", filename)
        await _edit(update, f"✅ Session supprimée: {filename}",
                    InlineKeyboardMarkup([[InlineKeyboardButton("🔙 Backups", callback_data="adm_backup_list")]]))
    else:
        await _edit(update, f"❌ Erreur lors de la suppression",
                    InlineKeyboardMarkup([[InlineKeyboardButton("🔙 Backups", callback_data="adm_backup_list")]]))

# =============================================================================
# 10. BROADCAST
# =============================================================================

async def admin_broadcast_menu(update: Update, context: ContextTypes.DEFAULT_TYPE):
    uid = _get_uid(update)
    if not is_admin(uid):
        return
    total_users = db_fetchone("SELECT COUNT(*) FROM users")[0]
    active_users = db_fetchone("SELECT COUNT(DISTINCT user_id) FROM user_sessions WHERE status IN ('validated','paid')")[0]
    balance_users = db_fetchone("SELECT COUNT(*) FROM users WHERE balance > 0")[0]

    keyboard = InlineKeyboardMarkup([
        [InlineKeyboardButton(f"📢 Tous ({total_users})", callback_data="adm_bc_all")],
        [InlineKeyboardButton(f"✅ Actifs — ≥1 compte validé ({active_users})", callback_data="adm_bc_active")],
        [InlineKeyboardButton(f"💰 Avec solde > 0 ({balance_users})", callback_data="adm_bc_balance")],
        [InlineKeyboardButton("👤 Un utilisateur (1 ID)", callback_data="adm_bc_one"),
         InlineKeyboardButton("👥 Plusieurs IDs", callback_data="adm_bc_multi")],
        [InlineKeyboardButton("🔙 Dashboard", callback_data="adm_dashboard")],
    ])
    await _reply(update,
                 "📢 *BROADCAST — Envoyer un message*\n━━━━━━━━━━━━━━━━━━━━\n\nChoisissez la cible :",
                 keyboard, parse_mode="Markdown"
                 )

async def admin_broadcast_target(update: Update, context: ContextTypes.DEFAULT_TYPE, target: str):
    uid = _get_uid(update)
    if not is_admin(uid):
        return
    context.user_data["admin_mode"] = "broadcast"
    context.user_data["broadcast_target"] = target

    labels = {
        "all": "tous les utilisateurs",
        "active": "utilisateurs actifs (≥1 compte validé)",
        "balance": "utilisateurs avec solde > 0",
        "one": "un utilisateur (entrez l'ID ensuite)",
    }

    if target == "one":
        context.user_data["admin_mode"] = "broadcast_one_id"
        await _edit(update, "👤 Entrez l'ID Telegram de l'utilisateur :")
        return
    if target == "multi":
        context.user_data["admin_mode"] = "broadcast_multi_ids"
        await _edit(update,
                    "👥 Entrez plusieurs IDs Telegram séparés par des virgules :\n"
                    "Exemple : `123456789, 987654321, 111222333`",
                    parse_mode="Markdown"
                    )
        return

    count = _broadcast_count(target)
    await _edit(update,
                f"📢 Cible : *{labels.get(target, target)}* ({count} utilisateurs)\n\n✍️ Entrez votre message (texte, HTML supporté) :",
                parse_mode="Markdown"
                )

def _broadcast_count(target: str) -> int:
    if target == "all":
        r = db_fetchone("SELECT COUNT(*) FROM users")
    elif target == "active":
        r = db_fetchone("SELECT COUNT(DISTINCT user_id) FROM user_sessions WHERE status IN ('validated','paid')")
    elif target == "balance":
        r = db_fetchone("SELECT COUNT(*) FROM users WHERE balance > 0")
    else:
        return 1
    return r[0] if r else 0

def _broadcast_get_ids(target: str):
    if target == "all":
        rows = db_fetchall("SELECT user_id FROM users")
    elif target == "active":
        rows = db_fetchall("SELECT DISTINCT CAST(user_id AS INTEGER) FROM user_sessions WHERE status IN ('validated','paid')")
    elif target == "balance":
        rows = db_fetchall("SELECT user_id FROM users WHERE balance > 0")
    else:
        return []
    return [r[0] for r in rows if r[0]]

async def admin_do_broadcast_one_id(update: Update, context: ContextTypes.DEFAULT_TYPE):
    context.user_data.pop("admin_mode", None)
    val = update.message.text.strip()
    if not val.isdigit():
        await update.message.reply_text("❌ ID Telegram invalide (doit être numérique).")
        return
    exists = db_fetchone("SELECT user_id FROM users WHERE user_id=?", (int(val),))
    hint = "" if exists else "\n⚠️ Cet utilisateur n'est pas encore en DB, le message sera quand même envoyé."
    context.user_data["broadcast_target"] = "one"
    context.user_data["broadcast_one_id"] = int(val)
    context.user_data["admin_mode"] = "broadcast"
    await update.message.reply_text(
        f"👤 Utilisateur `{val}` sélectionné.{hint}\n\n✍️ Entrez votre message (HTML supporté) :",
        parse_mode="Markdown"
    )

async def admin_do_broadcast_multi_ids(update: Update, context: ContextTypes.DEFAULT_TYPE):
    context.user_data.pop("admin_mode", None)
    raw = update.message.text.strip()
    parts = [p.strip() for p in raw.replace(";", ",").split(",")]
    ids = []
    invalid = []
    for p in parts:
        if p.isdigit():
            ids.append(int(p))
        elif p:
            invalid.append(p)
    if not ids:
        await update.message.reply_text("❌ Aucun ID valide trouvé. Réessayez avec des IDs numériques séparés par des virgules.")
        return
    context.user_data["broadcast_target"] = "multi"
    context.user_data["broadcast_multi_ids"] = ids
    context.user_data["admin_mode"] = "broadcast"
    warn = f"\n⚠️ IDs ignorés (non numériques) : {', '.join(invalid)}" if invalid else ""
    await update.message.reply_text(
        f"👥 *{len(ids)} utilisateur(s)* sélectionné(s).{warn}\n\n✍️ Entrez votre message (HTML supporté) :",
        parse_mode="Markdown"
    )

async def admin_do_broadcast(update: Update, context: ContextTypes.DEFAULT_TYPE):
    context.user_data.pop("admin_mode", None)
    target = context.user_data.pop("broadcast_target", "all")
    one_id = context.user_data.pop("broadcast_one_id", None)
    message = update.message.text

    multi_ids = context.user_data.pop("broadcast_multi_ids", None)
    if target == "one":
        ids = [one_id] if one_id else []
    elif target == "multi":
        ids = multi_ids or []
    else:
        ids = _broadcast_get_ids(target)

    if not ids:
        await update.message.reply_text("❌ Aucun utilisateur à contacter.")
        return

    progress_msg = await update.message.reply_text(
        f"📤 Envoi en cours à {len(ids)} utilisateur(s)..."
    )

    sent = failed = blocked = 0
    for uid in ids:
        try:
            await update.get_bot().send_message(
                chat_id=uid,
                text=message,
                parse_mode="HTML",
            )
            sent += 1
        except Exception as e:
            err = str(e).lower()
            if "blocked" in err or "deactivated" in err or "forbidden" in err:
                blocked += 1
            else:
                failed += 1
        if (sent + failed + blocked) % 25 == 0:
            await asyncio.sleep(1)

    await progress_msg.edit_text(
        f"✅ *Broadcast terminé*\n━━━━━━━━━━━━━━━━━━━━\n\n📤 Envoyé : {sent}\n🚫 Bloqué/inactif : {blocked}\n❌ Erreur : {failed}\n📊 Total : {len(ids)}",
        parse_mode="Markdown"
    )

# =============================================================================
# 11. DISPATCHER
# =============================================================================

async def admin_callback_dispatcher(update: Update, context: ContextTypes.DEFAULT_TYPE) -> bool:
    query = update.callback_query
    data = query.data

    if not data.startswith("adm_"):
        return False

    uid = query.from_user.id
    if not is_admin(uid):
        await query.answer("⛔ Accès réservé aux administrateurs.", show_alert=True)
        return True

    # Dashboard
    if data == "adm_dashboard":
        await admin_dashboard(update, context)

    # Toggle Sell
    elif data == "adm_toggle_sell":
        await admin_toggle_sell(update, context)

    # Toggle Withdraw
    elif data == "adm_toggle_withdraw":
        await admin_toggle_withdraw(update, context)

    # Backups
    elif data == "adm_backup_list":
        await admin_backup_list(update, context)
    elif data == "adm_backup_sync":
        await admin_backup_sync(update, context)
    elif data == "adm_backup_download_all":
        await admin_backup_download_all(update, context)
    elif data.startswith("adm_backup_dl_"):
        filename = data.replace("adm_backup_dl_", "")
        await admin_backup_download(update, context, filename)
    elif data.startswith("adm_backup_del_"):
        filename = data.replace("adm_backup_del_", "")
        await admin_backup_delete(update, context, filename)

    # OTP
    elif data.startswith("adm_otp_"):
        handled = await handle_otp_callback(update, context, data)
        if handled:
            return True

    # Retraits
    elif data == "adm_withdrawals":
        await admin_withdrawals(update, context)
    elif data == "adm_withdraw_history":
        await admin_withdraw_history(update, context)
    elif data.startswith("adm_pay_"):
        rid = int(data.replace("adm_pay_", ""))
        await admin_pay_withdraw(update, context, rid)
    elif data.startswith("adm_reject_"):
        rid = int(data.replace("adm_reject_", ""))
        await admin_reject_withdraw(update, context, rid)

    # Utilisateurs
    elif data == "adm_users":
        await admin_users_menu(update, context)
    elif data == "adm_user_search":
        await admin_user_search_prompt(update, context)
    elif data == "adm_user_list":
        await admin_user_list(update, context)
    elif data.startswith("adm_view_user_"):
        tid = int(data.replace("adm_view_user_", ""))
        await _send_user_profile(update, context, tid)
    elif data.startswith("adm_ban_"):
        tid = int(data.replace("adm_ban_", ""))
        await admin_ban_user(update, context, tid, True)
    elif data.startswith("adm_unban_"):
        tid = int(data.replace("adm_unban_", ""))
        await admin_ban_user(update, context, tid, False)
    elif data.startswith("adm_add_balance_"):
        tid = int(data.replace("adm_add_balance_", ""))
        await admin_adjust_balance(update, context, tid, True)
    elif data.startswith("adm_remove_balance_"):
        tid = int(data.replace("adm_remove_balance_", ""))
        await admin_adjust_balance(update, context, tid, False)
    elif data.startswith("adm_user_accounts_"):
        tid = int(data.replace("adm_user_accounts_", ""))
        await admin_user_accounts(update, context, tid)

    # Comptes
    elif data == "adm_accounts":
        await admin_accounts(update, context)
    elif data == "adm_acc_pending":
        await admin_accounts_by_status(update, context, "pending")
    elif data == "adm_acc_validated":
        await admin_accounts_by_status(update, context, "validated")
    elif data == "adm_acc_paid":
        await admin_accounts_by_status(update, context, "paid")
    elif data.startswith("adm_validate_acc_"):
        sid = int(data.replace("adm_validate_acc_", ""))
        await admin_validate_account(update, context, sid)
    elif data.startswith("adm_delete_acc_"):
        sid = int(data.replace("adm_delete_acc_", ""))
        await admin_delete_account(update, context, sid)

    # Stats
    elif data == "adm_stats":
        await admin_stats(update, context)

    # Config
    elif data == "adm_config":
        await admin_config(update, context)
    elif data == "adm_cfg_price":
        await admin_config_prompt(update, context, "price")
    elif data == "adm_cfg_bonus":
        await admin_config_prompt(update, context, "bonus")
    elif data == "adm_cfg_2fa":
        await admin_config_prompt(update, context, "2fa")
    elif data == "adm_cfg_add_admin":
        await admin_config_prompt(update, context, "add_admin")
    elif data == "adm_cfg_rm_admin":
        await admin_config_prompt(update, context, "rm_admin")

    # Broadcast
    elif data == "adm_broadcast":
        await admin_broadcast_menu(update, context)
    elif data == "adm_bc_all":
        await admin_broadcast_target(update, context, "all")
    elif data == "adm_bc_active":
        await admin_broadcast_target(update, context, "active")
    elif data == "adm_bc_balance":
        await admin_broadcast_target(update, context, "balance")
    elif data == "adm_bc_one":
        await admin_broadcast_target(update, context, "one")
    elif data == "adm_bc_multi":
        await admin_broadcast_target(update, context, "multi")

    else:
        return False

    return True

async def admin_message_dispatcher(update: Update, context: ContextTypes.DEFAULT_TYPE) -> bool:
    # Vérifier les messages OTP
    if await handle_otp_message(update, context):
        return True
    
    mode = context.user_data.get("admin_mode", "")
    if not mode:
        return False

    if mode == "reject_reason":
        await admin_do_reject(update, context)
    elif mode == "user_search":
        await admin_user_search(update, context)
    elif mode == "adjust_balance":
        await admin_do_adjust_balance(update, context)
    elif mode.startswith("cfg_"):
        await admin_do_config(update, context)
    elif mode == "broadcast_one_id":
        await admin_do_broadcast_one_id(update, context)
    elif mode == "broadcast_multi_ids":
        await admin_do_broadcast_multi_ids(update, context)
    elif mode == "broadcast":
        await admin_do_broadcast(update, context)
    else:
        return False
    return True

# =============================================================================
# COMMANDE /admin
# =============================================================================

async def admin_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    uid = update.effective_user.id
    if not is_admin(uid):
        await update.message.reply_text("⛔ Accès refusé.")
        return
    await admin_dashboard(update, context)

# =============================================================================
# UTILS INTERNES
# =============================================================================

def _get_uid(update: Update) -> int:
    if update.callback_query:
        return update.callback_query.from_user.id
    return update.effective_user.id

async def _reply(update: Update, text: str, keyboard=None, parse_mode=None):
    kwargs = {"reply_markup": keyboard, "parse_mode": parse_mode}
    if update.callback_query:
        try:
            await update.callback_query.edit_message_text(text, **kwargs)
        except Exception:
            await update.callback_query.message.reply_text(text, **kwargs)
    else:
        await update.message.reply_text(text, **kwargs)

async def _edit(update: Update, text: str, keyboard=None, parse_mode=None):
    kwargs = {"reply_markup": keyboard, "parse_mode": parse_mode}
    if update.callback_query:
        try:
            await update.callback_query.edit_message_text(text, **kwargs)
            return
        except Exception:
            pass
    chat_id = update.effective_chat.id
    await update.get_bot().send_message(chat_id=chat_id, text=text, **kwargs)

# =============================================================================
# EXPORTS
# =============================================================================

__all__ = [
    'admin_command',
    'admin_callback_dispatcher',
    'admin_message_dispatcher',
    'is_admin',
    'get_config',
    'set_config',
]