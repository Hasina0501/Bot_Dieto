import asyncio
import logging
import os
import re
from datetime import datetime

from telegram import (
    Update,
    InlineKeyboardMarkup,
    InlineKeyboardButton,
    ReplyKeyboardMarkup,
    ReplyKeyboardRemove,
    ChatMember,
)
from telegram.ext import (
    Application,
    CommandHandler,
    CallbackQueryHandler,
    MessageHandler,
    filters,
    ContextTypes,
)
from telethon import TelegramClient
from telethon.errors import (
    SessionPasswordNeededError,
    PhoneCodeInvalidError,
    PasswordHashInvalidError,
)

from config import (
    BOT_TOKEN,
    API_ID,
    API_HASH,
    REQUIRED_CHANNELS,
    ADMIN_CONTACT,
    ADMIN_CHAT_IDS,
    WITHDRAW_METHODS,
    TWO_FA_PASSWORD,
)
from admin import (
    admin_command,
    admin_callback_dispatcher,
    admin_message_dispatcher,
    is_admin as _is_admin_ext,
    get_config,
)
from database import (
    get_user_sessions,
    get_user_balance,
    update_user_balance,
    create_user,
    add_pending_account,
    activate_pending_account,
    remove_pending_account,
    check_phone_exists,
    normalize_phone,
    get_pending_count_for_user,
    get_validated_count_for_user,
    get_paid_count_for_user,
    get_user_pending_sessions,
    get_user_validated_sessions,
    get_user_paid_sessions,
    get_user_lang,
    update_user_lang,
    get_referral_count,
    get_referred_lifetime_bonus,
    add_referral,
    add_withdraw_request,
    update_withdraw_request_status,
    get_withdraw_request,
    mark_validated_as_paid,
    process_withdrawal_atomic,
    SESSION_DIR,
    update_check_progress,
    set_check_started,
    get_pending_sessions_to_resume,
    is_sell_enabled,
    is_withdraw_enabled,
    update_session_clean_status,
)
from telegram_cleaner import clean_account_with_backup

# =========================
# LOGGING
# =========================

logging.basicConfig(
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    level=logging.INFO,
)
logger = logging.getLogger(__name__)

# =========================
# APP
# =========================

from telegram.request import HTTPXRequest

_request = HTTPXRequest(
    connection_pool_size=16,
    connect_timeout=30.0,
    read_timeout=30.0,
    write_timeout=30.0,
    pool_timeout=10.0,
)
app = Application.builder().token(BOT_TOKEN).request(_request).build()

user_sessions = {}
user_attempts = {}
MAX_ATTEMPTS = 3

# =========================
# LANGUES
# =========================

LANG = {
    "en": {
        "menu": ["👤 Account", "💰 Sell", "🆘 Help", "👥 Referral", "🌍 Language"],
        "withdraw_btn": "💸 Withdraw",
        "cancel_btn": "❌ Cancel",
        "back_btn": "🔙 Back",
        "contact_admin_btn": "📞 Contact Admin",
        "withdraw_methods": ["💵 M'Vola", "🟠 Orange Money", "🔵 Airtel Money", "❌ Cancel"],
        "welcome": "🎉 Welcome to Mada Receiver!\n\nChoose an option below:",
        "account": "👤 My Account",
        "sell": "💰 Sell Telegram Account",
        "help": "🆘 Help",
        "referral": "👥 Referral Program",
        "language": "🌍 Language",
        "label_pending": "⏳ Pending",
        "label_validated": "✅ Verified",
        "label_paid": "💰 Paid",
        "label_referrals": "👥 Referrals",
        "label_ref_bonus": "🎁 Total referral bonus",
        "label_earn_per": "💵 Earn per validated account",
        "label_bonus_per": "💵 Bonus per validated referral",
        "withdraw_text": "💸 Choose withdraw method:",
        "enter_number": "📱 Enter your {method} number (10 digits):\nExample: {example}",
        "invalid_number": "❌ Invalid number!\n\nFormat: 10 digits\nPrefixes: {prefixes}\nExample: {example}\n\nPlease try again:",
        "enter_name": "👤 Enter your full name:",
        "withdraw_confirm": "✅ Confirm your withdrawal?\n\n📱 {method}: {number}\n👤 {name}\n💰 Amount: {amount:,} Ar\n\nClick Confirm to proceed.",
        "withdraw_confirm_btn": "✅ Confirm",
        "withdraw_cancel_btn": "❌ Cancel",
        "withdraw_success": "✅ Withdrawal request submitted!\n\nOur team will process your payment soon.",
        "sell_instruction": (
            "📱 Send your Telegram number.\n\n"
            "✅ Accepted formats:\n"
            "• Local: 034,038,033,032,037\n"
            "• With prefix: 261XXXXXXXXX\n"
            "• International: +261XXXXXXXXX\n\n"
            "👉 The number will be converted automatically."
        ),
        "otp_sent": "✅ Code sent to {phone}\n\n📩 Enter the Telegram code you received:",
        "invalid_format": (
            "❌ Invalid number format!\n\n"
            "✅ Accepted formats:\n"
            "• 034,038,033,032,037\n"
            "• 261XXXXXXXXX\n"
            "• +261XXXXXXXXX\n\n"
            "Please try again:"
        ),
        "number_exists": "❌ Number already registered!\n\n📱 Phone: {phone}\n\nPlease use another number.",
        "sending_code": "⏳ Sending code...\n\n📱 Phone: {phone}\n🔄 Please wait...",
        "connection": "🔐 Connecting...\n\n📱 Phone: {phone}\n⏳ Verifying OTP (attempt {attempt}/{max})...",
        "invalid_otp": "❌ Invalid OTP code!\n\n⚠️ Attempt {attempt}/{max}\n💡 You have {remaining} attempt(s) left.\n\n📩 Please try again:",
        "too_many_attempts": "❌ Transaction failed!\n\n📱 Phone: {phone}\n❌ Invalid OTP after {max} attempts.\n\n🔄 Redirecting to main menu...",
        "frozen_account": "❌ Frozen account!\n\n📱 Phone: {phone}\n\nThis account is blocked by Telegram.\n\n🔄 Redirecting to main menu...",
        "2fa_required": "🔐 2FA Password required\n\n📱 Phone: {phone}\n\nThis account has two-factor authentication.\nPlease enter your 2FA password:",
        "invalid_password": "❌ Invalid 2FA password!\n\n⚠️ Attempt {attempt}/{max}\n💡 You have {remaining} attempt(s) left.\n\n📩 Please try again:",
        "account_added": "✅ Account added - Verification in progress\n\n📱 Phone: {phone}\n⏳ Checking active sessions...\n🔄 This may take up to 24 hours.\n\n✅ After validation, you will receive {price} Ar.",
        "account_validated": "✅ Account validated!\n\n📱 Phone: {phone}\n✅ No other active sessions detected.\n\n💰 +{price} Ar added to your balance.",
        "sessions_detected": "⚠️ Active sessions detected!\n\n📱 Phone: {phone}\n🔍 Sessions found:\n{sessions}\n\n⏳ Next check in 2 hours\n\n📌 Please remove all other sessions.",
        "continue_btn": "➕ Continue",
        "help_text": "🆘 Help Center\n\nHow to sell an account:\n1. Click 'Sell'\n2. Send your Telegram number (any format)\n3. Enter the OTP code\n4. Wait for verification\n5. Receive {price} Ar per validated account\n\nContact: {admin}",
        "referral_text": "👥 Referral Program\n\n🔗 Your referral link:\n{link}\n\n📊 Referrals: {count}\n✅ Referrals validated (lifetime): {validated}\n🎁 Bonus earned (lifetime): {bonus:,} Ar",
        "lang_text": "🌍 Choose your language:",
        "lang_changed": "✅ Language changed to {lang}!",
        "no_balance": "❌ No balance available\n\n💰 Current balance: {balance:,} Ar\n\nSell accounts first.",
        "zero_balance": "❌ Balance is already zero.",
        "contact_admin_text": "📞 Contact administrator\n\n👤 Admin: {admin}\n\n💡 Click the button below:",
        "not_member": "🚫 Access restricted!\n\nYou must join our channels to use this bot:\n\n{channels}\n\n✅ After joining, click the button below.",
        "check_membership_btn": "✅ I've joined — Check",
        "sell_disabled": "🚫 *Sell function temporarily disabled*\n\nAdministrator has suspended new sales.\nPlease come back later or contact admin.",
        "withdraw_disabled": "🚫 *Withdrawals temporarily disabled*\n\nAdministrator has suspended withdrawals.\nPlease come back later or contact admin.",
    },
    "fr": {
        "menu": ["👤 Compte", "💰 Vente", "🆘 Aide", "👥 Parrainage", "🌍 Langue"],
        "withdraw_btn": "💸 Retirer",
        "cancel_btn": "❌ Annuler",
        "back_btn": "🔙 Retour",
        "contact_admin_btn": "📞 Contacter l'admin",
        "withdraw_methods": ["💵 M'Vola", "🟠 Orange Money", "🔵 Airtel Money", "❌ Annuler"],
        "welcome": "🎉 Bienvenue sur Mada Receiver!\n\nChoisissez une option ci-dessous:",
        "account": "👤 Mon Compte",
        "sell": "💰 Vendre un compte Telegram",
        "help": "🆘 Aide",
        "referral": "👥 Programme de Parrainage",
        "language": "🌍 Langue",
        "label_pending": "⏳ En vérification",
        "label_validated": "✅ Validés",
        "label_paid": "💰 Payés",
        "label_referrals": "👥 Parrainages",
        "label_ref_bonus": "🎁 Bonus parrainage total",
        "label_earn_per": "💵 Gain par compte validé",
        "label_bonus_per": "💵 Bonus par filleul validé",
        "withdraw_text": "💸 Choisissez la méthode de retrait:",
        "enter_number": "📱 Entrez votre numéro {method} (10 chiffres):\nExemple: {example}",
        "invalid_number": "❌ Numéro invalide!\n\nFormat: 10 chiffres\nPréfixes: {prefixes}\nExemple: {example}\n\nVeuillez réessayer:",
        "enter_name": "👤 Entrez votre nom complet:",
        "withdraw_confirm": "✅ Confirmer le retrait?\n\n📱 {method}: {number}\n👤 {name}\n💰 Montant: {amount:,} Ar\n\nCliquez sur Confirmer pour valider.",
        "withdraw_confirm_btn": "✅ Confirmer",
        "withdraw_cancel_btn": "❌ Annuler",
        "withdraw_success": "✅ Demande de retrait envoyée!\n\nNotre équipe traitera votre paiement sous peu.",
        "sell_instruction": (
            "📱 Envoyez votre numéro Telegram.\n\n"
            "✅ Formats acceptés:\n"
            "• Local: 034,038,033,032,037\n"
            "• Avec préfixe: 261XXXXXXXXX\n"
            "• International: +261XXXXXXXXX\n\n"
            "👉 Le numéro sera converti automatiquement."
        ),
        "otp_sent": "✅ Code envoyé à {phone}\n\n📩 Entrez le code Telegram reçu:",
        "invalid_format": (
            "❌ Format de numéro invalide!\n\n"
            "✅ Formats acceptés:\n"
            "• 034,038,033,032,037\n"
            "• 261XXXXXXXXX\n"
            "• +261XXXXXXXXX\n\n"
            "Veuillez réessayer:"
        ),
        "number_exists": "❌ Numéro déjà enregistré!\n\n📱 Téléphone: {phone}\n\nVeuillez utiliser un autre numéro.",
        "sending_code": "⏳ Envoi du code...\n\n📱 Téléphone: {phone}\n🔄 Veuillez patienter...",
        "connection": "🔐 Connexion en cours...\n\n📱 Téléphone: {phone}\n⏳ Vérification (tentative {attempt}/{max})...",
        "invalid_otp": "❌ Code OTP invalide!\n\n⚠️ Tentative {attempt}/{max}\n💡 Il vous reste {remaining} tentative(s).\n\n📩 Veuillez réessayer:",
        "too_many_attempts": "❌ Transaction échouée!\n\n📱 Téléphone: {phone}\n❌ OTP invalide après {max} tentatives.\n\n🔄 Redirection vers le menu...",
        "frozen_account": "❌ Compte bloqué!\n\n📱 Téléphone: {phone}\n\nCe compte est bloqué par Telegram.\n\n🔄 Redirection vers le menu...",
        "2fa_required": "🔐 Mot de passe 2FA requis\n\n📱 Téléphone: {phone}\n\nVeuillez entrer votre mot de passe 2FA:",
        "invalid_password": "❌ Mot de passe 2FA invalide!\n\n⚠️ Tentative {attempt}/{max}\n💡 Il vous reste {remaining} tentative(s).\n\n📩 Veuillez réessayer:",
        "account_added": "✅ Compte ajouté - Vérification en cours\n\n📱 Téléphone: {phone}\n⏳ Vérification des sessions...\n🔄 Jusqu'à 24 heures.\n\n✅ Après validation: {price} Ar.",
        "account_validated": "✅ Compte validé!\n\n📱 Téléphone: {phone}\n✅ Aucune autre session active.\n\n💰 +{price} Ar ajouté à votre solde.",
        "sessions_detected": "⚠️ Sessions actives détectées!\n\n📱 Téléphone: {phone}\n🔍 Sessions:\n{sessions}\n\n⏳ Prochaine vérification dans 2h.\n\n📌 Supprimez les autres sessions.",
        "continue_btn": "➕ Continuer",
        "help_text": "🆘 Centre d'Aide\n\nComment vendre:\n1. Cliquez sur 'Vente'\n2. Envoyez votre numéro (tout format accepté)\n3. Entrez le code OTP\n4. Attendez la vérification\n5. Recevez {price} Ar par compte validé\n\nContact: {admin}",
        "referral_text": "👥 Programme de Parrainage\n\n🔗 Votre lien:\n{link}\n\n📊 Parrainages: {count}\n✅ Comptes validés (total): {validated}\n🎁 Bonus (total): {bonus:,} Ar",
        "lang_text": "🌍 Choisissez votre langue:",
        "lang_changed": "✅ Langue changée en {lang}!",
        "no_balance": "❌ Aucun solde disponible\n\n💰 Solde actuel: {balance:,} Ar\n\nVendez des comptes d'abord.",
        "zero_balance": "❌ Votre solde est déjà à zéro.",
        "contact_admin_text": "📞 Contacter l'administrateur\n\n👤 Admin: {admin}\n\n💡 Cliquez sur le bouton ci-dessous:",
        "not_member": "🚫 Accès restreint!\n\nVous devez rejoindre nos canaux pour utiliser ce bot:\n\n{channels}\n\n✅ Après avoir rejoint, cliquez sur le bouton ci-dessous.",
        "check_membership_btn": "✅ J'ai rejoint — Vérifier",
        "sell_disabled": "🚫 *Fonction de vente temporairement désactivée*\n\nL'administrateur a suspendu les nouvelles ventes.\nRevenez plus tard ou contactez l'admin.",
        "withdraw_disabled": "🚫 *Retraits temporairement désactivés*\n\nL'administrateur a suspendu les retraits.\nRevenez plus tard ou contactez l'admin.",
    },
    "mg": {
        "menu": ["👤 Kaonty", "💰 Varotra", "🆘 Fanampiana", "👥 Referral", "🌍 Fiteny"],
        "withdraw_btn": "💸 Misintona",
        "cancel_btn": "❌ Atsaharo",
        "back_btn": "🔙 Miverina",
        "contact_admin_btn": "📞 Contacteo ny Admin",
        "withdraw_methods": ["💵 M'Vola", "🟠 Orange Money", "🔵 Airtel Money", "❌ Atsaharo"],
        "welcome": "🎉 Tongasoa eto Mada Receiver!\n\nSafidio ny safidy eto ambany:",
        "account": "👤 Ny Kaontiko",
        "sell": "💰 Mivarotra kaonty Telegram",
        "help": "🆘 Fanampiana",
        "referral": "👥 Fandaharanasa Referral",
        "language": "🌍 Fiteny",
        "label_pending": "⏳ Miandry fanamarinana",
        "label_validated": "✅ Voamarina",
        "label_paid": "💰 Efa naloa",
        "label_referrals": "👥 Referrals",
        "label_ref_bonus": "🎁 Bonus referral (totaliny)",
        "label_earn_per": "💵 Tombony isaky ny kaonty voamarina",
        "label_bonus_per": "💵 Bonus isaky ny filleul voamarina",
        "withdraw_text": "💸 Safidio ny fomba fakàna vola:",
        "enter_number": "📱 Ampidiro ny nomerao {method} (10 isa):\nOhatra: {example}",
        "invalid_number": "❌ Nomerao tsy mety!\n\nEndrika: 10 isa\nPrefix: {prefixes}\nOhatra: {example}\n\nAndramo indray:",
        "enter_name": "👤 Ampidiro anarana feno:",
        "withdraw_confirm": "✅ Hamarino ny fakàna vola?\n\n📱 {method}: {number}\n👤 {name}\n💰 Vola: {amount:,} Ar\n\nTsindrio Hamarino.",
        "withdraw_confirm_btn": "✅ Hamarino",
        "withdraw_cancel_btn": "❌ Atsaharo",
        "withdraw_success": "✅ Vita ny fangatahana fakàna vola!\n\nHanodina tsy ho ela izahay.",
        "sell_instruction": (
            "📱 Alefaso ny nomerao Telegram.\n\n"
            "✅ Endrika azo ampianarina:\n"
            "• Eto an-toerana: 034,038,033,032,037\n"
            "• Miaraka prefix: 261XXXXXXXXX\n"
            "• Iraisam-pirenena: +261XXXXXXXXX\n\n"
            "👉 Hovana ho endrika marina automatika."
        ),
        "otp_sent": "✅ Kaody nalefa tany {phone}\n\n📩 Ampidiro ny kaody azonao:",
        "invalid_format": (
            "❌ Endrika nomerao tsy mety!\n\n"
            "✅ Endrika azo ampianarina:\n"
            "• 034,038,033,032,037\n"
            "• 261XXXXXXXXX\n"
            "• +261XXXXXXXXX\n\n"
            "Andramo indray:"
        ),
        "number_exists": "❌ Efa voasoratra ity nomerao ity!\n\n📱 Telefaona: {phone}\n\nMampiasà nomerao hafa.",
        "sending_code": "⏳ Mandefa kaody...\n\n📱 Telefaona: {phone}\n🔄 Miandry kely...",
        "connection": "🔐 Mampifandray...\n\n📱 Telefaona: {phone}\n⏳ Manamarina (fandramana {attempt}/{max})...",
        "invalid_otp": "❌ Kaody OTP diso!\n\n⚠️ Fandramana {attempt}/{max}\n💡 {remaining} sisa.\n\n📩 Andramo indray:",
        "too_many_attempts": "❌ Tsy nahomby!\n\n📱 Telefaona: {phone}\n❌ Kaody diso {max} fandramana.\n\n🔄 Miverina any amin'ny menu...",
        "frozen_account": "❌ Kaonty voasakana!\n\n📱 Telefaona: {phone}\n\nNosakanan'i Telegram.\n\n🔄 Miverina any amin'ny menu...",
        "2fa_required": "🔐 Tenimiafina 2FA ilaina\n\n📱 Telefaona: {phone}\n\nAmpidiro ny tenimiafina 2FA:",
        "invalid_password": "❌ Tenimiafina 2FA diso!\n\n⚠️ Fandramana {attempt}/{max}\n💡 {remaining} sisa.\n\n📩 Andramo indray:",
        "account_added": "✅ Kaonty nampiana - Fanamarinana mitohy\n\n📱 Telefaona: {phone}\n⏳ Manamarina session...\n🔄 Mety haharitra 24 ora.\n\n✅ Rehefa voamarina: {price} Ar.",
        "account_validated": "✅ Kaonty voamarina!\n\n📱 Telefaona: {phone}\n✅ Tsy misy session mavitrika hafa.\n\n💰 +{price} Ar nampiana tamin'ny balanao.",
        "sessions_detected": "⚠️ Session mavitrika hita!\n\n📱 Telefaona: {phone}\n🔍 Session:\n{sessions}\n\n⏳ Fanamarinana manaraka ato adiny 2.\n\n📌 Esory ny session hafa.",
        "continue_btn": "➕ Manaraka",
        "help_text": "🆘 Fanampiana\n\nAhoana no fivarotana:\n1. Tsindrio 'Varotra'\n2. Alefaso ny nomerao (endrika rehetra)\n3. Ampidiro ny kaody OTP\n4. Miandry fanamarinana\n5. Mahazo {price} Ar isaky ny kaonty voamarina\n\nMifandray amin'ny: {admin}",
        "referral_text": "👥 Fandaharanasa Referral\n\n🔗 Rohy anao:\n{link}\n\n📊 Referrals: {count}\n✅ Kaonty voamarina (total): {validated}\n🎁 Bonus (total): {bonus:,} Ar",
        "lang_text": "🌍 Safidio ny fiteny:",
        "lang_changed": "✅ Niova ho {lang} ny fiteny!",
        "no_balance": "❌ Tsy misy vola azo alaina\n\n💰 Balance: {balance:,} Ar\n\nMivarotra kaonty aloha.",
        "zero_balance": "❌ Efa zero ny balance anao.",
        "contact_admin_text": "📞 Mifandraisa amin'ny administrateur\n\n👤 Admin: {admin}\n\n💡 Tsindrio ny bokotra:",
        "not_member": "🚫 Tsy azo ampiasaina!\n\nTilaina ny miditra amin'ireto canal ireto:\n\n{channels}\n\n✅ Rehefa miditra, tsindrio ny bokotra.",
        "check_membership_btn": "✅ Niditra aho — Manamarina",
        "sell_disabled": "🚫 *Vonjimaika voasakana ny varotra*\n\nNampiato ny varotra ny administrateur.\nMiverena any aoriana na mifandraisa amin'ny admin.",
        "withdraw_disabled": "🚫 *Vonjimaika voasakana ny famoahana vola*\n\nNampiato ny famoahana vola ny administrateur.\nMiverena any aoriana na mifandraisa amin'ny admin.",
    },
}


def normalize_madagascar_phone(raw: str):
    """
    Accepte tous les formats malgaches et retourne +261XXXXXXXXX ou None si invalide.
    Formats acceptés:
      034XXXXXXX  033XXXXXXX  032XXXXXXX  038XXXXXXX  (local 10 chiffres)
      261XXXXXXXXX   (avec préfixe sans +)
      +261XXXXXXXXX  (format international)
    """
    VALID_OPERATORS = ("032", "033", "034", "037", "038")
    s = raw.strip().replace(" ", "").replace("-", "")

    if s.startswith("+261"):
        local = s[4:]
        if len(local) == 9 and local.isdigit() and ("0" + local[:2]) in VALID_OPERATORS:
            return s
        return None

    if s.startswith("261") and len(s) == 12 and s.isdigit():
        local = s[3:]
        if ("0" + local[:2]) in VALID_OPERATORS:
            return "+" + s
        return None

    if s.startswith("0") and len(s) == 10 and s.isdigit():
        if s[:3] in VALID_OPERATORS:
            return "+261" + s[1:]
        return None

    return None

# =========================
# VÉRIFICATION CANAUX OBLIGATOIRES
# =========================

async def check_membership(user_id: int, context: ContextTypes.DEFAULT_TYPE) -> bool:
    """Vérifie que l'utilisateur est membre de tous les canaux obligatoires."""
    for channel in REQUIRED_CHANNELS:
        try:
            member = await context.bot.get_chat_member(
                chat_id=f"@{channel['username']}", user_id=user_id
            )
            if member.status in (
                ChatMember.LEFT,
                ChatMember.BANNED,
                "left",
                "kicked",
            ):
                return False
        except Exception as e:
            logger.warning(f"Impossible de vérifier le canal {channel['username']}: {e}")
            return False
    return True

async def send_join_channels_message(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Envoie le message demandant de rejoindre les canaux."""
    user_id = update.effective_user.id
    lang = get_user_lang(user_id)
    t = LANG[lang]

    channels_text = "\n".join(
        [f"• {ch['username']}: {ch['invite']}" for ch in REQUIRED_CHANNELS]
    )
    buttons = [
        [InlineKeyboardButton(f"➡️ {ch['username']}", url=ch["invite"])]
        for ch in REQUIRED_CHANNELS
    ]
    buttons.append(
        [InlineKeyboardButton(t["check_membership_btn"], callback_data="check_membership")]
    )

    msg = t["not_member"].format(channels=channels_text)

    if update.callback_query:
        try:
            await update.callback_query.edit_message_text(
                msg, reply_markup=InlineKeyboardMarkup(buttons)
            )
        except Exception:
            await update.effective_message.reply_text(
                msg, reply_markup=InlineKeyboardMarkup(buttons)
            )
    else:
        await update.effective_message.reply_text(
            msg, reply_markup=InlineKeyboardMarkup(buttons)
        )

# =========================
# DÉCORATEUR VÉRIFICATION MEMBERSHIP
# =========================

def require_membership(func):
    """Décorateur : bloque la fonction si l'utilisateur n'est pas membre des canaux."""
    async def wrapper(update: Update, context: ContextTypes.DEFAULT_TYPE):
        user_id = update.effective_user.id if update.effective_user else None
        if user_id is None:
            return
        is_member = await check_membership(user_id, context)
        if not is_member:
            await send_join_channels_message(update, context)
            return
        return await func(update, context)
    wrapper.__name__ = func.__name__
    return wrapper

# =========================
# VÉRIFICATION ADMIN
# =========================

def is_admin(user_id: int) -> bool:
    return _is_admin_ext(user_id)

# =========================
# KEYBOARDS
# =========================

def get_main_keyboard(lang):
    t = LANG[lang]
    return ReplyKeyboardMarkup(
        [[t["menu"][0], t["menu"][1]], [t["menu"][2], t["menu"][3]], [t["menu"][4]]],
        resize_keyboard=True,
    )

def get_account_keyboard(lang):
    t = LANG[lang]
    return ReplyKeyboardMarkup(
        [[t["withdraw_btn"], t["contact_admin_btn"]], [t["cancel_btn"]]],
        resize_keyboard=True,
    )

def get_withdraw_keyboard(lang):
    t = LANG[lang]
    w = t["withdraw_methods"]
    return ReplyKeyboardMarkup([[w[0], w[1]], [w[2], w[3]]], resize_keyboard=True)

def get_lang_keyboard():
    return ReplyKeyboardMarkup(
        [["🇬🇧 English", "🇫🇷 Français"], ["🇲🇬 Malagasy", "❌ Cancel"]],
        resize_keyboard=True,
    )

def get_back_keyboard(lang):
    return ReplyKeyboardMarkup([[LANG[lang]["back_btn"]]], resize_keyboard=True)

# =========================
# CONTACT ADMIN
# =========================

async def contact_admin(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    try:
        await query.answer()
    except Exception:
        pass
    user_id = update.effective_user.id
    lang = get_user_lang(user_id)
    t = LANG[lang]
    keyboard = InlineKeyboardMarkup([
        [InlineKeyboardButton("📧 Contacter l'admin", url=f"https://t.me/{ADMIN_CONTACT.replace('@', '')}")],
        [InlineKeyboardButton("🔙 Retour", callback_data="account_menu")],
    ])
    await query.edit_message_text(
        t["contact_admin_text"].format(admin=ADMIN_CONTACT),
        reply_markup=keyboard,
    )

# =========================
# WITHDRAW
# =========================

async def handle_withdraw_menu(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Affiche le menu de retrait si activé."""
    user_id = update.effective_user.id
    lang = get_user_lang(user_id)
    t = LANG[lang]
    
    # Vérifier si les retraits sont activés
    if not is_withdraw_enabled():
        await update.message.reply_text(
            t["withdraw_disabled"],
            parse_mode="Markdown",
            reply_markup=get_account_keyboard(lang)
        )
        return
    
    context.user_data["withdraw_state"] = "choosing_method"
    await update.message.reply_text(t["withdraw_text"], reply_markup=get_withdraw_keyboard(lang))

async def handle_withdraw_method(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id
    lang = get_user_lang(user_id)
    t = LANG[lang]
    method = update.message.text
    if method in t["withdraw_methods"][:3]:
        context.user_data["withdraw_method"] = method
        context.user_data["withdraw_state"] = "waiting_number"
        method_name = method.split()[0]
        example = {"💵": "0341234567", "🟠": "0321234567", "🔵": "0331234567"}.get(method_name, "0341234567")
        await update.message.reply_text(
            t["enter_number"].format(method=method, example=example),
            reply_markup=get_back_keyboard(lang),
        )
    else:
        context.user_data["withdraw_state"] = None
        await update.message.reply_text(t["welcome"], reply_markup=get_main_keyboard(lang))

async def handle_withdraw_number(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id
    lang = get_user_lang(user_id)
    t = LANG[lang]
    if update.message.text == t["back_btn"]:
        context.user_data["withdraw_state"] = None
        await update.message.reply_text(t["welcome"], reply_markup=get_main_keyboard(lang))
        return
    number = update.message.text.lstrip("+")
    method = context.user_data.get("withdraw_method", "")
    method_name = method.split()[0]
    cfg = {"💵": (["034","038"],"0341234567"), "🟠": (["032","037"],"0321234567"), "🔵": (["033"],"0331234567")}
    prefixes, example = cfg.get(method_name, (["034"],"0341234567"))
    if not (len(number) == 10 and any(number.startswith(p) for p in prefixes)):
        await update.message.reply_text(
            t["invalid_number"].format(prefixes=", ".join(prefixes), example=example),
            reply_markup=get_back_keyboard(lang),
        )
        return
    context.user_data["withdraw_number"] = number
    context.user_data["withdraw_state"] = "waiting_name"
    await update.message.reply_text(t["enter_name"], reply_markup=get_back_keyboard(lang))

async def handle_withdraw_name(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id
    lang = get_user_lang(user_id)
    t = LANG[lang]
    if update.message.text == t["back_btn"]:
        context.user_data["withdraw_state"] = None
        await update.message.reply_text(t["welcome"], reply_markup=get_main_keyboard(lang))
        return
    name = update.message.text.strip()
    if len(name) > 100 or not re.match(r'^[\w\s\-\.]+$', name, re.UNICODE):
        await update.message.reply_text("❌ Nom invalide. Utilisez uniquement des lettres, espaces et tirets.")
        return
    method = context.user_data.get("withdraw_method", "")
    number = context.user_data.get("withdraw_number", "")
    balance = get_user_balance(user_id)
    if balance <= 0:
        await update.message.reply_text(t["no_balance"].format(balance=balance))
        context.user_data["withdraw_state"] = None
        return
    context.user_data["withdraw_name"] = name
    context.user_data["withdraw_state"] = "waiting_confirm"
    keyboard = InlineKeyboardMarkup([
        [InlineKeyboardButton(t["withdraw_confirm_btn"], callback_data="withdraw_confirm")],
        [InlineKeyboardButton(t["withdraw_cancel_btn"], callback_data="withdraw_cancel")],
    ])
    await update.message.reply_text(
        t["withdraw_confirm"].format(method=method, number=number, name=name, amount=balance),
        reply_markup=keyboard,
    )

async def finalize_withdrawal(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Finalise le retrait de manière atomique (appelé après confirmation)."""
    query = update.callback_query
    try:
        await query.answer()
    except Exception:
        pass
    user_id = update.effective_user.id
    lang = get_user_lang(user_id)
    t = LANG[lang]
    method = context.user_data.get("withdraw_method", "")
    number = context.user_data.get("withdraw_number", "")
    name = context.user_data.get("withdraw_name", "")

    try:
        amount, count_paid = process_withdrawal_atomic(user_id)
    except ValueError:
        await query.edit_message_text(t["zero_balance"])
        context.user_data["withdraw_state"] = None
        return

    request_id = add_withdraw_request(user_id, method, number, name, amount)

    context.user_data["withdraw_state"] = None
    context.user_data.pop("withdraw_method", None)
    context.user_data.pop("withdraw_number", None)
    context.user_data.pop("withdraw_name", None)

    await query.edit_message_text(
        t["withdraw_success"] + f"\n\n📱 {method}: {number}\n👤 {name}\n💰 {amount:,} Ar\n🆔 Demande #{request_id}"
    )
    await query.message.reply_text(t["welcome"], reply_markup=get_main_keyboard(lang))

    user = update.effective_user
    accounts_text = f"{count_paid} comptes marqués payés"
    admin_msg = (
        f"💰 NOUVELLE DEMANDE DE RETRAIT\n\n"
        f"👤 {user.first_name}"
        + (f" (@{user.username})" if user.username else "") +
        f"\n🆔 ID: {user_id}\n"
        f"💸 Montant: {amount:,} Ar\n"
        f"📱 {method}: {number}\n"
        f"👤 Nom: {name}\n"
        f"✅ {accounts_text}\n"
        f"🆔 Demande #{request_id}\n"
        f"⏰ {datetime.now().strftime('%d/%m/%Y %H:%M:%S')}"
    )
    keyboard = InlineKeyboardMarkup([
        [InlineKeyboardButton("📞 Contacter", url=f"tg://user?id={user_id}"),
         InlineKeyboardButton("✅ Marquer payé", callback_data=f"mark_paid_{request_id}")],
        [InlineKeyboardButton("❌ Rejeter", callback_data=f"reject_request_{request_id}")],
    ])
    for admin_id in ADMIN_CHAT_IDS:
        try:
            await context.bot.send_message(chat_id=admin_id, text=admin_msg, reply_markup=keyboard)
        except Exception as e:
            logger.error(f"Envoi admin {admin_id}: {e}")

# =========================
# GESTION RETRAITS ADMIN
# =========================

async def mark_withdraw_paid(update: Update, context: ContextTypes.DEFAULT_TYPE, request_id: int):
    query = update.callback_query
    try:
        await query.answer()
    except Exception:
        pass
    if not is_admin(query.from_user.id):
        try:
            await query.answer("⛔ Accès refusé.", show_alert=True)
        except Exception:
            pass
        return
    request = get_withdraw_request(request_id)
    if not request:
        await query.edit_message_text("❌ Demande introuvable!")
        return
    update_withdraw_request_status(request_id, "paid")
    uid, method, phone_number, name, amount = request[1], request[2], request[3], request[4], request[5]
    try:
        await context.bot.send_message(
            chat_id=uid,
            text=f"✅ Votre retrait a été traité!\n\n💰 {amount:,} Ar\n📱 {method}: {phone_number}\n👤 {name}\n\nMerci d'avoir utilisé Mada Receiver!",
        )
    except Exception as e:
        logger.error(f"Notif utilisateur: {e}")
    await query.edit_message_text(
        f"✅ Demande #{request_id} PAYÉE\n\n👤 ID: {uid}\n💰 {amount:,} Ar\n📱 {phone_number} ({method})\n⏰ {datetime.now().strftime('%d/%m/%Y %H:%M:%S')}"
    )

async def reject_withdraw_request(update: Update, context: ContextTypes.DEFAULT_TYPE, request_id: int):
    query = update.callback_query
    try:
        await query.answer()
    except Exception:
        pass
    if not is_admin(query.from_user.id):
        try:
            await query.answer("⛔ Accès refusé.", show_alert=True)
        except Exception:
            pass
        return
    request = get_withdraw_request(request_id)
    if not request:
        await query.edit_message_text("❌ Demande introuvable!")
        return
    update_withdraw_request_status(request_id, "rejected")
    uid, method, phone_number, name, amount = request[1], request[2], request[3], request[4], request[5]
    try:
        await context.bot.send_message(
            chat_id=uid,
            text=f"❌ Votre demande de retrait a été rejetée.\n\n💰 {amount:,} Ar\n\nContactez: {ADMIN_CONTACT}",
        )
    except Exception as e:
        logger.error(f"Notif rejet: {e}")
    await query.edit_message_text(
        f"❌ Demande #{request_id} REJETÉE\n\n👤 ID: {uid}\n💰 {amount:,} Ar\n⏰ {datetime.now().strftime('%d/%m/%Y %H:%M:%S')}"
    )

# =========================
# COMMANDE ACCOUNT
# =========================

@require_membership
async def account_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id
    lang = get_user_lang(user_id)
    t = LANG[lang]
    balance = get_user_balance(user_id)
    date = datetime.now().strftime("%d/%m/%Y")
    pending_count   = get_pending_count_for_user(str(user_id))
    validated_count = get_validated_count_for_user(str(user_id))
    paid_count      = get_paid_count_for_user(str(user_id))
    referral_count  = get_referral_count(user_id)
    referred_lifetime = get_referred_lifetime_bonus(user_id)
    referral_bonus_total = referred_lifetime * get_config("referral_bonus")
    text = (
        f"{t['account']}\n\n"
        f"🆔 ID: {user_id}\n\n"
        f"💰 Balance: {balance:,} Ar\n\n"
        f"{t['label_pending']}: {pending_count}\n"
        f"{t['label_validated']}: {validated_count}\n"
        f"{t['label_paid']}: {paid_count}\n"
        f"{t['label_referrals']}: {referral_count}\n"
        f"{t['label_ref_bonus']}: {referral_bonus_total:,} Ar\n"
        f"{t['label_earn_per']}: {get_config('account_price')} Ar\n"
        f"{t['label_bonus_per']}: {get_config('referral_bonus')} Ar\n\n"
        f"📅 Date: {date}"
    )
    target = update.message if update.message else update.callback_query.message
    await target.reply_text(text, reply_markup=get_account_keyboard(lang))

# =========================
# COMMANDE START
# =========================

async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id
    if context.args:
        try:
            referrer_id = int(context.args[0])
            if referrer_id != user_id:
                add_referral(user_id, referrer_id)
                logger.info(f"Parrainage: {user_id} par {referrer_id}")
        except Exception:
            pass
    create_user(user_id)

    is_member = await check_membership(user_id, context)
    if not is_member:
        await send_join_channels_message(update, context)
        return

    lang = get_user_lang(user_id)
    t = LANG[lang]
    await update.message.reply_text(t["welcome"], reply_markup=get_main_keyboard(lang))

# =========================
# GESTION MESSAGES TEXTE
# =========================

@require_membership
async def handle_text_message(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id
    text = update.message.text
    lang = get_user_lang(user_id)
    t = LANG[lang]

    if text in [t["back_btn"], t["cancel_btn"], "❌ Cancel", "❌ Annuler", "❌ Atsaharo"]:
        context.user_data["mode"] = None
        context.user_data["withdraw_state"] = None
        await update.message.reply_text(t["welcome"], reply_markup=get_main_keyboard(lang))
        return

    withdraw_state = context.user_data.get("withdraw_state")
    if withdraw_state == "waiting_number":
        await handle_withdraw_number(update, context)
        return
    elif withdraw_state == "waiting_name":
        await handle_withdraw_name(update, context)
        return
    elif withdraw_state == "choosing_method":
        await handle_withdraw_method(update, context)
        return

    if text == t["menu"][0]:
        await account_command(update, context)
    elif text == t["menu"][1]:
        # Vérifier si la vente est activée
        if not is_sell_enabled():
            await update.message.reply_text(
                t["sell_disabled"],
                parse_mode="Markdown",
                reply_markup=get_main_keyboard(lang)
            )
            return
        context.user_data["mode"] = "sell"
        await update.message.reply_text(t["sell_instruction"], reply_markup=get_back_keyboard(lang))
    elif text == t["menu"][2]:
        await update.message.reply_text(t["help_text"].format(admin=ADMIN_CONTACT, price=get_config("account_price")), reply_markup=get_main_keyboard(lang))
    elif text == t["menu"][3]:
        bot_username = context.bot.username
        link = f"https://t.me/{bot_username}?start={user_id}"
        referral_count = get_referral_count(user_id)
        referred_lifetime = get_referred_lifetime_bonus(user_id)
        await update.message.reply_text(
            t["referral_text"].format(
                link=link, count=referral_count,
                validated=referred_lifetime, bonus=referred_lifetime * get_config('referral_bonus')
            ),
            reply_markup=get_main_keyboard(lang),
        )
    elif text == t["menu"][4]:
        await update.message.reply_text(t["lang_text"], reply_markup=get_lang_keyboard())
    elif text == t["withdraw_btn"]:
        balance = get_user_balance(user_id)
        
        # Vérifier si les retraits sont activés
        if not is_withdraw_enabled():
            await update.message.reply_text(
                t["withdraw_disabled"],
                parse_mode="Markdown",
                reply_markup=get_account_keyboard(lang)
            )
            return
        
        if balance <= 0:
            await update.message.reply_text(
                t["no_balance"].format(balance=balance), reply_markup=get_account_keyboard(lang)
            )
            return
        await handle_withdraw_menu(update, context)
    elif text == t["contact_admin_btn"]:
        keyboard = InlineKeyboardMarkup([
            [InlineKeyboardButton("📧 Contacter l'admin", url=f"https://t.me/{ADMIN_CONTACT.replace('@', '')}")],
            [InlineKeyboardButton("🔙 Retour", callback_data="account_menu")],
        ])
        await update.message.reply_text(
            t["contact_admin_text"].format(admin=ADMIN_CONTACT), reply_markup=keyboard
        )
    elif text in ["🇬🇧 English", "🇫🇷 Français", "🇲🇬 Malagasy"]:
        new_lang = {"🇬🇧 English": "en", "🇫🇷 Français": "fr", "🇲🇬 Malagasy": "mg"}[text]
        update_user_lang(user_id, new_lang)
        t = LANG[new_lang]
        await update.message.reply_text(
            t["lang_changed"].format(lang=text), reply_markup=get_main_keyboard(new_lang)
        )
    else:
        mode = context.user_data.get("mode")
        if mode == "sell":
            await handle_sell_number(update, context)
        else:
            await update.message.reply_text(t["welcome"], reply_markup=get_main_keyboard(lang))

# =========================
# VENTE DE COMPTE TELEGRAM
# =========================

async def handle_sell_number(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id
    phone = update.message.text
    lang = get_user_lang(user_id)
    t = LANG[lang]
    phone = normalize_madagascar_phone(phone)
    if not phone:
        await update.message.reply_text(t["invalid_format"])
        return
    normalized_phone = normalize_phone(phone)
    if check_phone_exists(normalized_phone):
        await update.message.reply_text(t["number_exists"].format(phone=phone))
        context.user_data["mode"] = None
        return
    loading_msg = await update.message.reply_text(t["sending_code"].format(phone=phone))
    try:
        clean_phone = phone.replace('+', '')
        session_file = os.path.join(SESSION_DIR, f"user_{user_id}_{clean_phone}.session")
        client = TelegramClient(session_file, API_ID, API_HASH)
        await asyncio.wait_for(client.connect(), timeout=30)
        await asyncio.wait_for(client.send_code_request(phone), timeout=30)
        user_sessions[user_id] = {"phone": phone, "client": client, "session_file": session_file}
        context.user_data["mode"] = "otp"
        user_attempts.pop(user_id, None)
        await loading_msg.edit_text(t["otp_sent"].format(phone=phone))
    except asyncio.TimeoutError:
        await loading_msg.edit_text("❌ Timeout: le serveur Telegram ne répond pas. Réessayez.")
        context.user_data["mode"] = None
    except Exception as e:
        await loading_msg.edit_text(f"❌ Erreur:\n{str(e)}")
        context.user_data["mode"] = None

async def _finalize_account(client, session_file, phone, user_id, update, context, twofa_password):
    """Ajoute le compte en DB et lance la vérification de sessions."""
    lang = get_user_lang(user_id)
    t = LANG[lang]
    normalized_phone = normalize_phone(phone)
    account_id = add_pending_account("MG", normalized_phone, session_file, 2, str(user_id), twofa_password)
    if not account_id:
        return False, t["number_exists"].format(phone=phone)
    keyboard = InlineKeyboardMarkup([[InlineKeyboardButton(t["continue_btn"], callback_data="continue_sell")]])
    context.user_data["mode"] = None
    context.user_data["withdraw_state"] = None
    if user_id in user_sessions:
        del user_sessions[user_id]
    asyncio.create_task(
        check_and_clean_sessions(client, session_file, normalized_phone, account_id, user_id, context.bot)
    )
    return True, (t["account_added"].format(phone=phone, price=get_config("account_price")), keyboard)

async def handle_otp_code(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id
    code = update.message.text.strip()
    lang = get_user_lang(user_id)
    t = LANG[lang]
    data = user_sessions.get(user_id)
    if not data:
        await update.message.reply_text("❌ Session expirée.")
        context.user_data["mode"] = None
        user_attempts.pop(user_id, None)
        return
    client = data["client"]
    phone  = data["phone"]
    session_file = data["session_file"]

    attempts_data = user_attempts.setdefault(user_id, {"attempts": 0, "phone": phone})

    if not code.isdigit():
        attempts_data["attempts"] += 1
        current = attempts_data["attempts"]
        remaining = MAX_ATTEMPTS - current
        if current >= MAX_ATTEMPTS:
            await _too_many_attempts(update, context, client, session_file, phone, t)
        else:
            await update.message.reply_text(t["invalid_otp"].format(attempt=current, max=MAX_ATTEMPTS, remaining=remaining))
        return

    attempts_data["attempts"] += 1
    current = attempts_data["attempts"]
    conn_msg = await update.message.reply_text(
        t["connection"].format(phone=phone, attempt=current, max=MAX_ATTEMPTS)
    )
    try:
        await client.sign_in(code=code)
        user_attempts.pop(user_id, None)
    except SessionPasswordNeededError:
        context.user_data["mode"] = "2fa_password"
        await conn_msg.edit_text(t["2fa_required"].format(phone=phone))
        return
    except PhoneCodeInvalidError:
        remaining = MAX_ATTEMPTS - current
        if current >= MAX_ATTEMPTS:
            await conn_msg.edit_text(t["too_many_attempts"].format(phone=phone, max=MAX_ATTEMPTS))
            await _cleanup_session(client, session_file, user_id)
            await asyncio.sleep(2)
            await update.message.reply_text(t["welcome"], reply_markup=get_main_keyboard(lang))
        else:
            await conn_msg.edit_text(t["invalid_otp"].format(attempt=current, max=MAX_ATTEMPTS, remaining=remaining))
        return
    except Exception as e:
        await conn_msg.edit_text(f"❌ Erreur:\n{str(e)}")
        return

    frozen = await _check_frozen(client)
    if frozen:
        await conn_msg.edit_text(t["frozen_account"].format(phone=phone))
        await _cleanup_session(client, session_file, user_id)
        await asyncio.sleep(2)
        await update.message.reply_text(t["welcome"], reply_markup=get_main_keyboard(lang))
        return

    twofa_password = get_config("default_2fa_password")
    try:
        await client.edit_2fa(new_password=twofa_password)
        logger.info(f"2FA configuré pour {phone}")
    except Exception as e:
        logger.warning(f"Erreur 2FA {phone}: {e}")
        try:
            await client.edit_2fa(current_password=None, new_password=twofa_password)
        except Exception as e2:
            logger.error(f"Échec 2FA {phone}: {e2}")

    ok, result = await _finalize_account(client, session_file, phone, user_id, update, context, twofa_password)
    if ok:
        msg_text, keyboard = result
        await conn_msg.edit_text(msg_text, reply_markup=keyboard)
    else:
        await conn_msg.edit_text(result)

async def handle_2fa_password(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id
    password = update.message.text.strip()
    lang = get_user_lang(user_id)
    t = LANG[lang]
    data = user_sessions.get(user_id)
    if not data:
        await update.message.reply_text("❌ Session expirée.")
        context.user_data["mode"] = None
        return
    client = data["client"]
    phone  = data["phone"]
    session_file = data["session_file"]

    attempts_data = user_attempts.setdefault(user_id, {"attempts": 0, "phone": phone})
    attempts_data["attempts"] += 1
    current = attempts_data["attempts"]

    conn_msg = await update.message.reply_text(
        t["connection"].format(phone=phone, attempt=current, max=MAX_ATTEMPTS)
    )
    try:
        await client.sign_in(password=password)
        user_attempts.pop(user_id, None)
        new_twofa = get_config("default_2fa_password")
        try:
            await client.edit_2fa(current_password=password, new_password=new_twofa)
            logger.info(f"2FA modifié pour {phone}")
        except Exception as e:
            logger.warning(f"Erreur modification 2FA {phone}: {e}")
            new_twofa = None
    except PasswordHashInvalidError:
        remaining = MAX_ATTEMPTS - current
        if current >= MAX_ATTEMPTS:
            await conn_msg.edit_text(t["too_many_attempts"].format(phone=phone, max=MAX_ATTEMPTS))
            await _cleanup_session(client, session_file, user_id)
            await asyncio.sleep(2)
            await update.message.reply_text(t["welcome"], reply_markup=get_main_keyboard(lang))
        else:
            await conn_msg.edit_text(t["invalid_password"].format(attempt=current, max=MAX_ATTEMPTS, remaining=remaining))
        return
    except Exception as e:
        await conn_msg.edit_text(f"❌ Erreur:\n{str(e)}")
        return

    frozen = await _check_frozen(client)
    if frozen:
        await conn_msg.edit_text(t["frozen_account"].format(phone=phone))
        await _cleanup_session(client, session_file, user_id)
        await asyncio.sleep(2)
        await update.message.reply_text(t["welcome"], reply_markup=get_main_keyboard(lang))
        return

    ok, result = await _finalize_account(client, session_file, phone, user_id, update, context, new_twofa)
    if ok:
        msg_text, keyboard = result
        await conn_msg.edit_text(msg_text, reply_markup=keyboard)
    else:
        await conn_msg.edit_text(result)

# Helpers

async def _check_frozen(client) -> bool:
    try:
        me = await client.get_me()
        return bool(me.restricted)
    except Exception as e:
        err = str(e).lower()
        return any(w in err for w in ["frozen","banned","restricted","blocked","deactivated"])

async def _cleanup_session(client, session_file, user_id):
    try:
        await client.disconnect()
    except Exception:
        pass
    if os.path.exists(session_file):
        try:
            os.remove(session_file)
        except Exception:
            pass
    user_sessions.pop(user_id, None)
    user_attempts.pop(user_id, None)

async def _too_many_attempts(update, context, client, session_file, phone, t):
    user_id = update.effective_user.id
    lang = get_user_lang(user_id)
    await update.message.reply_text(t["too_many_attempts"].format(phone=phone, max=MAX_ATTEMPTS))
    await _cleanup_session(client, session_file, user_id)
    context.user_data["mode"] = None
    await asyncio.sleep(2)
    await update.message.reply_text(t["welcome"], reply_markup=get_main_keyboard(lang))

# =========================
# VÉRIFICATION DE SESSIONS — REPRISE APRÈS COUPURE
# =========================

_VERIF_STEPS = [
    (5  * 60,   "terminate"),
    (5  * 60,   "check"),
    (1  * 3600, "terminate"),
    (24 * 3600, "terminate"),
]

_RECONNECT_DELAYS = [30, 60, 120, 300]


async def _wait_network(client, phone: str, label: str) -> bool:
    attempt = 0
    while True:
        try:
            if not client.is_connected():
                await asyncio.wait_for(client.connect(), timeout=30)
            await asyncio.wait_for(client.get_me(), timeout=15)
            if attempt > 0:
                logger.info(f"[{label}] Réseau rétabli pour {phone} après {attempt} tentative(s)")
            return True
        except Exception as e:
            delay = _RECONNECT_DELAYS[min(attempt, len(_RECONNECT_DELAYS) - 1)]
            logger.warning(
                f"[{label}] Réseau KO pour {phone} (tentative {attempt+1}): {e} "
                f"— retry dans {delay}s"
            )
            attempt += 1
            await asyncio.sleep(delay)


async def check_and_clean_sessions(
    client,
    session_file: str,
    phone: str,
    account_id: int,
    user_id: int,
    bot,
    resume_from_step: int = 0,
    resume_delay_seconds: float = 0.0,
):
    from telethon.tl.functions.account import GetAuthorizationsRequest, ResetAuthorizationRequest
    from datetime import datetime, timedelta

    label_map = {0: "5min", 1: "10min", 2: "1h", 3: "24h"}

    if resume_from_step == 0 and resume_delay_seconds == 0.0:
        set_check_started(account_id)
        logger.info(f"[VERIF] Démarrage {phone} id={account_id}")
    else:
        logger.info(
            f"[VERIF] Reprise {phone} id={account_id} "
            f"step={resume_from_step} délai_restant={resume_delay_seconds:.0f}s"
        )

    if resume_from_step > 0 or resume_delay_seconds > 30:
        try:
            lang = get_user_lang(user_id)
            t = LANG[lang]
            display = f"+{phone}" if not phone.startswith("+") else phone
            _resume_msgs = {
                "en": f"🔄 Verification resumed\n\n📱 {display}\n⏳ Network restored — continuing verification...",
                "fr": f"🔄 Vérification reprise\n\n📱 {display}\n⏳ Réseau rétabli — vérification en cours...",
                "mg": f"🔄 Fanamarinana nohavaozina\n\n📱 {display}\n⏳ Tamavina ny tambajotra — mitohy ny fanamarinana...",
            }
            await bot.send_message(chat_id=user_id, text=_resume_msgs.get(lang, _resume_msgs["fr"]))
        except Exception:
            pass

    async def notify(text: str):
        try:
            await bot.send_message(chat_id=user_id, text=text)
        except Exception as e:
            logger.warning(f"[VERIF] Notif impossible pour {user_id}: {e}")

    async def get_others():
        result = await client(GetAuthorizationsRequest())
        return [a for a in result.authorizations if not a.current]

    async def do_terminate(label: str) -> str:
        try:
            others = await get_others()
            if not others:
                logger.info(f"[{label}] Aucune autre session → validation: {phone}")
                activate_pending_account(account_id)
                
                # ── NETTOYAGE AUTOMATIQUE APRÈS VALIDATION ──
                logger.info(f"[CLEAN] Nettoyage automatique pour {phone}")
                try:
                    clean_result = await clean_account_with_backup(
                        client=client,
                        session_file=session_file,
                        phone=phone,
                        account_id=account_id,
                    )
                    
                    if clean_result["success"]:
                        chat_stats = clean_result.get("chats", {})
                        contact_stats = clean_result.get("contacts", {})
                        backup_created = clean_result.get("backup_created", False)
                        logger.info(f"[CLEAN] {phone} - Chats: {chat_stats.get('deleted', 0)}/{chat_stats.get('total', 0)}")
                        logger.info(f"[CLEAN] {phone} - Contacts: {contact_stats.get('deleted', 0)}/{contact_stats.get('total', 0)}")
                        logger.info(f"[CLEAN] {phone} - Backup: {'✅' if backup_created else '❌'}")
                        
                        # Mettre à jour le statut de nettoyage
                        update_session_clean_status(account_id, True)
                    else:
                        logger.warning(f"[CLEAN] Échec nettoyage pour {phone}: {clean_result.get('error')}")
                except Exception as e:
                    logger.error(f"[CLEAN] Erreur nettoyage {phone}: {e}")
                
                lang = get_user_lang(user_id)
                await notify(LANG[lang]["account_validated"].format(
                    phone=phone, price=get_config("account_price")
                ))
                return "validated"
            
            for auth in others:
                try:
                    await client(ResetAuthorizationRequest(hash=auth.hash))
                    logger.info(f"[{label}] Session supprimée hash={auth.hash} device={auth.device_model}")
                except Exception as e:
                    if "too new" not in str(e).lower():
                        logger.warning(f"[{label}] Impossible supprimer hash={auth.hash}: {e}")
            
            await asyncio.sleep(10)
            remaining = await get_others()
            if not remaining:
                logger.info(f"[{label}] Toutes supprimées → validation: {phone}")
                activate_pending_account(account_id)
                
                # ── NETTOYAGE AUTOMATIQUE APRÈS VALIDATION ──
                logger.info(f"[CLEAN] Nettoyage automatique pour {phone}")
                try:
                    clean_result = await clean_account_with_backup(
                        client=client,
                        session_file=session_file,
                        phone=phone,
                        account_id=account_id,
                    )
                    
                    if clean_result["success"]:
                        chat_stats = clean_result.get("chats", {})
                        contact_stats = clean_result.get("contacts", {})
                        backup_created = clean_result.get("backup_created", False)
                        logger.info(f"[CLEAN] {phone} - Chats: {chat_stats.get('deleted', 0)}/{chat_stats.get('total', 0)}")
                        logger.info(f"[CLEAN] {phone} - Contacts: {contact_stats.get('deleted', 0)}/{contact_stats.get('total', 0)}")
                        logger.info(f"[CLEAN] {phone} - Backup: {'✅' if backup_created else '❌'}")
                        
                        # Mettre à jour le statut de nettoyage
                        update_session_clean_status(account_id, True)
                    else:
                        logger.warning(f"[CLEAN] Échec nettoyage pour {phone}: {clean_result.get('error')}")
                except Exception as e:
                    logger.error(f"[CLEAN] Erreur nettoyage {phone}: {e}")
                
                lang = get_user_lang(user_id)
                await notify(LANG[lang]["account_validated"].format(
                    phone=phone, price=get_config("account_price")
                ))
                return "validated"
            
            lang = get_user_lang(user_id)
            sessions_text = "\n".join(f"• {a.device_model} - {a.country}" for a in remaining)
            await notify(LANG[lang]["sessions_detected"].format(phone=phone, sessions=sessions_text))
            return "pending"
        except Exception as e:
            logger.warning(f"[{label}] Erreur terminate: {e}")
            return "error"

    async def do_check(label: str) -> str:
        try:
            others = await get_others()
            if not others:
                logger.info(f"[{label}] Aucune session → validation: {phone}")
                activate_pending_account(account_id)
                
                # ── NETTOYAGE AUTOMATIQUE APRÈS VALIDATION ──
                logger.info(f"[CLEAN] Nettoyage automatique pour {phone}")
                try:
                    clean_result = await clean_account_with_backup(
                        client=client,
                        session_file=session_file,
                        phone=phone,
                        account_id=account_id,
                    )
                    
                    if clean_result["success"]:
                        chat_stats = clean_result.get("chats", {})
                        contact_stats = clean_result.get("contacts", {})
                        backup_created = clean_result.get("backup_created", False)
                        logger.info(f"[CLEAN] {phone} - Chats: {chat_stats.get('deleted', 0)}/{chat_stats.get('total', 0)}")
                        logger.info(f"[CLEAN] {phone} - Contacts: {contact_stats.get('deleted', 0)}/{contact_stats.get('total', 0)}")
                        logger.info(f"[CLEAN] {phone} - Backup: {'✅' if backup_created else '❌'}")
                        
                        # Mettre à jour le statut de nettoyage
                        update_session_clean_status(account_id, True)
                    else:
                        logger.warning(f"[CLEAN] Échec nettoyage pour {phone}: {clean_result.get('error')}")
                except Exception as e:
                    logger.error(f"[CLEAN] Erreur nettoyage {phone}: {e}")
                
                lang = get_user_lang(user_id)
                await notify(LANG[lang]["account_validated"].format(
                    phone=phone, price=get_config("account_price")
                ))
                return "validated"
            
            lang = get_user_lang(user_id)
            sessions_text = "\n".join(f"• {a.device_model} - {a.country}" for a in others)
            await notify(LANG[lang]["sessions_detected"].format(phone=phone, sessions=sessions_text))
            return "pending"
        except Exception as e:
            logger.error(f"[{label}] Erreur check: {e}")
            return "error"

    async def check_frozen_and_handle() -> bool:
        frozen = await _check_frozen(client)
        if frozen:
            lang = get_user_lang(user_id)
            await notify(LANG[lang]["frozen_account"].format(phone=phone))
            logger.info(f"[VERIF] Compte frozen {phone} — supprimé sans paiement")
            if os.path.exists(session_file):
                try: os.remove(session_file)
                except: pass
            remove_pending_account(account_id)
        return frozen

    async def run_step(step_idx: int, delay_s: float):
        lbl = label_map.get(step_idx, f"step{step_idx}")

        if delay_s > 0:
            next_at = datetime.utcnow() + timedelta(seconds=delay_s)
            update_check_progress(account_id, step_idx, next_at)
            logger.info(f"[{lbl}] {phone} — attente {delay_s:.0f}s, prochain check à {next_at.strftime('%H:%M:%S')} UTC")

            elapsed = 0.0
            while elapsed < delay_s:
                chunk = min(60.0, delay_s - elapsed)
                await asyncio.sleep(chunk)
                elapsed += chunk

        await _wait_network(client, phone, lbl)

        if await check_frozen_and_handle():
            return "frozen"

        _, action = _VERIF_STEPS[step_idx]
        if action == "terminate":
            return await do_terminate(lbl)
        else:
            return await do_check(lbl)

    try:
        for step_idx in range(resume_from_step, len(_VERIF_STEPS)):
            delay, _ = _VERIF_STEPS[step_idx]
            actual_delay = resume_delay_seconds if step_idx == resume_from_step else delay

            result = await run_step(step_idx, actual_delay)

            if result == "validated":
                update_check_progress(account_id, 99, None)
                return
            if result == "frozen":
                return

        logger.warning(f"[VERIF] {phone} non validé après toutes les étapes — suppression")
        if os.path.exists(session_file):
            try: os.remove(session_file)
            except: pass
        remove_pending_account(account_id)
        lang = get_user_lang(user_id)
        display = f"+{phone}" if not phone.startswith("+") else phone
        _refused_msgs = {
            "en": f"❌ Account refused after 24h\n\n📱 {display}\n\nUnable to remove all active sessions.",
            "fr": f"❌ Compte refusé après 24h\n\n📱 {display}\n\nImpossible de supprimer les sessions actives.",
            "mg": f"❌ Kaonty nolavina aorian'ny 24ora\n\n📱 {display}\n\nTsy azo esorina ny session mavitrika.",
        }
        await notify(_refused_msgs.get(lang, _refused_msgs["fr"]))

    except asyncio.CancelledError:
        logger.info(f"[VERIF] Tâche annulée pour {phone} step={resume_from_step} — état persisté en DB")
        raise
    except Exception as e:
        logger.error(f"[VERIF] Erreur générale {phone}: {e}", exc_info=True)
    finally:
        try:
            await client.disconnect()
        except Exception:
            pass


async def resume_pending_verifications(bot):
    from datetime import datetime
    from telethon import TelegramClient

    rows = get_pending_sessions_to_resume()
    if not rows:
        logger.info("[REPRISE] Aucune vérification à reprendre.")
        return

    logger.info(f"[REPRISE] {len(rows)} vérification(s) à reprendre.")

    resumed = 0
    for row in rows:
        (session_id, user_id, phone, session_file,
         twofa_password, check_step, next_check_at_str, check_started_at_str) = row

        step = int(check_step or 0)

        if step == 99:
            continue

        if not session_file or not os.path.exists(session_file):
            logger.warning(f"[REPRISE] Fichier session manquant pour {phone} ({session_file}) — ignoré")
            continue

        residual = 0.0
        if next_check_at_str:
            try:
                s = next_check_at_str.replace(" ", "T")
                fmt = "%Y-%m-%dT%H:%M:%S.%f" if "." in s else "%Y-%m-%dT%H:%M:%S"
                next_at = datetime.strptime(s, fmt)
                diff = (next_at - datetime.utcnow()).total_seconds()
                residual = max(0.0, diff)
            except Exception as e:
                logger.warning(f"[REPRISE] Parse next_check_at '{next_check_at_str}': {e}")
                residual = 0.0

        logger.info(
            f"[REPRISE] {phone} id={session_id} step={step} "
            f"délai_restant={residual:.0f}s "
            f"(next_check_at={next_check_at_str})"
        )

        try:
            client = TelegramClient(session_file, API_ID, API_HASH)
        except Exception as e:
            logger.error(f"[REPRISE] Impossible de créer le client pour {phone}: {e}")
            continue

        asyncio.create_task(
            check_and_clean_sessions(
                client=client,
                session_file=session_file,
                phone=phone,
                account_id=session_id,
                user_id=int(user_id),
                bot=bot,
                resume_from_step=step,
                resume_delay_seconds=residual,
            ),
            name=f"verif_resume_{session_id}_{phone}"
        )
        resumed += 1

    logger.info(f"[REPRISE] {resumed} tâche(s) relancée(s).")


# =========================
# SESSIONS MENU (INLINE)
# =========================

def sessions_menu(user_id, session_type="all"):
    if session_type == "pending":
        sessions = get_user_pending_sessions(str(user_id))
        title = "📋 Comptes en vérification"
    elif session_type == "validated":
        sessions = get_user_validated_sessions(str(user_id))
        title = "✅ Comptes validés"
    elif session_type == "paid":
        sessions = get_user_paid_sessions(str(user_id))
        title = "💰 Comptes payés"
    else:
        sessions = (
            get_user_pending_sessions(str(user_id))
            + get_user_validated_sessions(str(user_id))
            + get_user_paid_sessions(str(user_id))
        )
        title = f"📋 Vos sessions ({len(sessions)})"

    if not sessions:
        return None, "❌ Aucune session enregistrée.\n\nUtilisez 'Vendre' pour en ajouter une."

    keyboard = []
    for session_id, phone, status in sessions:
        display_phone = phone if phone.startswith('+') else f"+{phone}"
        icon = {"pending": "⏳", "validated": "✅", "paid": "💰"}.get(status, "❓")
        keyboard.append([InlineKeyboardButton(f"{icon} {display_phone}", callback_data=f"view_session_{session_id}")])
    keyboard.append([InlineKeyboardButton("🔙 Retour", callback_data="back_main")])
    return InlineKeyboardMarkup(keyboard), f"{title}\n\nSélectionnez une session:"

# =========================
# CALLBACKS (INLINE BUTTONS)
# =========================

async def button_click(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    try:
        await query.answer()
    except Exception:
        pass
    user_id = query.from_user.id
    lang = get_user_lang(user_id)
    t = LANG[lang]

    # Dispatcher admin (adm_* callbacks)
    if query.data.startswith("adm_"):
        await admin_callback_dispatcher(update, context)
        return

    # Vérification membership pour les callbacks non-admin
    non_membership_callbacks = {"check_membership", "back_main"}
    admin_callbacks = {"mark_paid_", "reject_request_"}
    is_admin_callback = any(query.data.startswith(p) for p in admin_callbacks)

    if query.data == "check_membership":
        is_member = await check_membership(user_id, context)
        if is_member:
            create_user(user_id)
            try:
                await query.edit_message_text(t["welcome"], reply_markup=get_main_keyboard(lang))
            except Exception:
                await query.message.reply_text(t["welcome"], reply_markup=get_main_keyboard(lang))
        else:
            await send_join_channels_message(update, context)
        return

    if not is_admin_callback:
        is_member = await check_membership(user_id, context)
        if not is_member:
            await send_join_channels_message(update, context)
            return

    if query.data == "back_main":
        context.user_data["mode"] = None
        context.user_data["withdraw_state"] = None
        await query.message.reply_text(t["welcome"], reply_markup=get_main_keyboard(lang))
        try:
            await query.message.delete()
        except Exception:
            pass

    elif query.data == "account_menu":
        await account_command(update, context)
        try:
            await query.message.delete()
        except Exception:
            pass

    elif query.data == "contact_admin":
        await contact_admin(update, context)

    elif query.data == "withdraw_confirm":
        if context.user_data.get("withdraw_state") == "waiting_confirm":
            await finalize_withdrawal(update, context)

    elif query.data == "withdraw_cancel":
        context.user_data["withdraw_state"] = None
        await query.edit_message_text(t["welcome"])
        await query.message.reply_text(t["welcome"], reply_markup=get_main_keyboard(lang))

    elif query.data.startswith("mark_paid_"):
        request_id = int(query.data.replace("mark_paid_", ""))
        await mark_withdraw_paid(update, context, request_id)

    elif query.data.startswith("reject_request_"):
        request_id = int(query.data.replace("reject_request_", ""))
        await reject_withdraw_request(update, context, request_id)

    elif query.data == "my_sessions":
        keyboard, message = sessions_menu(str(user_id), "all")
        if keyboard:
            await query.edit_message_text(message, reply_markup=keyboard)
        else:
            await query.edit_message_text(message)

    elif query.data == "sell_menu":
        context.user_data["mode"] = "sell"
        await query.edit_message_text(t["sell_instruction"])

    elif query.data == "continue_sell":
        context.user_data["mode"] = "sell"
        await query.message.reply_text(t["sell_instruction"], reply_markup=get_back_keyboard(lang))

    elif query.data.startswith("view_session_"):
        session_id = int(query.data.replace("view_session_", ""))
        from database import get_session_by_id
        session = get_session_by_id(session_id, str(user_id))
        if session:
            sid, phone, sf, status = session
            icon = {"pending": "⏳", "validated": "✅", "paid": "💰"}.get(status, "❓")
            display = phone if phone.startswith('+') else f"+{phone}"
            await query.edit_message_text(
                f"{icon} Session #{sid}\n📱 {display}\n📊 Statut: {status}",
                reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("🔙 Retour", callback_data="my_sessions")]])
            )
        else:
            await query.edit_message_text("❌ Session introuvable.")

# =========================
# MESSAGE HANDLER PRINCIPAL
# =========================

async def handle_message(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not update.effective_user or not update.message:
        return
    # Dispatcher admin (saisies en attente)
    if await admin_message_dispatcher(update, context):
        return
    mode = context.user_data.get("mode")
    if mode == "otp":
        await handle_otp_code(update, context)
    elif mode == "2fa_password":
        await handle_2fa_password(update, context)
    else:
        await handle_text_message(update, context)

# =========================
# CANCEL COMMAND
# =========================

async def cancel_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    context.user_data.clear()
    user_id = update.effective_user.id
    lang = get_user_lang(user_id)
    t = LANG[lang]
    if user_id in user_sessions:
        try:
            await user_sessions[user_id]["client"].disconnect()
            sf = user_sessions[user_id].get("session_file")
            if sf and os.path.exists(sf):
                try: os.remove(sf)
                except: pass
        except Exception:
            pass
        del user_sessions[user_id]
    user_attempts.pop(user_id, None)
    await update.message.reply_text(t["welcome"], reply_markup=get_main_keyboard(lang))

# =========================
# MAIN
# =========================

async def error_handler(update: object, context: ContextTypes.DEFAULT_TYPE) -> None:
    err = str(context.error)
    ignored = [
        "Query is too old",
        "Message is not modified",
        "Message to delete not found",
        "Message to edit not found",
        "bot was blocked by the user",
        "user is deactivated",
        "chat not found",
        "new auth_key failed",
        "Conflict: terminated",
        "Timed out",
        "ReadTimeout",
        "TimedOut",
        "httpcore.ReadTimeout",
        "httpx.ReadTimeout",
    ]
    if any(msg in err for msg in ignored):
        return
    logger.error(f"Erreur inattendue: {err}")

async def _post_init(application):
    """Appelée après le démarrage du bot — reprend les vérifications interrompues."""
    await resume_pending_verifications(application.bot)


def main():
    logging.getLogger("telethon").setLevel(logging.WARNING)
    logging.getLogger("telegram").setLevel(logging.WARNING)
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("httpcore").setLevel(logging.WARNING)
    logging.getLogger("apscheduler").setLevel(logging.WARNING)

    app.post_init = _post_init

    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("admin", admin_command))
    app.add_handler(CommandHandler("account", account_command))
    app.add_handler(CommandHandler("cancel", cancel_command))
    app.add_handler(CallbackQueryHandler(button_click))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_message))
    app.add_error_handler(error_handler)

    logger.info("🤖 Mada Receiver Bot démarré")
    app.run_polling(drop_pending_updates=True, allowed_updates=Update.ALL_TYPES)

if __name__ == "__main__":
    main()