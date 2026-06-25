import os
from pathlib import Path
from dotenv import load_dotenv

# Charger le fichier .env depuis le dossier du projet
BASE_DIR = Path(__file__).resolve().parent
load_dotenv(BASE_DIR / ".env")


def _required(key: str) -> str:
    """Vérifie qu'une variable d'environnement est définie."""
    val = os.getenv(key)
    if not val:
        raise RuntimeError(
            f"\n\n❌ Variable manquante : {key}\n"
            f"   Créez un fichier .env dans : {BASE_DIR}\n"
            f"   Exemple de contenu :\n"
            f"   API_ID=12345\n"
            f"   API_HASH=votre_api_hash_telegram\n"
            f"   BOT_TOKEN=votre_token_bot_telegram\n"
        )
    return val


# --- Configuration Telegram ---
API_ID = int(_required("API_ID"))
API_HASH = _required("API_HASH")
BOT_TOKEN = _required("BOT_TOKEN")

# --- Configuration supplémentaire ---
SECRET_KEY = os.getenv("SECRET_KEY", "change_me")
TWO_FA_PASSWORD = os.getenv("TWO_FA_PASSWORD", "dieto22")

# --- Canaux requis pour l'inscription ---
REQUIRED_CHANNELS = [
    {"username": "Tg_Mada", "invite": "https://t.me/Tg_Mada"},
    {"username": "ldsagany", "invite": "https://t.me/ldsagany"},
]

# --- Contact et IDs admin ---
ADMIN_CONTACT = os.getenv("ADMIN_CONTACT", "@Contact_Mada_receiver")
ADMIN_CHAT_IDS = [int(x) for x in os.getenv("ADMIN_CHAT_IDS", "8535958115").split(",")]

# --- Méthodes de retrait d'argent ---
WITHDRAW_METHODS = {
    "M'Vola": {"prefixes": ["034", "038"], "length": 10},
    "Orange Money": {"prefixes": ["032", "037"], "length": 10},
    "Airtel Money": {"prefixes": ["033"], "length": 10},
}

# --- Prix par défaut (peut être écrasé par la base de données) ---
DEFAULT_ACCOUNT_PRICE = 800
DEFAULT_REFERRAL_BONUS = 10