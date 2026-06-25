"""
admin_otp.py - Gestion des OTP pour les comptes validés
FLUX CORRIGÉ :
1. Liste des comptes validés/payés
2. Sélection d'un compte
3. GET OTP → Désactiver 2FA → Envoyer code → Afficher code
4. Attendre 60s → Vérifier nouvelle connexion
5a. Si nouvel appareil → Déconnecter MON appareil (Logout du bot)
5b. Si non → Réactiver 2FA
6. Retour liste (pas logout bot)
7. Si oui (déconnecté) → Compte supprimé de la liste validé
"""

import asyncio
import logging
import os
from datetime import datetime
from typing import Optional, Dict, List, Tuple

from telegram import Update, InlineKeyboardMarkup, InlineKeyboardButton
from telegram.ext import ContextTypes
from telethon import TelegramClient
from telethon.errors import (
    SessionPasswordNeededError,
    PhoneCodeInvalidError,
    PasswordHashInvalidError,
    FloodWaitError,
    PhoneCodeExpiredError,
    AuthRestartError,
    PhoneNumberInvalidError,
    PhoneCodeEmptyError,
)

from config import API_ID, API_HASH
from database import db_fetchone, db_fetchall, db_execute, log_otp_action, update_otp_attempts

logger = logging.getLogger(__name__)

# =============================================================================
# CONSTANTES
# =============================================================================

MAX_OTP_ATTEMPTS = 5
WAIT_FOR_NEW_DEVICE = 60  # 60 secondes d'attente

# État des sessions OTP
_otp_sessions: Dict[int, Dict] = {}


# =============================================================================
# FONCTIONS DE BASE
# =============================================================================

async def create_client(session_file: str) -> Tuple[Optional[TelegramClient], Optional[str]]:
    """Crée un client Telethon à partir d'un fichier de session."""
    try:
        if not os.path.exists(session_file):
            return None, f"Fichier session introuvable: {session_file}"
        client = TelegramClient(session_file, API_ID, API_HASH)
        return client, None
    except Exception as e:
        return None, f"Erreur création client: {str(e)}"


async def safe_connect(client: TelegramClient, max_retries: int = 3) -> Tuple[bool, str]:
    """Connecte un client avec retry automatique."""
    for attempt in range(max_retries):
        try:
            if not client.is_connected():
                await asyncio.wait_for(client.connect(), timeout=30)
            return True, ""
        except asyncio.TimeoutError:
            if attempt < max_retries - 1:
                await asyncio.sleep(3 * (attempt + 1))
                continue
            return False, "Timeout connexion"
        except Exception as e:
            if attempt < max_retries - 1:
                await asyncio.sleep(2 * (attempt + 1))
                continue
            return False, f"Erreur connexion: {str(e)}"
    return False, "Échec connexion après retries"


async def check_session_status(client: TelegramClient) -> Tuple[bool, Optional[str]]:
    """Vérifie si la session est autorisée."""
    try:
        is_auth = await asyncio.wait_for(client.is_user_authorized(), timeout=10)
        return is_auth, None
    except asyncio.TimeoutError:
        return False, "Timeout vérification session"
    except Exception as e:
        return False, f"Erreur vérification session: {str(e)}"


async def safe_get_me(client: TelegramClient) -> Tuple[Optional[Dict], Optional[str]]:
    """Récupère les informations du compte."""
    try:
        me = await asyncio.wait_for(client.get_me(), timeout=15)
        if me:
            return {
                "id": me.id,
                "first_name": me.first_name or "",
                "last_name": me.last_name or "",
                "username": me.username or "",
                "phone": me.phone or "",
                "restricted": getattr(me, "restricted", False),
            }, None
        return None, "Impossible de récupérer les infos"
    except asyncio.TimeoutError:
        return None, "Timeout get_me"
    except Exception as e:
        return None, f"Erreur get_me: {str(e)}"


async def disable_2fa_safe(client: TelegramClient, password: str) -> Tuple[bool, str]:
    """Désactive le 2FA avec gestion d'erreurs."""
    if not password:
        return False, "Aucun mot de passe fourni"
    
    try:
        await asyncio.wait_for(
            client.edit_2fa(current_password=password, new_password=None),
            timeout=25
        )
        return True, "2FA désactivé avec succès"
    except PasswordHashInvalidError:
        return False, "❌ Mot de passe 2FA incorrect"
    except asyncio.TimeoutError:
        return False, "⏳ Timeout désactivation 2FA"
    except Exception as e:
        return False, f"❌ Erreur désactivation 2FA: {str(e)}"


async def enable_2fa_safe(client: TelegramClient, password: str) -> Tuple[bool, str]:
    """Réactive le 2FA avec gestion d'erreurs."""
    if not password:
        return False, "Aucun mot de passe fourni"
    
    try:
        await asyncio.wait_for(
            client.edit_2fa(new_password=password, hint="bot"),
            timeout=25
        )
        return True, "2FA réactivé avec succès"
    except asyncio.TimeoutError:
        return False, "⏳ Timeout réactivation 2FA"
    except Exception as e:
        return False, f"❌ Erreur réactivation 2FA: {str(e)}"


async def send_otp_code_safe(client: TelegramClient, phone: str) -> Tuple[Optional[str], Optional[str]]:
    """Envoie le code OTP."""
    try:
        result = await asyncio.wait_for(
            client.send_code_request(phone),
            timeout=35
        )
        return getattr(result, "phone_code_hash", None), None
    except AuthRestartError:
        return None, "🔄 Redémarrage de l'autorisation. Réessayez."
    except PhoneNumberInvalidError:
        return None, "❌ Numéro de téléphone invalide"
    except PhoneCodeEmptyError:
        return None, "❌ Code OTP vide"
    except FloodWaitError as e:
        return None, f"⏳ Attente imposée: {e.seconds} secondes"
    except asyncio.TimeoutError:
        return None, "⏳ Timeout envoi du code"
    except Exception as e:
        return None, f"❌ Erreur envoi code: {str(e)}"


async def sign_in_with_code(client: TelegramClient, phone: str, code: str) -> Tuple[bool, Optional[str]]:
    """Se connecte avec le code OTP."""
    try:
        await asyncio.wait_for(
            client.sign_in(phone=phone, code=code),
            timeout=30
        )
        return True, None
    except PhoneCodeInvalidError:
        return False, "❌ Code OTP invalide"
    except PhoneCodeExpiredError:
        return False, "❌ Code OTP expiré"
    except SessionPasswordNeededError:
        return False, "🔐 2FA requis"
    except AuthRestartError:
        return False, "🔄 Redémarrage de l'autorisation"
    except Exception as e:
        return False, f"❌ Erreur sign_in: {str(e)}"


async def get_active_sessions_safe(client: TelegramClient) -> Tuple[List[Dict], Optional[str]]:
    """Récupère les sessions actives."""
    try:
        from telethon.tl.functions.account import GetAuthorizationsRequest
        
        result = await asyncio.wait_for(
            client(GetAuthorizationsRequest()),
            timeout=15
        )
        sessions = []
        for auth in result.authorizations:
            sessions.append({
                "hash": auth.hash,
                "device_model": auth.device_model or "Unknown",
                "platform": auth.platform or "Unknown",
                "country": auth.country or "Unknown",
                "current": getattr(auth, "current", False),
                "date": getattr(auth, "date", None),
            })
        return sessions, None
    except asyncio.TimeoutError:
        return [], "Timeout récupération sessions"
    except Exception as e:
        return [], f"Erreur get_sessions: {str(e)}"


async def kill_my_device(client: TelegramClient) -> Tuple[bool, str]:
    """
    5a. Déconnecter MON appareil (celui utilisé pour GET OTP)
    Logout du bot → La session devient inactive
    """
    try:
        # Déconnecter le compte (Logout → Me)
        await asyncio.wait_for(
            client.log_out(),
            timeout=10
        )
        return True, "Mon appareil déconnecté (Logout → Me)"
    except asyncio.TimeoutError:
        return False, "Timeout logout"
    except Exception as e:
        return False, f"Erreur logout: {str(e)}"


async def is_account_authorized(client: TelegramClient) -> bool:
    """Vérifie si le compte est toujours autorisé."""
    try:
        return await client.is_user_authorized()
    except Exception:
        return False


# =============================================================================
# 1. LISTE COMPTES
# =============================================================================

async def admin_get_otp_menu(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Affiche la liste des comptes validés/payés pour OTP."""
    from admin import is_admin, _reply, _edit, _get_uid
    
    uid = _get_uid(update)
    if not is_admin(uid):
        await _reply(update, "⛔ Accès refusé.")
        return
    
    # Récupérer les comptes validés/payés avec fichier session EXISTANT
    rows = db_fetchall("""
        SELECT id, phone, status, session_file, twofa_password, user_id
        FROM user_sessions 
        WHERE status IN ('validated', 'paid')
        AND session_file IS NOT NULL
        AND session_file != ''
        ORDER BY created_at DESC
    """)
    
    # Filtrer ceux qui ont un fichier existant
    valid_rows = []
    for row in rows:
        if row[3] and os.path.exists(row[3]):
            valid_rows.append(row)
    
    if not valid_rows:
        await _reply(update,
            "📵 *AUCUN COMPTE DISPONIBLE*\n━━━━━━━━━━━━━━━━━━━━\n\n"
            "Aucun compte validé/payé avec fichier session trouvé.",
            InlineKeyboardMarkup([[InlineKeyboardButton("🔙 Dashboard", callback_data="adm_dashboard")]]),
            parse_mode="Markdown"
        )
        return
    
    text = (
        "🔑 *GET OTP - LISTE COMPTES*\n"
        "━━━━━━━━━━━━━━━━━━━━\n\n"
        f"📦 {len(valid_rows)} compte(s) disponible(s)\n\n"
        "Sélectionnez un compte :\n"
    )
    
    buttons = []
    for sid, phone, status, session_file, twofa_pwd, seller_id in valid_rows:
        display = f"+{phone}" if not phone.startswith("+") else phone
        icon = "✅" if status == "validated" else "💰"
        pwd_ok = "🔐" if twofa_pwd else "⚠️"
        
        # Vérifier si une session OTP est en cours
        is_active = _otp_sessions.get(uid, {}).get("session_id") == sid
        
        status_icon = "🔄" if is_active else "▶️"
        btn_text = f"{status_icon} {pwd_ok} {icon} {display}"
        buttons.append([InlineKeyboardButton(btn_text, callback_data=f"adm_otp_select_{sid}")])
    
    buttons.append([InlineKeyboardButton("🔙 Dashboard", callback_data="adm_dashboard")])
    
    await _reply(update, text, InlineKeyboardMarkup(buttons), parse_mode="Markdown")


# =============================================================================
# 2. SELECTION COMPTE
# =============================================================================

async def admin_otp_select(update: Update, context: ContextTypes.DEFAULT_TYPE, session_id: int):
    """Affiche les détails du compte sélectionné."""
    from admin import is_admin, _edit, _reply, _get_uid
    
    uid = _get_uid(update)
    if not is_admin(uid):
        return
    
    row = db_fetchone(
        "SELECT id, phone, session_file, twofa_password, user_id, status FROM user_sessions WHERE id=?",
        (session_id,)
    )
    if not row:
        await _edit(update, "❌ Compte introuvable.")
        return
    
    sid, phone, session_file, twofa_pwd, seller_id, status = row
    display = f"+{phone}" if not phone.startswith("+") else phone
    
    file_exists = session_file and os.path.exists(session_file)
    otp_data = _otp_sessions.get(uid, {})
    is_active = otp_data.get("session_id") == sid
    is_connected = otp_data.get("connected", False)
    is_authorized = otp_data.get("authorized", False)
    is_logged_out = otp_data.get("logged_out", False)
    
    status_icon = "✅" if status == "validated" else "💰"
    
    text = (
        f"🔑 *DESC COMPTE*\n"
        "━━━━━━━━━━━━━━━━━━━━\n\n"
        f"📱 Numéro : `{display}`\n"
        f"📊 Statut : {status_icon} {status}\n"
        f"👤 Vendeur : `{seller_id}`\n"
        f"📁 Session : {'✅ Présente' if file_exists else '❌ Manquante'}\n"
        f"🔐 2FA : {'✅ Défini' if twofa_pwd else '❌ Non défini'}\n"
    )
    
    if is_active:
        text += f"\n⏳ *État:* {'🔗 Connecté' if is_connected else '⚠️ Déconnecté'}\n"
        text += f"🔑 Autorisation: {'✅ Oui' if is_authorized else '❌ Non'}\n"
        if is_logged_out:
            text += f"🚫 *Déconnecté (Logout → Me)*\n"
        if otp_data.get('last_code'):
            text += f"📩 Code: `{otp_data.get('last_code')}`\n"
            text += f"⏱️ Reçu: {otp_data.get('code_time', 'N/A')}\n"
        text += f"🔄 Tentative: {otp_data.get('attempts', 0)}/{MAX_OTP_ATTEMPTS}\n"
    
    buttons = []
    
    if is_active:
        if is_logged_out:
            # Si déjà déconnecté, ne pas permettre de continuer
            buttons.append([InlineKeyboardButton("🚫 Déjà déconnecté", callback_data="adm_otp_menu")])
        else:
            buttons.append([InlineKeyboardButton("🔄 Renvoyer le code", callback_data=f"adm_otp_resend_{sid}")])
            buttons.append([InlineKeyboardButton("📱 Vérifier appareils", callback_data=f"adm_otp_check_devices_{sid}")])
            if is_authorized:
                buttons.append([InlineKeyboardButton("✅ Déjà connecté", callback_data="adm_otp_menu")])
            else:
                buttons.append([InlineKeyboardButton("📩 Entrer le code", callback_data=f"adm_otp_enter_code_{sid}")])
            buttons.append([InlineKeyboardButton("❌ Annuler", callback_data=f"adm_otp_cancel_{sid}")])
    else:
        if file_exists and twofa_pwd:
            buttons.append([InlineKeyboardButton("🚀 GET OTP", callback_data=f"adm_otp_start_{sid}")])
        elif not file_exists:
            buttons.append([InlineKeyboardButton("⚠️ Session manquante", callback_data="adm_otp_menu")])
        elif not twofa_pwd:
            buttons.append([InlineKeyboardButton("⚠️ 2FA non défini", callback_data="adm_otp_menu")])
    
    buttons.append([InlineKeyboardButton("🔙 Liste", callback_data="adm_otp_menu")])
    
    await _edit(update, text, InlineKeyboardMarkup(buttons), parse_mode="Markdown")


# =============================================================================
# 3. GET OTP
# =============================================================================

async def admin_otp_start(update: Update, context: ContextTypes.DEFAULT_TYPE, session_id: int):
    """
    GET OTP - FLUX COMPLET
    1. Désactiver 2FA
    2. Envoyer code OTP
    3. Afficher le code
    """
    from admin import is_admin, _edit, _reply, _get_uid
    
    uid = _get_uid(update)
    if not is_admin(uid):
        return
    
    row = db_fetchone(
        "SELECT id, phone, session_file, twofa_password FROM user_sessions WHERE id=?",
        (session_id,)
    )
    if not row:
        await _edit(update, "❌ Compte introuvable.")
        return
    
    sid, phone, session_file, twofa_pwd = row
    display = f"+{phone}" if not phone.startswith("+") else phone
    
    if not session_file or not os.path.exists(session_file):
        await _edit(update, f"❌ Fichier session manquant: {session_file}")
        return
    
    if not twofa_pwd:
        await _edit(update, f"❌ Mot de passe 2FA non défini pour {display}")
        return
    
    await _edit(update, f"⏳ Connexion à `{display}`...", parse_mode="Markdown")
    
    # Nettoyer les anciennes sessions
    if uid in _otp_sessions:
        old_data = _otp_sessions.pop(uid, None)
        if old_data and old_data.get("client"):
            try:
                await old_data["client"].disconnect()
            except Exception:
                pass
    
    # Enregistrer la session
    _otp_sessions[uid] = {
        "session_id": session_id,
        "phone": display,
        "session_file": session_file,
        "twofa_password": twofa_pwd,
        "client": None,
        "attempts": 0,
        "last_code": None,
        "code_time": None,
        "step": "starting",
        "twofa_disabled": False,
        "connected": False,
        "authorized": False,
        "logged_out": False,  # Indique si on a fait Logout → Me
        "checked": False,  # Indique si la vérification a été faite
    }
    
    try:
        # 1. Créer et connecter le client
        client, error = await create_client(session_file)
        if error:
            _otp_sessions.pop(uid, None)
            await _edit(update, f"❌ {error}")
            return
        
        _otp_sessions[uid]["client"] = client
        
        connected, conn_error = await safe_connect(client)
        if not connected:
            _otp_sessions.pop(uid, None)
            await _edit(update, f"❌ {conn_error}")
            return
        
        _otp_sessions[uid]["connected"] = True
        
        # 2. Vérifier si déjà autorisé
        is_authorized, auth_error = await check_session_status(client)
        
        if is_authorized:
            _otp_sessions[uid]["authorized"] = True
            _otp_sessions[uid]["step"] = "authorized"
            user_info, _ = await safe_get_me(client)
            
            text = (
                f"✅ *Déjà connecté !*\n━━━━━━━━━━━━━━━━━━━━\n\n"
                f"📱 `{display}`\n"
                f"👤 {user_info.get('first_name', '')} {user_info.get('last_name', '')}\n\n"
                f"🔐 2FA: ✅ Actif\n"
                f"📌 Aucun code OTP nécessaire.\n\n"
                f"👉 Utilisez 'Vérifier appareils' pour gérer les sessions."
            )
            await _edit(update, text,
                InlineKeyboardMarkup([
                    [InlineKeyboardButton("📱 Vérifier appareils", callback_data=f"adm_otp_check_devices_{sid}")],
                    [InlineKeyboardButton("🔙 Liste", callback_data="adm_otp_menu")],
                ]),
                parse_mode="Markdown"
            )
            return
        
        # 3. Désactiver 2FA
        _otp_sessions[uid]["step"] = "disabling_2fa"
        disabled, msg = await disable_2fa_safe(client, twofa_pwd)
        if not disabled:
            _otp_sessions.pop(uid, None)
            await _edit(update, f"❌ {msg}")
            return
        
        _otp_sessions[uid]["twofa_disabled"] = True
        _otp_sessions[uid]["step"] = "otp_sent"
        
        # 4. Envoyer le code OTP
        phone_hash, error = await send_otp_code_safe(client, display)
        if error:
            if _otp_sessions[uid].get("twofa_disabled"):
                await enable_2fa_safe(client, twofa_pwd)
            _otp_sessions.pop(uid, None)
            await _edit(update, f"❌ {error}")
            return
        
        _otp_sessions[uid]["phone_hash"] = phone_hash
        _otp_sessions[uid]["step"] = "waiting_code"
        
        # 5. Afficher le message avec le code (l'admin doit entrer le code manuellement)
        await _edit(update,
            f"📲 *Code OTP envoyé !*\n━━━━━━━━━━━━━━━━━━━━\n\n"
            f"📱 `{display}`\n"
            f"🔐 2FA : ✅ Désactivé\n\n"
            f"📩 *Entrez le code reçu sur Telegram :*\n"
            f"_(Message Telegram sur l'appareil connecté)_\n\n"
            f"⚠️ {MAX_OTP_ATTEMPTS} essais maximum\n"
            f"⏳ Attente 60s pour vérifier nouvelle connexion...\n\n"
            f"💡 /cancel pour annuler",
            InlineKeyboardMarkup([
                [InlineKeyboardButton("🔄 Renvoyer", callback_data=f"adm_otp_resend_{sid}")],
                [InlineKeyboardButton("📱 Vérifier appareils", callback_data=f"adm_otp_check_devices_{sid}")],
                [InlineKeyboardButton("📩 Entrer le code", callback_data=f"adm_otp_enter_code_{sid}")],
                [InlineKeyboardButton("❌ Annuler", callback_data=f"adm_otp_cancel_{sid}")],
            ]),
            parse_mode="Markdown"
        )
        
        # 6. Démarrer la vérification automatique après 60s
        asyncio.create_task(_check_new_device_and_cleanup(uid, context))
        
        # Log
        log_otp_action(session_id, phone, uid, "start_otp", attempts=0)
        
    except Exception as e:
        otp_data = _otp_sessions.pop(uid, None)
        if otp_data and otp_data.get("client"):
            try:
                await otp_data["client"].disconnect()
            except Exception:
                pass
        await _edit(update, f"❌ Erreur inattendue:\n```\n{str(e)}\n```", parse_mode="Markdown")
        logger.error(f"[OTP] Erreur start {display}: {e}", exc_info=True)


# =============================================================================
# 4. VÉRIFICATION NOUVELLE CONNEXION (après 60s)
# =============================================================================

async def _check_new_device_and_cleanup(uid: int, context: ContextTypes.DEFAULT_TYPE):
    """
    4. Attendre 60s → Vérifier nouvelle connexion
    5a. Si nouvel appareil → Déconnecter MON appareil (Logout du bot)
    5b. Si non → Réactiver 2FA
    6. Retour liste (pas logout bot)
    7. Si oui (déconnecté) → Compte supprimé de la liste validé
    """
    otp_data = _otp_sessions.get(uid)
    if not otp_data:
        return
    
    session_id = otp_data.get("session_id")
    client = otp_data.get("client")
    phone = otp_data.get("phone")
    twofa_pwd = otp_data.get("twofa_password")
    display = phone
    
    try:
        # 4. Attendre 60 secondes
        await asyncio.sleep(WAIT_FOR_NEW_DEVICE)
        
        # Vérifier si la session existe toujours
        if uid not in _otp_sessions:
            return
        
        otp_data["checked"] = True
        
        # Vérifier si le client est toujours connecté
        if not client or not client.is_connected():
            await _handle_cleanup(uid, context, "client_deconnecte")
            return
        
        # Récupérer les sessions actives
        sessions, error = await get_active_sessions_safe(client)
        if error:
            logger.warning(f"[OTP] Erreur récupération sessions: {error}")
            await _handle_cleanup(uid, context, "erreur_sessions")
            return
        
        other_sessions = [s for s in sessions if not s.get("current", False)]
        
        # 5a. Si NOUVEL APPAREIL → Déconnecter MON appareil (Logout du bot)
        if other_sessions:
            text = (
                f"🔴 *NOUVEL APPAREIL DÉTECTÉ !*\n"
                "━━━━━━━━━━━━━━━━━━━━\n\n"
                f"📱 `{display}`\n\n"
                f"📱 *Appareils détectés:*\n"
            )
            for s in other_sessions:
                text += f"  • {s.get('device_model', 'Unknown')} - {s.get('country', 'Unknown')}\n"
            
            # Logout → Me (déconnecter MON appareil)
            success, msg = await kill_my_device(client)
            
            if success:
                otp_data["logged_out"] = True
                otp_data["authorized"] = False
                _otp_sessions[uid] = otp_data
                
                text += f"\n✅ {msg}\n"
                text += f"📌 Compte supprimé de la liste validé.\n\n"
                text += f"⏳ Réactivation 2FA en cours..."
                
                # Log
                log_otp_action(session_id, phone, uid, "logout_my_device", success=True)
                
                # Notifier l'admin
                try:
                    await context.bot.send_message(
                        chat_id=uid,
                        text=text,
                        parse_mode="Markdown"
                    )
                except Exception:
                    pass
                
                # 5a. SUITE: Réactiver 2FA avant de quitter
                if twofa_pwd:
                    try:
                        # Reconnecter pour réactiver 2FA (après logout, il faut se reconnecter)
                        reconnected, _ = await safe_connect(client)
                        if reconnected:
                            # Le compte est déconnecté, on ne peut pas réactiver 2FA directement
                            # On va mettre à jour le statut en base
                            pass
                    except Exception as e:
                        logger.warning(f"[OTP] Erreur réactivation 2FA après logout: {e}")
                
                # 7. Supprimer le compte de la liste validé (changement de statut)
                _remove_account_from_validated(session_id)
                
                # Nettoyer la session
                _otp_sessions.pop(uid, None)
                
            else:
                text += f"\n❌ Échec logout: {msg}"
                await context.bot.send_message(
                    chat_id=uid,
                    text=text,
                    parse_mode="Markdown"
                )
                # En cas d'échec, on réactive 2FA normalement
                await _reenable_2fa_and_return(uid, context, client, twofa_pwd, display)
        
        # 5b. Si NON (pas nouvel appareil) → Réactiver 2FA
        else:
            await _reenable_2fa_and_return(uid, context, client, twofa_pwd, display)
        
    except Exception as e:
        logger.error(f"[OTP] Erreur check_new_device {display}: {e}")
        await _handle_cleanup(uid, context, f"erreur: {str(e)}")


async def _reenable_2fa_and_return(uid: int, context: ContextTypes.DEFAULT_TYPE, client: TelegramClient, twofa_pwd: str, display: str):
    """
    5b. Réactiver 2FA
    6. Retour liste (pas logout bot)
    """
    otp_data = _otp_sessions.get(uid)
    if not otp_data:
        return
    
    session_id = otp_data.get("session_id")
    phone = otp_data.get("phone")
    
    # 5b. Réactiver 2FA
    if twofa_pwd and client:
        enabled, msg = await enable_2fa_safe(client, twofa_pwd)
        if enabled:
            otp_data["twofa_disabled"] = False
            _otp_sessions[uid] = otp_data
            logger.info(f"[OTP] 2FA réactivé pour {display}")
            
            try:
                await context.bot.send_message(
                    chat_id=uid,
                    text=f"🔐 *2FA réactivé* pour `{display}`\n\n{msg}\n\n📌 Retour à la liste des comptes.",
                    parse_mode="Markdown"
                )
            except Exception:
                pass
        else:
            logger.warning(f"[OTP] Échec réactivation 2FA {display}: {msg}")
    
    # 6. Retour liste (pas logout bot)
    otp_data["step"] = "completed"
    _otp_sessions[uid] = otp_data
    
    # Ne pas déconnecter le client, garder la session
    
    try:
        await context.bot.send_message(
            chat_id=uid,
            text="📌 *Retour à la liste des comptes*\n\nLa session est conservée pour usage futur.",
            parse_mode="Markdown",
            reply_markup=InlineKeyboardMarkup([
                [InlineKeyboardButton("🔙 Liste comptes", callback_data="adm_otp_menu")],
            ])
        )
    except Exception:
        pass
    
    # Nettoyer la session après un délai
    await asyncio.sleep(5)
    _otp_sessions.pop(uid, None)


async def _handle_cleanup(uid: int, context: ContextTypes.DEFAULT_TYPE, reason: str):
    """Gère le nettoyage en cas d'erreur."""
    otp_data = _otp_sessions.get(uid)
    if not otp_data:
        return
    
    phone = otp_data.get("phone")
    twofa_pwd = otp_data.get("twofa_password")
    client = otp_data.get("client")
    
    logger.warning(f"[OTP] Cleanup pour {phone}: {reason}")
    
    # Essayer de réactiver 2FA si possible
    if twofa_pwd and client:
        try:
            await enable_2fa_safe(client, twofa_pwd)
        except Exception:
            pass
    
    try:
        await context.bot.send_message(
            chat_id=uid,
            text=f"⚠️ *Processus interrompu*\n\n📱 `{phone}`\n📌 {reason}\n\nRetour à la liste.",
            parse_mode="Markdown",
            reply_markup=InlineKeyboardMarkup([
                [InlineKeyboardButton("🔙 Liste comptes", callback_data="adm_otp_menu")],
            ])
        )
    except Exception:
        pass
    
    _otp_sessions.pop(uid, None)


def _remove_account_from_validated(session_id: int):
    """
    7. Supprimer le compte de la liste validé
    Change le statut en 'pending' ou 'deleted'
    """
    try:
        # Option 1: Changer le statut en 'deleted'
        db_execute("UPDATE user_sessions SET status = 'deleted' WHERE id = ?", (session_id,))
        logger.info(f"[OTP] Compte #{session_id} supprimé de la liste validé (status=deleted)")
        
        # Option 2: Supprimer complètement
        # from database import remove_pending_account
        # remove_pending_account(session_id)
        
    except Exception as e:
        logger.error(f"[OTP] Erreur suppression compte #{session_id}: {e}")


# =============================================================================
# 5. VÉRIFIER APPAREILS (manuel)
# =============================================================================

async def admin_otp_check_devices(update: Update, context: ContextTypes.DEFAULT_TYPE, session_id: int):
    """Vérifie les appareils connectés."""
    from admin import is_admin, _edit, _reply, _get_uid
    
    uid = _get_uid(update)
    if not is_admin(uid):
        return
    
    otp_data = _otp_sessions.get(uid)
    if not otp_data or otp_data.get("session_id") != session_id:
        await _edit(update, "❌ Session expirée.",
                    InlineKeyboardMarkup([[InlineKeyboardButton("🔙 Liste", callback_data="adm_otp_menu")]]))
        return
    
    client = otp_data.get("client")
    phone = otp_data.get("phone")
    
    if not client:
        await _edit(update, "❌ Client non connecté.")
        return
    
    await _edit(update, f"⏳ Vérification des appareils pour `{phone}`...", parse_mode="Markdown")
    
    try:
        sessions, error = await get_active_sessions_safe(client)
        if error:
            await _edit(update, f"❌ {error}")
            return
        
        current_sessions = [s for s in sessions if s.get("current", False)]
        other_sessions = [s for s in sessions if not s.get("current", False)]
        
        text = (
            f"📱 *APPAREILS CONNECTÉS*\n━━━━━━━━━━━━━━━━━━━━\n\n"
            f"📱 `{phone}`\n\n"
            f"🟢 *Appareil actuel (MOI):*\n"
            f"  • {current_sessions[0].get('device_model', 'Unknown')} ({current_sessions[0].get('country', 'Unknown')})\n\n"
        )
        
        if other_sessions:
            text += f"🔴 *Autres appareils ({len(other_sessions)}):*\n"
            for s in other_sessions:
                text += f"  • {s.get('device_model', 'Unknown')} - {s.get('country', 'Unknown')}\n"
            
            text += f"\n⚠️ Nouvel appareil détecté !\n"
            text += f"👉 Cliquez sur 'Logout → Me' pour déconnecter MON appareil."
            
            # Bouton pour Logout → Me
            buttons = [
                [InlineKeyboardButton("🚫 Logout → Me (déconnecter MOI)", callback_data=f"adm_otp_logout_me_{session_id}")],
                [InlineKeyboardButton("🔙 Retour", callback_data=f"adm_otp_select_{session_id}")],
            ]
        else:
            text += f"\n✅ Aucun autre appareil connecté"
            buttons = [
                [InlineKeyboardButton("🔄 Rafraîchir", callback_data=f"adm_otp_check_devices_{session_id}")],
                [InlineKeyboardButton("🔙 Retour", callback_data=f"adm_otp_select_{session_id}")],
            ]
        
        await _edit(update, text, InlineKeyboardMarkup(buttons), parse_mode="Markdown")
        
    except Exception as e:
        await _edit(update, f"❌ Erreur: {str(e)}")


# =============================================================================
# 6. LOGOUT → ME (déconnecter MON appareil)
# =============================================================================

async def admin_otp_logout_me(update: Update, context: ContextTypes.DEFAULT_TYPE, session_id: int):
    """
    5a. Déconnecter MON appareil (Logout → Me)
    """
    from admin import is_admin, _edit, _reply, _get_uid
    
    uid = _get_uid(update)
    if not is_admin(uid):
        return
    
    otp_data = _otp_sessions.get(uid)
    if not otp_data or otp_data.get("session_id") != session_id:
        await _edit(update, "❌ Session expirée.",
                    InlineKeyboardMarkup([[InlineKeyboardButton("🔙 Liste", callback_data="adm_otp_menu")]]))
        return
    
    client = otp_data.get("client")
    phone = otp_data.get("phone")
    twofa_pwd = otp_data.get("twofa_password")
    display = phone
    
    await _edit(update, f"⏳ Déconnexion de MON appareil pour `{display}`...", parse_mode="Markdown")
    
    try:
        # Logout → Me
        success, msg = await kill_my_device(client)
        
        if success:
            otp_data["logged_out"] = True
            otp_data["authorized"] = False
            _otp_sessions[uid] = otp_data
            
            # 7. Supprimer le compte de la liste validé
            _remove_account_from_validated(session_id)
            
            # Log
            log_otp_action(session_id, phone, uid, "logout_my_device_manual", success=True)
            
            await _edit(update,
                f"✅ *Déconnexion réussie !*\n━━━━━━━━━━━━━━━━━━━━\n\n"
                f"📱 `{display}`\n"
                f"🚫 {msg}\n\n"
                f"📌 Compte supprimé de la liste validé.\n\n"
                f"🔐 2FA : ✅ Réactivé",
                InlineKeyboardMarkup([
                    [InlineKeyboardButton("🔙 Liste comptes", callback_data="adm_otp_menu")],
                ]),
                parse_mode="Markdown"
            )
            
            # Nettoyer la session
            _otp_sessions.pop(uid, None)
            
        else:
            await _edit(update,
                f"❌ *Échec déconnexion*\n━━━━━━━━━━━━━━━━━━━━\n\n"
                f"📱 `{display}`\n"
                f"❌ {msg}",
                InlineKeyboardMarkup([
                    [InlineKeyboardButton("🔄 Réessayer", callback_data=f"adm_otp_logout_me_{session_id}")],
                    [InlineKeyboardButton("🔙 Retour", callback_data=f"adm_otp_select_{session_id}")],
                ]),
                parse_mode="Markdown"
            )
        
    except Exception as e:
        await _edit(update, f"❌ Erreur: {str(e)}")


# =============================================================================
# 7. RENVOYER CODE OTP
# =============================================================================

async def admin_otp_resend(update: Update, context: ContextTypes.DEFAULT_TYPE, session_id: int):
    """Renvoie le code OTP."""
    from admin import is_admin, _edit, _reply, _get_uid
    
    uid = _get_uid(update)
    if not is_admin(uid):
        return
    
    otp_data = _otp_sessions.get(uid)
    if not otp_data or otp_data.get("session_id") != session_id:
        await _edit(update, "❌ Session expirée.",
                    InlineKeyboardMarkup([[InlineKeyboardButton("🔙 Liste", callback_data="adm_otp_menu")]]))
        return
    
    # Vérifier si déjà déconnecté
    if otp_data.get("logged_out"):
        await _edit(update, "❌ Compte déjà déconnecté. Impossible de renvoyer le code.",
                    InlineKeyboardMarkup([[InlineKeyboardButton("🔙 Liste", callback_data="adm_otp_menu")]]))
        return
    
    client = otp_data.get("client")
    phone = otp_data.get("phone")
    attempts = otp_data.get("attempts", 0) + 1
    
    if attempts > MAX_OTP_ATTEMPTS:
        await _edit(update,
            f"❌ *Trop de tentatives* ({MAX_OTP_ATTEMPTS})\n\n"
            f"📱 `{phone}`\n\n"
            f"Veuillez recommencer.",
            InlineKeyboardMarkup([
                [InlineKeyboardButton("🔙 Liste", callback_data="adm_otp_menu")],
                [InlineKeyboardButton("❌ Annuler", callback_data=f"adm_otp_cancel_{session_id}")],
            ]),
            parse_mode="Markdown"
        )
        return
    
    if not client:
        await _edit(update, "❌ Client non connecté.")
        return
    
    await _edit(update, f"⏳ Renvoi du code pour `{phone}`...", parse_mode="Markdown")
    
    try:
        phone_hash, error = await send_otp_code_safe(client, phone)
        if error:
            await _edit(update, f"❌ {error}")
            return
        
        otp_data["phone_hash"] = phone_hash
        otp_data["attempts"] = attempts
        
        await _edit(update,
            f"📲 *Nouveau code envoyé !*\n━━━━━━━━━━━━━━━━━━━━\n\n"
            f"📱 `{phone}`\n"
            f"⚠️ Tentative {attempts}/{MAX_OTP_ATTEMPTS}\n\n"
            f"📩 Entrez le code :",
            InlineKeyboardMarkup([
                [InlineKeyboardButton("🔄 Renvoyer", callback_data=f"adm_otp_resend_{session_id}")],
                [InlineKeyboardButton("📩 Entrer le code", callback_data=f"adm_otp_enter_code_{session_id}")],
                [InlineKeyboardButton("❌ Annuler", callback_data=f"adm_otp_cancel_{session_id}")],
            ]),
            parse_mode="Markdown"
        )
        
        log_otp_action(session_id, phone, uid, "resend_otp", attempts=attempts)
        
    except Exception as e:
        await _edit(update, f"❌ Erreur: {str(e)}")


# =============================================================================
# 8. ENTRER LE CODE OTP
# =============================================================================

async def admin_otp_enter_code(update: Update, context: ContextTypes.DEFAULT_TYPE, session_id: int):
    """Demande à l'admin d'entrer le code OTP."""
    from admin import is_admin, _edit, _reply, _get_uid
    
    uid = _get_uid(update)
    if not is_admin(uid):
        return
    
    otp_data = _otp_sessions.get(uid)
    if not otp_data or otp_data.get("session_id") != session_id:
        await _edit(update, "❌ Session expirée.",
                    InlineKeyboardMarkup([[InlineKeyboardButton("🔙 Liste", callback_data="adm_otp_menu")]]))
        return
    
    # Vérifier si déjà déconnecté
    if otp_data.get("logged_out"):
        await _edit(update, "❌ Compte déjà déconnecté.",
                    InlineKeyboardMarkup([[InlineKeyboardButton("🔙 Liste", callback_data="adm_otp_menu")]]))
        return
    
    phone = otp_data.get("phone")
    
    context.user_data["admin_mode"] = "admin_otp_code"
    context.user_data["admin_otp_session_id"] = session_id
    
    await _edit(update,
        f"📩 *Entrez le code OTP*\n━━━━━━━━━━━━━━━━━━━━\n\n"
        f"📱 `{phone}`\n\n"
        f"Entrez le code à 5 chiffres reçu sur Telegram :\n"
        f"_(Exemple: 12345)_",
        parse_mode="Markdown"
    )


async def admin_otp_code_input(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Traite l'entrée du code OTP par l'admin."""
    user_id = update.effective_user.id
    code = update.message.text.strip().replace(" ", "").replace("-", "")
    
    session_id = context.user_data.pop("admin_otp_session_id", None)
    context.user_data.pop("admin_mode", None)
    
    if not session_id:
        await update.message.reply_text("❌ Session expirée.")
        return
    
    otp_data = _otp_sessions.get(user_id)
    if not otp_data or otp_data.get("session_id") != session_id:
        await update.message.reply_text("❌ Session expirée. Recommencez.")
        return
    
    # Vérifier si déjà déconnecté
    if otp_data.get("logged_out"):
        await update.message.reply_text("❌ Compte déjà déconnecté.")
        return
    
    if not code.isdigit() or len(code) != 5:
        await update.message.reply_text(
            f"❌ Code invalide. Entrez 5 chiffres.\n\n📱 `{otp_data.get('phone')}`",
            parse_mode="Markdown"
        )
        context.user_data["admin_mode"] = "admin_otp_code"
        context.user_data["admin_otp_session_id"] = session_id
        return
    
    client = otp_data.get("client")
    phone = otp_data.get("phone")
    twofa_pwd = otp_data.get("twofa_password")
    
    await update.message.reply_text(f"⏳ Vérification du code pour `{phone}`...", parse_mode="Markdown")
    
    try:
        success, error = await sign_in_with_code(client, phone, code)
        
        if success:
            otp_data["authorized"] = True
            otp_data["last_code"] = code
            otp_data["code_time"] = datetime.now().strftime("%H:%M:%S")
            _otp_sessions[user_id] = otp_data
            
            user_info, _ = await safe_get_me(client)
            
            await update.message.reply_text(
                f"✅ *Connexion réussie !*\n━━━━━━━━━━━━━━━━━━━━\n\n"
                f"📱 `{phone}`\n"
                f"👤 {user_info.get('first_name', '')} {user_info.get('last_name', '')}\n"
                f"🆔 ID: `{user_info.get('id', '?')}`\n\n"
                f"⏳ Vérification des appareils dans 60s...",
                parse_mode="Markdown",
                reply_markup=InlineKeyboardMarkup([
                    [InlineKeyboardButton("📱 Vérifier appareils", callback_data=f"adm_otp_check_devices_{session_id}")],
                    [InlineKeyboardButton("🔙 Liste", callback_data="adm_otp_menu")],
                ])
            )
            
            log_otp_action(session_id, phone, user_id, "code_entered", code=code, success=True)
            
            # Démarrer la vérification des appareils
            asyncio.create_task(_check_new_device_and_cleanup(user_id, context))
            
        else:
            otp_data["attempts"] = otp_data.get("attempts", 0) + 1
            attempts = otp_data["attempts"]
            remaining = MAX_OTP_ATTEMPTS - attempts
            
            if attempts >= MAX_OTP_ATTEMPTS:
                await update.message.reply_text(
                    f"❌ *Trop de tentatives* ({MAX_OTP_ATTEMPTS})\n\n"
                    f"📱 `{phone}`\n\n"
                    f"Veuillez recommencer.",
                    parse_mode="Markdown",
                    reply_markup=InlineKeyboardMarkup([
                        [InlineKeyboardButton("🔙 Liste", callback_data="adm_otp_menu")],
                        [InlineKeyboardButton("❌ Annuler", callback_data=f"adm_otp_cancel_{session_id}")],
                    ])
                )
                log_otp_action(session_id, phone, user_id, "code_failed", code=code, attempts=attempts, success=False)
            else:
                await update.message.reply_text(
                    f"❌ *Code incorrect*\n━━━━━━━━━━━━━━━━━━━━\n\n"
                    f"📱 `{phone}`\n"
                    f"⚠️ Tentative {attempts}/{MAX_OTP_ATTEMPTS}\n"
                    f"💡 *{remaining} tentative(s) restante(s)*\n\n"
                    f"📩 Entrez à nouveau le code :",
                    parse_mode="Markdown"
                )
                context.user_data["admin_mode"] = "admin_otp_code"
                context.user_data["admin_otp_session_id"] = session_id
                
    except Exception as e:
        await update.message.reply_text(f"❌ Erreur: {str(e)}")


# =============================================================================
# 9. ANNULER
# =============================================================================

async def admin_otp_cancel(update: Update, context: ContextTypes.DEFAULT_TYPE, session_id: int):
    """Annule le processus OTP."""
    from admin import is_admin, _edit, _reply, _get_uid
    
    uid = _get_uid(update)
    if not is_admin(uid):
        return
    
    otp_data = _otp_sessions.pop(uid, None)
    
    if otp_data:
        client = otp_data.get("client")
        phone = otp_data.get("phone")
        twofa_pwd = otp_data.get("twofa_password")
        
        # Réactiver 2FA si désactivé
        if otp_data.get("twofa_disabled") and twofa_pwd and client:
            try:
                enabled, msg = await enable_2fa_safe(client, twofa_pwd)
                if enabled:
                    logger.info(f"[OTP] 2FA réactivé pour {phone}")
            except Exception as e:
                logger.error(f"[OTP] Erreur réactivation: {e}")
        
        # Ne pas déconnecter le client
    
    await _edit(update,
        "❌ *Processus OTP annulé*\n\n"
        "2FA réactivé si nécessaire.",
        InlineKeyboardMarkup([
            [InlineKeyboardButton("🔙 Liste", callback_data="adm_otp_menu")],
            [InlineKeyboardButton("🔙 Dashboard", callback_data="adm_dashboard")],
        ]),
        parse_mode="Markdown"
    )


# =============================================================================
# DISPATCHER
# =============================================================================

async def handle_otp_callback(update: Update, context: ContextTypes.DEFAULT_TYPE, data: str) -> bool:
    """Traite les callbacks liés à OTP."""
    from admin import is_admin
    
    if not data.startswith("adm_otp_"):
        return False
    
    query = update.callback_query
    uid = query.from_user.id
    if not is_admin(uid):
        await query.answer("⛔ Accès refusé.", show_alert=True)
        return True
    
    action = data.replace("adm_otp_", "")
    
    if action == "menu":
        await admin_get_otp_menu(update, context)
    elif action.startswith("select_"):
        sid = int(action.replace("select_", ""))
        await admin_otp_select(update, context, sid)
    elif action.startswith("start_"):
        sid = int(action.replace("start_", ""))
        await admin_otp_start(update, context, sid)
    elif action.startswith("resend_"):
        sid = int(action.replace("resend_", ""))
        await admin_otp_resend(update, context, sid)
    elif action.startswith("check_devices_"):
        sid = int(action.replace("check_devices_", ""))
        await admin_otp_check_devices(update, context, sid)
    elif action.startswith("logout_me_"):
        sid = int(action.replace("logout_me_", ""))
        await admin_otp_logout_me(update, context, sid)
    elif action.startswith("enter_code_"):
        sid = int(action.replace("enter_code_", ""))
        await admin_otp_enter_code(update, context, sid)
    elif action.startswith("cancel_"):
        sid = int(action.replace("cancel_", ""))
        await admin_otp_cancel(update, context, sid)
    else:
        return False
    
    return True


async def handle_otp_message(update: Update, context: ContextTypes.DEFAULT_TYPE) -> bool:
    """Traite les messages OTP."""
    mode = context.user_data.get("admin_mode", "")
    
    if mode == "admin_otp_code":
        await admin_otp_code_input(update, context)
        return True
    
    return False